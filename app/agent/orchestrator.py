"""Orquestador del agente: OpenAI tool-calling + Alegra."""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from openai import AsyncOpenAI
from sqlalchemy.orm import Session

from app.agent.prompts import SYSTEM_PROMPT
from app.agent.tools import OPENAI_TOOLS, execute_tool
from app.config import get_settings
from app.models import AuditLog, ChatMessage, ChatSession, PendingAction
from app.security import sanitize_public_payload

logger = logging.getLogger(__name__)

MAX_TOOL_ROUNDS = 6


def _client() -> AsyncOpenAI:
    settings = get_settings()
    if not settings.openai_configured:
        raise RuntimeError("OPENAI_API_KEY no está configurada.")
    return AsyncOpenAI(api_key=settings.openai_key())


def ensure_session(db: Session, session_id: str | None) -> ChatSession:
    if session_id:
        existing = db.get(ChatSession, session_id)
        if existing:
            return existing
    sid = session_id or str(uuid.uuid4())
    session = ChatSession(id=sid, title="Nueva conversación")
    db.add(session)
    db.commit()
    db.refresh(session)
    return session


def _history_as_openai(db: Session, session_id: str, limit: int = 24) -> list[dict[str, Any]]:
    rows = (
        db.query(ChatMessage)
        .filter(ChatMessage.session_id == session_id, ChatMessage.role.in_(["user", "assistant"]))
        .order_by(ChatMessage.id.desc())
        .limit(limit)
        .all()
    )
    rows = list(reversed(rows))
    return [{"role": r.role, "content": r.content} for r in rows]


async def run_agent_turn(
    *,
    db: Session,
    session_id: str | None,
    user_message: str,
) -> dict[str, Any]:
    settings = get_settings()
    session = ensure_session(db, session_id)

    db.add(ChatMessage(session_id=session.id, role="user", content=user_message))
    if session.title == "Nueva conversación" and user_message.strip():
        session.title = user_message.strip()[:80]
    session.updated_at = datetime.now(timezone.utc)
    db.commit()

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        *_history_as_openai(db, session.id),
    ]

    client = _client()
    pending_actions: list[dict[str, Any]] = []
    tool_trace: list[dict[str, Any]] = []

    for _ in range(MAX_TOOL_ROUNDS):
        response = await client.chat.completions.create(
            model=settings.openai_model,
            messages=messages,
            tools=OPENAI_TOOLS,
            tool_choice="auto",
            temperature=0.2,
        )
        choice = response.choices[0]
        msg = choice.message

        if msg.tool_calls:
            messages.append(
                {
                    "role": "assistant",
                    "content": msg.content or "",
                    "tool_calls": [
                        {
                            "id": tc.id,
                            "type": "function",
                            "function": {
                                "name": tc.function.name,
                                "arguments": tc.function.arguments,
                            },
                        }
                        for tc in msg.tool_calls
                    ],
                }
            )
            for tc in msg.tool_calls:
                name = tc.function.name
                try:
                    args = json.loads(tc.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = {}
                result = await execute_tool(name, args, session_id=session.id, db=db)
                result = sanitize_public_payload(result)
                tool_trace.append({"name": name, "arguments": args, "result_ok": result.get("ok")})
                if result.get("requires_approval") and result.get("action_id"):
                    pending_actions.append(
                        {
                            "id": result["action_id"],
                            "summary": result.get("summary"),
                            "action_type": name.replace("propose_", ""),
                        }
                    )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": json.dumps(result, ensure_ascii=False, default=str),
                    }
                )
            continue

        assistant_text = (msg.content or "").strip() or "Listo. ¿En qué más te ayudo?"
        db.add(ChatMessage(session_id=session.id, role="assistant", content=assistant_text))
        db.add(
            AuditLog(
                session_id=session.id,
                event="chat_turn",
                detail=json.dumps(
                    {"tools": [t["name"] for t in tool_trace], "pending": len(pending_actions)},
                    ensure_ascii=False,
                ),
            )
        )
        db.commit()

        # refrescar pendientes de esta sesión
        open_pending = (
            db.query(PendingAction)
            .filter(PendingAction.session_id == session.id, PendingAction.status == "pending")
            .order_by(PendingAction.created_at.desc())
            .all()
        )
        pending_payload = [
            {"id": p.id, "summary": p.summary, "action_type": p.action_type, "status": p.status}
            for p in open_pending
        ]

        return {
            "session_id": session.id,
            "reply": assistant_text,
            "pending_actions": pending_payload,
            "tools_used": [t["name"] for t in tool_trace],
        }

    fallback = (
        "Necesité demasiados pasos de herramientas. Reformula la pregunta o sé más específico."
    )
    db.add(ChatMessage(session_id=session.id, role="assistant", content=fallback))
    db.commit()
    return {
        "session_id": session.id,
        "reply": fallback,
        "pending_actions": [],
        "tools_used": [t["name"] for t in tool_trace],
    }
