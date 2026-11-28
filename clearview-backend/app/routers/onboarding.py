from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import current_workspace
from app.models import Workspace
from app.services import onboarding as ob

router = APIRouter(prefix="/api/onboarding", tags=["onboarding"])


class AnswerIn(BaseModel):
    key: str
    value: Any
    source: str = "typed"


class KeyIn(BaseModel):
    key: str
    value: Any | None = None


class BulkFact(BaseModel):
    key: str
    value: Any
    confidence: float = 0.6


def _item(key: str) -> dict:
    try:
        it = ob.item(key)
    except KeyError:
        raise HTTPException(404, f"Unknown checklist item '{key}'")
    return it


@router.get("/state")
def state(ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    states = ob.item_states(db, ws)
    return {"items": states, "progress": ob.progress(states), "next": ob.next_question(db, ws)}


@router.get("/next")
def next_q(ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    q = ob.next_question(db, ws)
    return {"done": q is None, "question": q}


@router.post("/answers")
def answer(body: AnswerIn, ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    it = _item(body.key)
    if it["type"] == "file_request":
        raise HTTPException(422, "This item is completed by uploading a file via /api/imports.")
    if body.source not in ob.SOURCES - {"llm_extracted", "file"}:
        raise HTTPException(422, "source must be typed, option or voice")
    try:
        value, conf, warns = ob.parse_answer(it, body.value)
    except ob.AnswerError as e:
        raise HTTPException(422, str(e))
    if body.source == "voice":
        conf = min(conf, 0.8)
    status = "unconfirmed" if (it.get("consequential") or conf < 0.8 and it["type"] != "enum") else "confirmed"
    f = ob.save_fact(db, ws, body.key, value, status, body.source, conf)
    return {"fact": {"key": f.key, "value": f.value, "status": f.status, "version": f.version, "confidence": f.confidence},
            "needs_confirmation": status == "unconfirmed", "warnings": warns, "next": ob.next_question(db, ws)}


@router.post("/confirm")
def confirm(body: KeyIn, ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    it = _item(body.key)
    cur = ob.current_facts(db, ws.id).get(body.key)
    if cur is None or cur.status == "skipped":
        raise HTTPException(409, "Nothing to confirm yet for this item.")
    value, conf = cur.value, cur.confidence
    if body.value is not None:
        try:
            value, conf, _ = ob.parse_answer(it, body.value)
        except ob.AnswerError as e:
            raise HTTPException(422, str(e))
    f = ob.save_fact(db, ws, body.key, value, "confirmed", cur.source_type, 1.0 if body.value is not None else conf)
    return {"fact": {"key": f.key, "value": f.value, "status": f.status, "version": f.version}, "next": ob.next_question(db, ws)}


@router.post("/skip")
def skip(body: KeyIn, ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    _item(body.key)
    cur = ob.current_facts(db, ws.id).get(body.key)
    if cur and cur.status == "confirmed":
        raise HTTPException(409, "This item is already answered; answer again to change it.")
    ob.save_fact(db, ws, body.key, None, "skipped", "typed", 1.0)
    return {"next": ob.next_question(db, ws)}


@router.post("/facts/bulk")
def bulk(facts: list[BulkFact], ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    """Entry point for the LLM extractor: candidate facts are validated like typed answers and stored UNCONFIRMED."""
    results = []
    for b in facts:
        try:
            it = ob.item(b.key)
            if it["type"] == "file_request":
                raise ob.AnswerError("file items cannot be set directly")
            value, conf, warns = ob.parse_answer(it, b.value)
            ob.save_fact(db, ws, b.key, value, "unconfirmed", "llm_extracted", min(conf, max(0.0, min(b.confidence, 1.0))))
            results.append({"key": b.key, "stored": True, "warnings": warns})
        except KeyError:
            results.append({"key": b.key, "stored": False, "error": "unknown checklist item"})
        except ob.AnswerError as e:
            results.append({"key": b.key, "stored": False, "error": str(e)})
    return {"results": results, "next": ob.next_question(db, ws)}


@router.get("/profile")
def profile(ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    return {k: {"value": f.value, "status": f.status, "source_type": f.source_type, "version": f.version}
            for k, f in ob.current_facts(db, ws.id).items()}
