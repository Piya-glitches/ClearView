import hashlib
import secrets
from datetime import timedelta

from fastapi import Depends, Header, HTTPException
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.models import Workspace, utcnow


def hash_token(t: str) -> str:
    return hashlib.sha256(t.encode()).hexdigest()


def issue_token(db: Session, ws: Workspace) -> str:
    token = secrets.token_urlsafe(32)
    ws.token_hash = hash_token(token)
    ws.token_expires_at = utcnow() + timedelta(days=get_settings().session_ttl_days)
    db.commit()
    return token


def current_workspace(authorization: str | None = Header(default=None), db: Session = Depends(get_db)) -> Workspace:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "Missing bearer token")
    ws = db.query(Workspace).filter(Workspace.token_hash == hash_token(authorization[7:].strip())).one_or_none()
    if ws is None or (ws.token_expires_at and ws.token_expires_at < utcnow()):
        raise HTTPException(401, "Invalid or expired token")
    ws.last_seen_at = utcnow()
    db.commit()
    return ws
