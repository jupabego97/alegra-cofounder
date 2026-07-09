"""Ejecución de acciones pendientes tras aprobación humana."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.models import AuditLog, PendingAction
from app.security import redact_secrets, sanitize_public_payload
from app.services.alegra import AlegraClient, AlegraError

logger = logging.getLogger(__name__)


def _public_alegra_result(result: object) -> dict:
    """Solo IDs/estado seguros para el cliente; nunca dumps completos."""
    if not isinstance(result, dict):
        return {"saved": True}
    return {
        "id": result.get("id"),
        "number": result.get("number") or result.get("fullNumber"),
        "status": result.get("status"),
        "total": result.get("total"),
        "date": result.get("date"),
    }


async def execute_pending_action(db: Session, action_id: str, *, approve: bool) -> dict:
    action = db.get(PendingAction, action_id)
    if not action:
        return {"ok": False, "error": "Acción no encontrada"}
    if action.status != "pending":
        return {"ok": False, "error": f"La acción ya está en estado: {action.status}"}

    if not approve:
        action.status = "rejected"
        action.resolved_at = datetime.now(timezone.utc)
        db.add(
            AuditLog(
                session_id=action.session_id,
                event="action_rejected",
                detail=action.summary,
            )
        )
        db.commit()
        return {"ok": True, "status": "rejected", "summary": action.summary}

    try:
        payload = json.loads(action.payload_json)
        client = AlegraClient()
        if action.action_type == "create_invoice":
            result = await client.create_invoice(payload)
        elif action.action_type == "register_payment":
            result = await client.create_payment(payload)
        else:
            return {"ok": False, "error": f"Tipo de acción no soportado: {action.action_type}"}

        public = _public_alegra_result(result)
        action.status = "executed"
        action.result_json = json.dumps(public, ensure_ascii=False, default=str)
        action.resolved_at = datetime.now(timezone.utc)
        db.add(
            AuditLog(
                session_id=action.session_id,
                event="action_executed",
                detail=json.dumps(
                    {"action_id": action.id, "type": action.action_type, "summary": action.summary},
                    ensure_ascii=False,
                ),
            )
        )
        db.commit()
        return {
            "ok": True,
            "status": "executed",
            "summary": action.summary,
            "result": sanitize_public_payload(public),
        }
    except AlegraError as exc:
        safe = redact_secrets(str(exc))
        action.status = "failed"
        action.result_json = json.dumps({"error": safe}, ensure_ascii=False)
        action.resolved_at = datetime.now(timezone.utc)
        db.add(
            AuditLog(
                session_id=action.session_id,
                event="action_failed",
                detail=safe,
            )
        )
        db.commit()
        return {"ok": False, "status": "failed", "error": safe}
    except Exception as exc:  # noqa: BLE001
        logger.exception("Failed executing action %s", action_id)
        action.status = "failed"
        action.result_json = json.dumps({"error": "Error interno"}, ensure_ascii=False)
        action.resolved_at = datetime.now(timezone.utc)
        db.commit()
        return {"ok": False, "status": "failed", "error": "No se pudo ejecutar la acción"}
