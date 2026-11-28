"""Broadcast-feed ingestion: strict per-event validation, evidence rules, idempotent snapshots, outbound audit log."""
from datetime import date, datetime
from typing import Literal

import httpx
from pydantic import BaseModel, Field, ValidationError, model_validator
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Event, FeedSnapshot, OutboundLog, Workspace, utcnow
from app.services.util import load_json

_tax = load_json("taxonomy")
EventType = Literal[tuple(_tax["event_types"])]  # type: ignore[valid-type]
VStatus = Literal[tuple(_tax["verification_statuses"])]  # type: ignore[valid-type]


class Source(BaseModel):
    url: str = Field(min_length=4, max_length=1000)
    title: str = ""
    publisher: str = ""
    kind: Literal["primary", "secondary"] = "secondary"
    retrieved_at: datetime | None = None


class Effects(BaseModel):
    price_change_pct: float | None = Field(default=None, ge=-100, le=1000)
    disruption_days: int | None = Field(default=None, ge=0, le=3650)
    supplier_shutdown: bool = False


class EventIn(BaseModel):
    event_id: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=500)
    summary: str = ""
    event_type: EventType
    verification_status: VStatus = "unverified"
    confidence: float | None = Field(default=None, ge=0, le=1)
    published_date: date | None = None
    effective_date: date | None = None
    affected_materials: list[str] = []
    affected_suppliers: list[str] = []
    affected_regions: list[str] = []
    affected_products: list[str] = []
    sectors: list[str] = []
    effects: Effects = Effects()
    sources: list[Source] = []
    retrieval_hints: list[str] = []

    @model_validator(mode="after")
    def evidence_rules(self):
        pubs = {(s.publisher or s.url).lower() for s in self.sources}
        if self.verification_status == "corroborated" and len(pubs) < 2:
            raise ValueError("corroborated events need at least 2 independent sources")
        if self.verification_status == "confirmed" and not any(s.kind == "primary" for s in self.sources):
            raise ValueError("confirmed events need a primary source")
        return self


class FeedIn(BaseModel):
    version: str = Field(min_length=1, max_length=100)
    generated_at: datetime
    source_coverage: list[str] = []
    events: list[dict] = Field(max_length=2000)


def _utc_naive(dt: datetime) -> datetime:
    return dt.astimezone(None).replace(tzinfo=None) if dt.tzinfo else dt


def ingest(db: Session, payload: dict, origin: str) -> dict:
    feed = FeedIn.model_validate(payload)
    if db.query(FeedSnapshot).filter_by(version=feed.version).first():
        return {"duplicate": True, "version": feed.version}
    accepted, rejected = 0, []
    for raw in feed.events:
        try:
            e = EventIn.model_validate(raw)
        except ValidationError as err:
            rejected.append({"event_id": raw.get("event_id") if isinstance(raw, dict) else None,
                             "errors": [f"{'.'.join(str(x) for x in er['loc'])}: {er['msg']}" for er in err.errors()]})
            continue
        data = e.model_dump(mode="json", exclude={"title", "summary", "event_type", "verification_status", "confidence", "published_date", "effective_date"})
        row = db.query(Event).filter_by(uid=e.event_id).one_or_none()
        entry = {"status": e.verification_status, "at": utcnow().isoformat() + "Z", "snapshot": feed.version}
        if row is None:
            if row is None and e.event_id.startswith("user:"):
                rejected.append({"event_id": e.event_id, "errors": ["reserved event_id prefix 'user:'"]})
                continue
            db.add(Event(uid=e.event_id, source="feed", title=e.title, summary=e.summary, event_type=e.event_type,
                         verification_status=e.verification_status, confidence=e.confidence, published_date=e.published_date,
                         effective_date=e.effective_date, data=data, status_history=[entry]))
        elif row.source == "feed":
            hist = list(row.status_history or [])
            if not hist or hist[-1]["status"] != e.verification_status:
                hist.append(entry)
            row.title, row.summary, row.event_type, row.verification_status = e.title, e.summary, e.event_type, e.verification_status
            row.confidence, row.published_date, row.effective_date, row.data, row.status_history = e.confidence, e.published_date, e.effective_date, data, hist
        accepted += 1
    db.add(FeedSnapshot(version=feed.version, generated_at=_utc_naive(feed.generated_at), origin=origin, event_count=accepted, source_coverage=feed.source_coverage))
    db.query(Workspace).update({Workspace.derived_stale: True})
    db.commit()
    return {"duplicate": False, "version": feed.version, "accepted": accepted, "rejected": rejected}


def pull(db: Session) -> dict:
    s = get_settings()
    if not s.feed_url:
        raise ValueError("CLEARVIEW_FEED_URL is not configured.")
    db.add(OutboundLog(kind="feed_pull", target=s.feed_url, fields_sent=[], owner_approved=False))  # a plain GET: no business fields
    db.commit()
    r = httpx.get(s.feed_url, timeout=s.feed_timeout_s, follow_redirects=False)
    r.raise_for_status()
    return ingest(db, r.json(), "pull")


def status(db: Session, ws_id: str) -> dict:
    snap = db.query(FeedSnapshot).order_by(FeedSnapshot.id.desc()).first()
    counts: dict[str, int] = {}
    for (st,) in db.query(Event.verification_status).filter(Event.workspace_id.is_(None)):
        counts[st] = counts.get(st, 0) + 1
    out = db.query(OutboundLog).filter((OutboundLog.workspace_id == ws_id) | (OutboundLog.workspace_id.is_(None)))
    return {"mode": "broadcast", "latest_snapshot": None if not snap else {"version": snap.version, "generated_at": snap.generated_at.isoformat() + "Z",
            "received_at": snap.received_at.isoformat() + "Z", "event_count": snap.event_count, "origin": snap.origin, "source_coverage": snap.source_coverage},
            "events_by_status": counts,
            "privacy": {"business_fields_sent": [], "outbound_requests": out.count(),
                        "targeted_search_approved": out.filter_by(kind="targeted_search", owner_approved=True).count(),
                        "statement": "Business data stays on this device. In broadcast mode only a generic feed is downloaded."}}


def propose_targeted_search(db: Session, ws: Workspace, query: str, fields: dict) -> dict:
    from app.models import SearchProposal
    allowed_names = set(get_settings().targeted_search_whitelist)
    allowed = {k: v for k, v in fields.items() if k in allowed_names}
    blocked = [k for k in fields if k not in allowed_names]
    n = len(allowed)
    risk = {"level": "low" if n <= 1 else "medium" if n == 2 else "high", "fields_leaving": sorted(allowed),
            "note": "Combining several fields can make a business identifiable even without its name."}
    p = SearchProposal(workspace_id=ws.id, query=query[:500], requested_fields=sorted(fields), allowed_fields=allowed, blocked_fields=sorted(blocked), risk=risk)
    db.add(p)
    db.commit()
    return {"id": p.id, "query": p.query, "will_leave_device": allowed, "blocked_fields": p.blocked_fields, "risk": risk, "status": p.status}
