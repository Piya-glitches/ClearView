import shutil

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.deps import current_workspace, issue_token
from app.models import Workspace

router = APIRouter(prefix="/api/workspaces", tags=["workspace"])
LANGS = {"en", "hi"}


class CreateIn(BaseModel):
    email: EmailStr
    owner_name: str | None = Field(default=None, max_length=200)
    language: str = "en"


class SignInIn(BaseModel):
    email: EmailStr


class PatchIn(BaseModel):
    owner_name: str | None = Field(default=None, max_length=200)
    language: str | None = None


def _out(ws: Workspace) -> dict:
    return {"id": ws.id, "email": ws.email, "owner_name": ws.owner_name, "language": ws.language,
            "derived_stale": ws.derived_stale, "created_at": ws.created_at.isoformat() + "Z"}


@router.post("", status_code=201)
def create(body: CreateIn, db: Session = Depends(get_db)):
    if body.language not in LANGS:
        raise HTTPException(422, f"language must be one of {sorted(LANGS)}")
    email = body.email.lower()
    if db.query(Workspace).filter_by(email=email).first():
        raise HTTPException(409, "A workspace for this email already exists on this device. Sign in instead.")
    ws = Workspace(email=email, owner_name=body.owner_name, language=body.language)
    db.add(ws)
    db.commit()
    return {"workspace": _out(ws), "token": issue_token(db, ws)}


@router.post("/signin")
def signin(body: SignInIn, db: Session = Depends(get_db)):
    """Local-device sign-in (no password): the trust boundary is the machine/port the server runs on."""
    ws = db.query(Workspace).filter_by(email=body.email.lower()).one_or_none()
    if ws is None:
        raise HTTPException(404, "No workspace for this email on this device.")
    return {"workspace": _out(ws), "token": issue_token(db, ws)}


@router.get("/me")
def me(ws: Workspace = Depends(current_workspace)):
    return _out(ws)


@router.patch("/me")
def patch(body: PatchIn, ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    if body.language is not None:
        if body.language not in LANGS:
            raise HTTPException(422, f"language must be one of {sorted(LANGS)}")
        ws.language = body.language
    if body.owner_name is not None:
        ws.owner_name = body.owner_name
    db.commit()
    return _out(ws)


@router.delete("/me", status_code=204)
def erase(ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    """Right to erase: removes every record, upload and derived result for this workspace."""
    shutil.rmtree(get_settings().upload_dir / ws.id, ignore_errors=True)
    db.delete(ws)
    db.commit()
