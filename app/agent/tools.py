"""Definición OpenAI de tools + ejecución contra Alegra."""

from __future__ import annotations

import json
import logging
import uuid
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.agent.prompts import money_cop, summarize_contact, summarize_invoice, summarize_item
from app.config import get_settings
from app.models import PendingAction
from app.services.alegra import AlegraClient, AlegraError

logger = logging.getLogger(__name__)

# Tools que crean PendingAction (escritura diferida)
WRITE_TOOLS = frozenset({"propose_create_invoice", "propose_register_payment"})

OPENAI_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_company_briefing",
            "description": "Resumen rápido de la empresa: nombre, y señales de cartera/stock si se pueden obtener.",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_overdue_invoices",
            "description": "Lista facturas de venta abiertas con saldo y destaca las vencidas (dueDate < hoy).",
            "parameters": {
                "type": "object",
                "properties": {
                    "limit": {
                        "type": "integer",
                        "description": "Máximo de facturas a revisar (1-30). Default 30.",
                    }
                },
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_sales_summary",
            "description": "Resume ventas (facturas) en un rango de fechas.",
            "parameters": {
                "type": "object",
                "properties": {
                    "days": {
                        "type": "integer",
                        "description": "Días hacia atrás desde hoy. Default 30.",
                    },
                    "date_after": {
                        "type": "string",
                        "description": "Fecha inicio YYYY-MM-DD (opcional).",
                    },
                    "date_before": {
                        "type": "string",
                        "description": "Fecha fin YYYY-MM-DD (opcional).",
                    },
                },
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_contact",
            "description": "Busca clientes/proveedores por nombre, NIT/cédula o texto libre.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Nombre o texto a buscar."},
                    "identification": {
                        "type": "string",
                        "description": "NIT o cédula exacta (opcional).",
                    },
                    "type": {
                        "type": "string",
                        "enum": ["client", "provider"],
                        "description": "Filtrar por tipo (opcional).",
                    },
                },
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_low_stock",
            "description": "Lista ítems con inventario bajo o en cero. Revisa hasta 30 ítems.",
            "parameters": {
                "type": "object",
                "properties": {
                    "threshold": {
                        "type": "number",
                        "description": "Umbral de stock bajo. Default 5.",
                    },
                    "query": {"type": "string", "description": "Filtrar por nombre (opcional)."},
                },
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "explain_document",
            "description": "Obtiene el detalle de una factura de venta por ID.",
            "parameters": {
                "type": "object",
                "properties": {
                    "invoice_id": {"type": "string", "description": "ID de la factura en Alegra."}
                },
                "required": ["invoice_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_items",
            "description": "Busca productos/servicios en Alegra.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Nombre o referencia."},
                },
                "required": ["query"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_bank_accounts",
            "description": "Lista cuentas bancarias disponibles (necesario para registrar pagos).",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_create_invoice",
            "description": (
                "Propone crear una factura de venta en Alegra. NO la crea de inmediato: "
                "genera una acción pendiente de aprobación humana. "
                "Usa status draft si es posible. Para Colombia no timbrar DIAN en el MVP."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "client_id": {"type": "string", "description": "ID del contacto cliente."},
                    "date": {"type": "string", "description": "Fecha YYYY-MM-DD. Default hoy."},
                    "due_date": {"type": "string", "description": "Vencimiento YYYY-MM-DD."},
                    "items": {
                        "type": "array",
                        "description": "Líneas de la factura.",
                        "items": {
                            "type": "object",
                            "properties": {
                                "id": {"type": "string", "description": "ID del ítem en Alegra."},
                                "price": {"type": "number"},
                                "quantity": {"type": "number"},
                                "description": {"type": "string"},
                                "tax_id": {
                                    "type": "string",
                                    "description": "ID del impuesto (IVA) si aplica.",
                                },
                            },
                            "required": ["id", "price", "quantity"],
                        },
                    },
                    "observations": {"type": "string"},
                    "status": {
                        "type": "string",
                        "enum": ["draft", "open"],
                        "description": "Preferir draft. Default draft.",
                    },
                },
                "required": ["client_id", "items"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_register_payment",
            "description": (
                "Propone registrar un pago recibido (type=in) asociado a una o más facturas. "
                "NO lo crea de inmediato: genera acción pendiente de aprobación."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "date": {"type": "string", "description": "Fecha YYYY-MM-DD. Default hoy."},
                    "bank_account_id": {"type": "string"},
                    "invoices": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "id": {"type": "string"},
                                "amount": {"type": "number"},
                            },
                            "required": ["id", "amount"],
                        },
                    },
                    "payment_method": {
                        "type": "string",
                        "description": "transfer, cash, deposit, check, credit-card, debit-card, etc.",
                    },
                    "observations": {"type": "string"},
                },
                "required": ["bank_account_id", "invoices"],
                "additionalProperties": False,
            },
        },
    },
]


def _as_list(data: Any) -> list[dict]:
    if data is None:
        return []
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    if isinstance(data, dict) and "data" in data:
        inner = data["data"]
        if isinstance(inner, list):
            return [x for x in inner if isinstance(x, dict)]
    return []


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return datetime.strptime(value[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


async def execute_tool(
    name: str,
    arguments: dict[str, Any],
    *,
    session_id: str,
    db: Session,
) -> dict[str, Any]:
    settings = get_settings()
    try:
        client = AlegraClient(settings)
    except AlegraError as exc:
        return {"ok": False, "error": str(exc)}

    try:
        if name == "get_company_briefing":
            return await _get_company_briefing(client)
        if name == "list_overdue_invoices":
            return await _list_overdue_invoices(client, arguments.get("limit", 30))
        if name == "get_sales_summary":
            return await _get_sales_summary(client, arguments)
        if name == "search_contact":
            return await _search_contact(client, arguments)
        if name == "list_low_stock":
            return await _list_low_stock(client, arguments)
        if name == "explain_document":
            return await _explain_document(client, arguments)
        if name == "search_items":
            return await _search_items(client, arguments)
        if name == "list_bank_accounts":
            return await _list_bank_accounts(client)
        if name == "propose_create_invoice":
            return await _propose_create_invoice(client, arguments, session_id=session_id, db=db)
        if name == "propose_register_payment":
            return await _propose_register_payment(client, arguments, session_id=session_id, db=db)
        return {"ok": False, "error": f"Tool desconocida: {name}"}
    except AlegraError as exc:
        logger.warning("Alegra error in %s: %s", name, exc)
        return {"ok": False, "error": str(exc), "status_code": exc.status_code}
    except Exception as exc:  # noqa: BLE001
        logger.exception("Tool %s failed", name)
        return {"ok": False, "error": f"Error interno en {name}: {exc}"}


async def _get_company_briefing(client: AlegraClient) -> dict[str, Any]:
    company = await client.get_company()
    overdue = await _list_overdue_invoices(client, 30)
    return {
        "ok": True,
        "company": {
            "name": company.get("name") if isinstance(company, dict) else None,
            "identification": company.get("identification") if isinstance(company, dict) else None,
            "email": company.get("email") if isinstance(company, dict) else None,
            "regime": company.get("regime") if isinstance(company, dict) else None,
        },
        "overdue_count": overdue.get("overdue_count", 0),
        "overdue_balance_fmt": overdue.get("overdue_balance_fmt"),
        "open_invoices_checked": overdue.get("checked", 0),
        "country": "CO",
    }


async def _list_overdue_invoices(client: AlegraClient, limit: int = 30) -> dict[str, Any]:
    limit = max(1, min(int(limit or 30), 30))
    data = await client.list_invoices(status="open", limit=limit, order_field="dueDate", order_direction="ASC")
    invoices = _as_list(data)
    today = date.today()
    overdue = []
    open_ok = []
    overdue_balance = 0.0
    for inv in invoices:
        due = _parse_date(inv.get("dueDate") or inv.get("due_date"))
        bal = float(inv.get("balance") or inv.get("total") or 0)
        row = summarize_invoice(inv)
        row["dueDate"] = inv.get("dueDate")
        if due and due < today and bal > 0:
            row["days_overdue"] = (today - due).days
            overdue.append(row)
            overdue_balance += bal
        else:
            open_ok.append(row)
    return {
        "ok": True,
        "checked": len(invoices),
        "overdue_count": len(overdue),
        "overdue_balance": overdue_balance,
        "overdue_balance_fmt": money_cop(overdue_balance),
        "overdue": overdue[:15],
        "other_open": open_ok[:10],
    }


async def _get_sales_summary(client: AlegraClient, args: dict[str, Any]) -> dict[str, Any]:
    days = int(args.get("days") or 30)
    date_before = args.get("date_before") or date.today().isoformat()
    date_after = args.get("date_after") or (date.today() - timedelta(days=days)).isoformat()
    data = await client.list_invoices(
        limit=30,
        date_after=date_after,
        date_before=date_before,
        order_field="date",
        order_direction="DESC",
    )
    invoices = _as_list(data)
    total = 0.0
    by_status: dict[str, int] = {}
    for inv in invoices:
        if inv.get("status") == "void":
            continue
        total += float(inv.get("total") or 0)
        st = str(inv.get("status") or "unknown")
        by_status[st] = by_status.get(st, 0) + 1
    return {
        "ok": True,
        "date_after": date_after,
        "date_before": date_before,
        "invoices_in_sample": len(invoices),
        "note": "Muestra de hasta 30 facturas del rango (límite API Alegra).",
        "total_sample": total,
        "total_sample_fmt": money_cop(total),
        "by_status": by_status,
        "recent": [summarize_invoice(i) for i in invoices[:10]],
    }


async def _search_contact(client: AlegraClient, args: dict[str, Any]) -> dict[str, Any]:
    data = await client.list_contacts(
        query=args.get("query"),
        identification=args.get("identification"),
        type_=args.get("type"),
        limit=20,
    )
    contacts = _as_list(data)
    return {
        "ok": True,
        "count": len(contacts),
        "contacts": [summarize_contact(c) for c in contacts],
    }


async def _list_low_stock(client: AlegraClient, args: dict[str, Any]) -> dict[str, Any]:
    threshold = float(args.get("threshold") if args.get("threshold") is not None else 5)
    data = await client.list_items(query=args.get("query"), limit=30)
    items = _as_list(data)
    low = []
    for item in items:
        # list puede no traer inventory completo; pedir detalle si falta
        inv = item.get("inventory")
        if not isinstance(inv, dict) or "availableQuantity" not in inv:
            try:
                detail = await client.get_item(item["id"])
                if isinstance(detail, dict):
                    item = detail
            except AlegraError:
                continue
        summary = summarize_item(item)
        qty = summary.get("availableQuantity")
        if qty is None:
            continue
        try:
            qty_f = float(qty)
        except (TypeError, ValueError):
            continue
        if qty_f <= threshold:
            summary["availableQuantity"] = qty_f
            low.append(summary)
    low.sort(key=lambda x: x.get("availableQuantity") or 0)
    return {"ok": True, "threshold": threshold, "count": len(low), "items": low[:20]}


async def _explain_document(client: AlegraClient, args: dict[str, Any]) -> dict[str, Any]:
    invoice_id = args.get("invoice_id")
    if not invoice_id:
        return {"ok": False, "error": "invoice_id es requerido"}
    inv = await client.get_invoice(invoice_id)
    if not isinstance(inv, dict):
        return {"ok": False, "error": "Factura no encontrada"}
    items = []
    for line in inv.get("items") or []:
        if not isinstance(line, dict):
            continue
        items.append(
            {
                "name": line.get("name"),
                "description": line.get("description"),
                "quantity": line.get("quantity"),
                "price": line.get("price"),
                "total": line.get("total"),
            }
        )
    return {
        "ok": True,
        "invoice": summarize_invoice(inv),
        "observations": inv.get("observations") or inv.get("anotation"),
        "items": items,
        "payments": inv.get("payments") or [],
    }


async def _search_items(client: AlegraClient, args: dict[str, Any]) -> dict[str, Any]:
    data = await client.list_items(query=args.get("query"), limit=20)
    items = _as_list(data)
    return {"ok": True, "count": len(items), "items": [summarize_item(i) for i in items]}


async def _list_bank_accounts(client: AlegraClient) -> dict[str, Any]:
    data = await client.list_bank_accounts()
    accounts = _as_list(data)
    simplified = [
        {
            "id": a.get("id"),
            "name": a.get("name"),
            "type": a.get("type"),
            "status": a.get("status"),
        }
        for a in accounts
    ]
    return {"ok": True, "count": len(simplified), "accounts": simplified}


async def _propose_create_invoice(
    client: AlegraClient,
    args: dict[str, Any],
    *,
    session_id: str,
    db: Session,
) -> dict[str, Any]:
    client_id = args.get("client_id")
    items = args.get("items") or []
    if not client_id or not items:
        return {"ok": False, "error": "client_id e items son requeridos"}

    contact = await client.get_contact(client_id)
    contact_name = contact.get("name") if isinstance(contact, dict) else str(client_id)

    today = date.today().isoformat()
    status = args.get("status") or "draft"
    body: dict[str, Any] = {
        "date": args.get("date") or today,
        "dueDate": args.get("due_date") or args.get("date") or today,
        "client": {"id": int(client_id) if str(client_id).isdigit() else client_id},
        "status": status,
        "items": [],
    }
    if args.get("observations"):
        body["observations"] = args["observations"]

    estimated = 0.0
    for line in items:
        item_line: dict[str, Any] = {
            "id": int(line["id"]) if str(line["id"]).isdigit() else line["id"],
            "price": float(line["price"]),
            "quantity": float(line["quantity"]),
        }
        if line.get("description"):
            item_line["description"] = line["description"]
        if line.get("tax_id"):
            tax_id = line["tax_id"]
            item_line["tax"] = [{"id": int(tax_id) if str(tax_id).isdigit() else tax_id}]
        body["items"].append(item_line)
        estimated += float(line["price"]) * float(line["quantity"])

    action_id = str(uuid.uuid4())
    summary = (
        f"Crear factura ({status}) para {contact_name} "
        f"por ~{money_cop(estimated)} el {body['date']}"
    )
    pending = PendingAction(
        id=action_id,
        session_id=session_id,
        action_type="create_invoice",
        summary=summary,
        payload_json=json.dumps(body, ensure_ascii=False),
        status="pending",
    )
    db.add(pending)
    db.commit()

    return {
        "ok": True,
        "requires_approval": True,
        "action_id": action_id,
        "summary": summary,
        "estimated_total_fmt": money_cop(estimated),
        "message": (
            "Se creó una acción pendiente. El usuario debe confirmar en la UI "
            "antes de escribir en Alegra."
        ),
    }


async def _propose_register_payment(
    client: AlegraClient,
    args: dict[str, Any],
    *,
    session_id: str,
    db: Session,
) -> dict[str, Any]:
    bank_account_id = args.get("bank_account_id")
    invoices = args.get("invoices") or []
    if not bank_account_id or not invoices:
        return {"ok": False, "error": "bank_account_id e invoices son requeridos"}

    today = date.today().isoformat()
    total = sum(float(i["amount"]) for i in invoices)
    body: dict[str, Any] = {
        "date": args.get("date") or today,
        "type": "in",
        "bankAccount": {
            "id": int(bank_account_id) if str(bank_account_id).isdigit() else bank_account_id
        },
        "invoices": [
            {
                "id": int(i["id"]) if str(i["id"]).isdigit() else i["id"],
                "amount": float(i["amount"]),
            }
            for i in invoices
        ],
    }
    if args.get("payment_method"):
        body["paymentMethod"] = args["payment_method"]
    if args.get("observations"):
        body["observations"] = args["observations"]

    action_id = str(uuid.uuid4())
    summary = f"Registrar pago recibido de {money_cop(total)} ({len(invoices)} factura(s))"
    pending = PendingAction(
        id=action_id,
        session_id=session_id,
        action_type="register_payment",
        summary=summary,
        payload_json=json.dumps(body, ensure_ascii=False),
        status="pending",
    )
    db.add(pending)
    db.commit()

    return {
        "ok": True,
        "requires_approval": True,
        "action_id": action_id,
        "summary": summary,
        "amount_fmt": money_cop(total),
        "message": (
            "Se creó una acción pendiente. El usuario debe confirmar en la UI "
            "antes de escribir en Alegra."
        ),
    }
