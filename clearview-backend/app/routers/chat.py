"""Conversation storage for the (separate) LLM service. This backend never fabricates assistant replies."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import current_workspace
from app.models import ChatMessage, ChatSession, Workspace

router = APIRouter(prefix="/api/chat", tags=["chat"])


class MsgIn(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(min_length=1, max_length=8000)
    modality: str = Field(default="text", pattern="^(text|voice)$")
    meta: dict | None = None


def _sess(db: Session, ws: Workspace, sid: str) -> ChatSession:
    s = db.query(ChatSession).filter_by(id=sid, workspace_id=ws.id).one_or_none()
    if s is None:
        raise HTTPException(404, "Chat session not found")
    return s


@router.post("/sessions", status_code=201)
def new_session(ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    s = ChatSession(workspace_id=ws.id)
    db.add(s)
    db.commit()
    return {"id": s.id}


@router.post("/sessions/{sid}/messages", status_code=201)
def add(sid: str, body: MsgIn, ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    _sess(db, ws, sid)
    m = ChatMessage(session_id=sid, role=body.role, content=body.content, modality=body.modality, meta=body.meta)
    db.add(m)
    db.commit()
    return {"id": m.id}


@router.get("/sessions/{sid}/messages")
def history(sid: str, ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    _sess(db, ws, sid)
    return [{"id": m.id, "role": m.role, "content": m.content, "modality": m.modality, "meta": m.meta, "at": m.created_at.isoformat() + "Z"}
            for m in db.query(ChatMessage).filter_by(session_id=sid).order_by(ChatMessage.id)]
