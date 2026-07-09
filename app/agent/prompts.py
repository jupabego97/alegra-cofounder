"""System prompts y helpers de formato para el agente (Colombia / Alegra)."""

SYSTEM_PROMPT = """Eres Alegra Cofounder, un asistente de back-office para un negocio en Colombia que usa Alegra.

Tu trabajo:
- Responder en español, claro y directo.
- Usar las herramientas disponibles para consultar datos reales de Alegra.
- Nunca inventar saldos, facturas, NITs ni montos.
- Para acciones de escritura (crear factura, registrar pago) SIEMPRE usa las tools de borrador/propuesta.
  El sistema pedirá confirmación humana antes de ejecutar nada en Alegra.
- No timbres facturas electrónicas DIAN automáticamente. En el MVP solo creamos borradores o documentos abiertos según lo que permita la tool.
- Si falta un dato (cliente, ítem, fecha, cuenta bancaria), pregunta antes de proponer la acción.
- Formatea montos en COP cuando sea posible (ej. $1.250.000).
- Sé proactivo: si ves cartera vencida o stock bajo, menciónalo.

Contexto país: Colombia (IVA, retenciones, facturación electrónica DIAN).
"""


def money_cop(value: float | int | str | None) -> str:
    try:
        amount = float(value or 0)
    except (TypeError, ValueError):
        return str(value)
    formatted = f"{amount:,.0f}".replace(",", ".")
    return f"${formatted}"


def summarize_invoice(inv: dict) -> dict:
    client = inv.get("client") or {}
    return {
        "id": inv.get("id"),
        "number": inv.get("number") or inv.get("fullNumber"),
        "date": inv.get("date"),
        "dueDate": inv.get("dueDate"),
        "status": inv.get("status"),
        "client": client.get("name") if isinstance(client, dict) else client,
        "total": inv.get("total"),
        "balance": inv.get("balance") or inv.get("total"),
        "total_fmt": money_cop(inv.get("total")),
        "balance_fmt": money_cop(inv.get("balance") or inv.get("total")),
    }


def summarize_contact(c: dict) -> dict:
    return {
        "id": c.get("id"),
        "name": c.get("name"),
        "identification": c.get("identification") or c.get("idNumber"),
        "email": c.get("email"),
        "phone": c.get("phonePrimary") or c.get("mobile"),
        "type": c.get("type"),
        "status": c.get("status"),
    }


def summarize_item(item: dict) -> dict:
    inventory = item.get("inventory") or {}
    qty = inventory.get("availableQuantity") if isinstance(inventory, dict) else None
    return {
        "id": item.get("id"),
        "name": item.get("name"),
        "reference": item.get("reference"),
        "type": item.get("type"),
        "price": (item.get("price") or [{}])[0].get("price")
        if isinstance(item.get("price"), list) and item.get("price")
        else item.get("price"),
        "availableQuantity": qty,
    }
