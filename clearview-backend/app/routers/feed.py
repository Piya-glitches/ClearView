import hmac
import uuid
from datetime import date

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.deps import current_workspace
from app.models import Event, EventMatch, OutboundLog, SearchProposal, Workspace, utcnow
from app.services import feed as feedsvc
from app.services import matching
from app.services.snapshot import load_snapshot
from app.tasks import recompute_workspaces

router = APIRouter(prefix="/api", tags=["external-signals"])


def _ev(e: Event, matches: list[EventMatch] | None = None, detail: bool = False) -> dict:
    out = {"id": e.id, "uid": e.uid, "source": e.source, "title": e.title, "summary": e.summary, "event_type": e.event_type,
           "verification_status": e.verification_status, "confidence": e.confidence,
           "published_date": e.published_date.isoformat() if e.published_date else None,
           "effective_date": e.effective_date.isoformat() if e.effective_date else None,
           "source_count": len(e.data.get("sources", [])), "relevant": bool(matches),
           "matches": [{"entity_type": m.entity_type, "entity": m.entity_code, "reason": m.reason, "score": m.score} for m in matches or []]}
    if detail:
        out |= {"sources": e.data.get("sources", []), "effects": e.data.get("effects"), "status_history": e.status_history,
                "affected": {k: e.data.get(k, []) for k in ("affected_materials", "affected_suppliers", "affected_regions", "affected_products", "sectors")},
                "retrieval_hints": e.data.get("retrieval_hints", [])}
    return out


@router.post("/feed/snapshots", status_code=201)
def push_snapshot(payload: dict, bg: BackgroundTasks, x_feed_secret: str | None = Header(default=None), db: Session = Depends(get_db)):
    """Called by the cloud Orchestrator. Authenticated by a shared secret; disabled if none is configured."""
    secret = get_settings().feed_secret
    if not secret:
        raise HTTPException(503, "Feed push is disabled: set CLEARVIEW_FEED_SECRET.")
    if not x_feed_secret or not hmac.compare_digest(x_feed_secret, secret):
        raise HTTPException(401, "Bad feed secret")
    try:
        res = feedsvc.ingest(db, payload, "push")
    except ValidationError as e:
        raise HTTPException(422, e.errors(include_url=False, include_context=False))
    bg.add_task(recompute_workspaces)
    return res


@router.post("/feed/sync")
def sync(bg: BackgroundTasks, ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    try:
        res = feedsvc.pull(db)
    except ValueError as e:
        raise HTTPException(503, str(e))
    except (httpx.HTTPError, ValueError) as e:
        raise HTTPException(502, f"Could not fetch the feed: {e.__class__.__name__}")
    except ValidationError as e:
        raise HTTPException(502, "The feed is not in the expected format.")
    bg.add_task(recompute_workspaces)
    return res


@router.get("/feed/status")
def feed_status(ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    return feedsvc.status(db, ws.id)


@router.get("/events")
def list_events(relevant_only: bool = False, status: str | None = None, event_type: str | None = None,
                limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0),
                ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    q = db.query(Event).filter((Event.workspace_id.is_(None)) | (Event.workspace_id == ws.id))
    if status:
        q = q.filter(Event.verification_status == status)
    if event_type:
        q = q.filter(Event.event_type == event_type)
    mm: dict[int, list[EventMatch]] = {}
    for m in db.query(EventMatch).filter_by(workspace_id=ws.id):
        mm.setdefault(m.event_id, []).append(m)
    rows = q.order_by(Event.updated_at.desc()).all()
    if relevant_only:
        rows = [e for e in rows if e.id in mm]
    total = len(rows)
    return {"total": total, "items": [_ev(e, mm.get(e.id)) for e in rows[offset:offset + limit]]}


@router.get("/events/{event_id}")
def get_event(event_id: int, ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    e = db.get(Event, event_id)
    if e is None or (e.workspace_id not in (None, ws.id)):
        raise HTTPException(404, "Event not found")
    return _ev(e, db.query(EventMatch).filter_by(workspace_id=ws.id, event_id=e.id).all(), detail=True)


class StatementIn(BaseModel):
    text: str = Field(min_length=3, max_length=1000)
    event_type: str = "other"
    suppliers: list[str] = []
    materials: list[str] = []
    regions: list[str] = []
    effective_date: date | None = None
    price_change_pct: float | None = None
    disruption_days: int | None = Field(default=None, ge=0)
    supplier_shutdown: bool = False


@router.post("/events/statement", status_code=201)
def statement(body: StatementIn, bg: BackgroundTasks, ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    """Owner-reported news: stored as UNVERIFIED user_statement; analysed only as a clearly-labelled scenario."""
    if body.event_type not in feedsvc._tax["event_types"]:
        raise HTTPException(422, f"event_type must be one of {feedsvc._tax['event_types']}")
    snap = load_snapshot(db, ws.id)
    sup = matching.match_suppliers(snap, body.suppliers)
    mat = matching.match_materials(snap, body.materials)
    e = Event(uid=f"user:{ws.id}:{uuid.uuid4().hex[:12]}", workspace_id=ws.id, source="user_statement", title=body.text[:200], summary=body.text,
              event_type=body.event_type, verification_status="unverified", confidence=None, published_date=date.today(), effective_date=body.effective_date,
              data={"affected_suppliers": body.suppliers, "affected_materials": body.materials, "affected_regions": body.regions,
                    "effects": {"price_change_pct": body.price_change_pct, "disruption_days": body.disruption_days, "supplier_shutdown": body.supplier_shutdown},
                    "sources": [{"url": "owner-statement", "title": "Statement by the business owner", "publisher": "owner", "kind": "secondary"}]},
              status_history=[{"status": "unverified", "at": utcnow().isoformat() + "Z", "snapshot": None}])
    db.add(e)
    ws.derived_stale = True
    db.commit()
    terms = {t.lower() for t in body.suppliers + body.materials}
    corroboration = [{"id": f.id, "title": f.title, "verification_status": f.verification_status}
                     for f in db.query(Event).filter(Event.workspace_id.is_(None)).all()
                     if terms & {x.lower() for x in f.data.get("affected_suppliers", []) + f.data.get("affected_materials", [])}]
    bg.add_task(recompute_workspaces, [ws.id])
    return {"event": _ev(e), "checks": {"suppliers_found": [m.entity_code for m in sup], "suppliers_not_found": [t for t in body.suppliers if not matching.match_suppliers(snap, [t])],
                                        "materials_found": [m.entity_code for m in mat], "possible_corroborating_feed_events": corroboration,
                                        "note": "Treated as unverified; analyses based on it are labelled as scenarios."}}


class SearchIn(BaseModel):
    query: str = Field(min_length=3, max_length=500)
    fields: dict[str, str] = {}


@router.post("/targeted-search/proposals", status_code=201)
def propose(body: SearchIn, ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    return feedsvc.propose_targeted_search(db, ws, body.query, body.fields)


@router.post("/targeted-search/proposals/{pid}/{decision}")
def decide(pid: int, decision: str, ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    if decision not in ("approve", "deny"):
        raise HTTPException(404, "Use approve or deny")
    p = db.query(SearchProposal).filter_by(id=pid, workspace_id=ws.id).one_or_none()
    if p is None:
        raise HTTPException(404, "Proposal not found")
    if p.status != "pending":
        raise HTTPException(409, f"Already {p.status}")
    p.status, p.decided_at = ("approved" if decision == "approve" else "denied"), utcnow()
    if decision == "approve":
        db.add(OutboundLog(workspace_id=ws.id, kind="targeted_search", target=p.query, fields_sent=sorted(p.allowed_fields), owner_approved=True))
    db.commit()
    return {"id": p.id, "status": p.status, "will_leave_device": p.allowed_fields if p.status == "approved" else {}}


@router.get("/privacy/outbound-log")
def outbound(ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    rows = db.query(OutboundLog).filter((OutboundLog.workspace_id == ws.id) | (OutboundLog.workspace_id.is_(None))).order_by(OutboundLog.id.desc()).limit(200)
    return [{"id": r.id, "kind": r.kind, "target": r.target, "fields_sent": r.fields_sent, "owner_approved": r.owner_approved, "at": r.created_at.isoformat() + "Z"} for r in rows]
