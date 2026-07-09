from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.agent.orchestrator import ensure_session, run_agent_turn
from app.auth import rate_limit, require_app_access
from app.db import get_db
from app.models import ChatMessage, ChatSession, PendingAction
from app.security import safe_error_message
from app.services.approvals import execute_pending_action

router = APIRouter(
    prefix="/api",
    tags=["chat"],
    dependencies=[Depends(require_app_access), Depends(rate_limit)],
)


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=8000)
    session_id: str | None = None


class ApprovalRequest(BaseModel):
    approve: bool = True


@router.post("/chat")
async def chat(body: ChatRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    try:
        return await run_agent_turn(db=db, session_id=body.session_id, user_message=body.message)
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=safe_error_message(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=500,
            detail=safe_error_message(exc, public="Error del agente"),
        ) from exc


@router.get("/sessions")
def list_sessions(db: Session = Depends(get_db), limit: int = 20) -> list[dict[str, Any]]:
    rows = (
        db.query(ChatSession)
        .order_by(ChatSession.updated_at.desc())
        .limit(min(limit, 50))
        .all()
    )
    return [
        {
            "id": s.id,
            "title": s.title,
            "created_at": s.created_at.isoformat() if s.created_at else None,
            "updated_at": s.updated_at.isoformat() if s.updated_at else None,
        }
        for s in rows
    ]


@router.post("/sessions")
def create_session(db: Session = Depends(get_db)) -> dict[str, Any]:
    session = ensure_session(db, None)
    return {"id": session.id, "title": session.title}


@router.get("/sessions/{session_id}/messages")
def get_messages(session_id: str, db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    session = db.get(ChatSession, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Sesión no encontrada")
    rows = (
        db.query(ChatMessage)
        .filter(ChatMessage.session_id == session_id, ChatMessage.role.in_(["user", "assistant"]))
        .order_by(ChatMessage.id.asc())
        .all()
    )
    return [
        {
            "id": m.id,
            "role": m.role,
            "content": m.content,
            "created_at": m.created_at.isoformat() if m.created_at else None,
        }
        for m in rows
    ]


@router.get("/sessions/{session_id}/pending")
def get_pending(session_id: str, db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    rows = (
        db.query(PendingAction)
        .filter(PendingAction.session_id == session_id, PendingAction.status == "pending")
        .order_by(PendingAction.created_at.desc())
        .all()
    )
    return [
        {
            "id": p.id,
            "summary": p.summary,
            "action_type": p.action_type,
            "status": p.status,
            "created_at": p.created_at.isoformat() if p.created_at else None,
        }
        for p in rows
    ]


@router.post("/actions/{action_id}/resolve")
async def resolve_action(
    action_id: str,
    body: ApprovalRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    result = await execute_pending_action(db, action_id, approve=body.approve)
    if not result.get("ok") and result.get("error") == "Acción no encontrada":
        raise HTTPException(status_code=404, detail=result["error"])
    return result
