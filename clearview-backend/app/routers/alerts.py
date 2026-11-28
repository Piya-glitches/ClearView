from datetime import date

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import current_workspace
from app.models import Analysis, Decision, Event, Workspace, utcnow
from app.services import analysis as an
from app.services import feed as feedsvc
from app.services import onboarding as ob
from app.services import operations as ops
from app.services.decisions import outcome_variance, preference_stats
from app.services.snapshot import load_snapshot

router = APIRouter(prefix="/api", tags=["decisions"])
SEV_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}


def _alert(a: Analysis, detail: bool = False) -> dict:
    s = a.summary
    out = {"id": a.id, "event_id": a.event_id, "material_code": a.material_code or None, "severity": a.severity, "status": a.status, "basis": a.basis,
           "headline": s["event"]["title"], "event": s["event"], "consequences": s["consequences"], "material": s.get("material"),
           "exposed_value": s.get("exposed_value"), "top_recommendation": (a.scenarios[0]["title"] if a.scenarios else None),
           "computed_at": a.computed_at.isoformat() + "Z", "created_at": a.created_at.isoformat() + "Z"}
    if detail:
        out |= {"analysis": s, "scenarios": a.scenarios}
    return out


@router.get("/alerts")
def alerts(min_severity: str = Query("medium", pattern="^(low|medium|high|critical)$"), status: str | None = None,
           ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    q = db.query(Analysis).filter_by(workspace_id=ws.id)
    if status:
        q = q.filter(Analysis.status == status)
    else:
        q = q.filter(Analysis.status.in_(["new", "reviewed", "decided"]))
    rows = [a for a in q.all() if SEV_ORDER[a.severity] <= SEV_ORDER[min_severity]]
    rows.sort(key=lambda a: (SEV_ORDER[a.severity], -a.computed_at.timestamp()))
    return {"stale": ws.derived_stale, "items": [_alert(a) for a in rows]}


def _own(db: Session, ws: Workspace, aid: int) -> Analysis:
    a = db.query(Analysis).filter_by(id=aid, workspace_id=ws.id).one_or_none()
    if a is None:
        raise HTTPException(404, "Alert not found")
    return a


@router.get("/alerts/{aid}")
def alert(aid: int, ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    a = _own(db, ws, aid)
    if a.status == "new":
        a.status = "reviewed"
        db.commit()
    decisions = [_dec(d) for d in db.query(Decision).filter_by(analysis_id=a.id).order_by(Decision.id.desc())]
    return _alert(a, detail=True) | {"decisions": decisions}


class DecisionIn(BaseModel):
    scenario_key: str | None = None
    action: str = Field(pattern="^(accept|reject|modify|defer)$")
    reason: str | None = Field(default=None, max_length=2000)
    modification: dict | None = None
    defer_until: date | None = None


def _dec(d: Decision) -> dict:
    return {"id": d.id, "analysis_id": d.analysis_id, "scenario_key": d.scenario_key, "scenario_type": d.scenario_type, "action": d.action,
            "reason": d.reason, "modification": d.modification, "defer_until": d.defer_until.isoformat() if d.defer_until else None,
            "expected": d.expected, "outcome": d.outcome, "created_at": d.created_at.isoformat() + "Z"}


@router.post("/alerts/{aid}/decision", status_code=201)
def decide(aid: int, body: DecisionIn, ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    a = _own(db, ws, aid)
    sc = next((s for s in a.scenarios if s["key"] == body.scenario_key), None) if body.scenario_key else None
    if body.scenario_key and sc is None:
        raise HTTPException(422, "scenario_key does not match any scenario of this alert")
    if body.action in ("accept", "modify") and sc is None:
        raise HTTPException(422, "accept/modify need a scenario_key")
    if body.action == "accept" and not sc["feasible"]:
        raise HTTPException(422, f"This option is not feasible: {sc['infeasible_reason']}")
    if body.action == "modify" and not body.modification:
        raise HTTPException(422, "modify needs a modification describing what you changed")
    if body.action == "defer" and body.defer_until is None:
        raise HTTPException(422, "defer needs defer_until")
    if body.action == "reject" and not (body.reason or "").strip():
        raise HTTPException(422, "Please record a short reason when rejecting; it is how ClearView learns your preferences.")
    expected = None if sc is None else {k: sc[k] for k in ("cash_required", "cost_vs_current", "resolves_stockout", "residual_stockout_date", "residual_exposure_value")}
    d = Decision(workspace_id=ws.id, analysis_id=a.id, scenario_key=body.scenario_key, scenario_type=sc["type"] if sc else None, action=body.action,
                 reason=body.reason, modification=body.modification, defer_until=body.defer_until, expected=expected)
    db.add(d)
    a.status = "reviewed" if body.action == "defer" else "decided"
    db.commit()
    return _dec(d)


class OutcomeIn(BaseModel):
    actual_cost: float | None = Field(default=None, ge=0)
    stockout_occurred: bool | None = None
    notes: str | None = Field(default=None, max_length=2000)
    better_alternative: str | None = Field(default=None, max_length=1000)


@router.post("/decisions/{did}/outcome")
def outcome(did: int, body: OutcomeIn, ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    d = db.query(Decision).filter_by(id=did, workspace_id=ws.id).one_or_none()
    if d is None:
        raise HTTPException(404, "Decision not found")
    if d.action not in ("accept", "modify"):
        raise HTTPException(409, "Outcomes are only recorded for accepted or modified decisions.")
    actual = body.model_dump(exclude_none=True)
    d.outcome = {**actual, **outcome_variance(d.expected, actual)}
    d.outcome_recorded_at = utcnow()
    db.commit()
    return _dec(d)


@router.get("/decisions")
def decisions(ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    return [_dec(d) for d in db.query(Decision).filter_by(workspace_id=ws.id).order_by(Decision.id.desc())]


@router.get("/preferences")
def preferences(ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    return preference_stats(db, ws.id)


@router.post("/analysis/recompute")
def recompute(ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    return an.recompute(db, ws)


@router.get("/dashboard")
def dashboard(ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    states = ob.item_states(db, ws)
    snap = load_snapshot(db, ws.id)
    open_alerts = db.query(Analysis).filter(Analysis.workspace_id == ws.id, Analysis.status.in_(["new", "reviewed"])).all()
    by_sev = {s: sum(a.severity == s for a in open_alerts) for s in SEV_ORDER}
    pending = db.query(Decision).filter(Decision.workspace_id == ws.id, Decision.action.in_(["accept", "modify"]), Decision.outcome.is_(None)).count()
    return {"owner_name": ws.owner_name, "onboarding": ob.progress(states), "operations": ops.overview(snap)["sections"],
            "alerts": {"open": len(open_alerts), "new": sum(a.status == "new" for a in open_alerts), "by_severity": by_sev},
            "feed": feedsvc.status(db, ws.id), "decisions_awaiting_outcome": pending, "derived_stale": ws.derived_stale,
            "derived_computed_at": ws.derived_computed_at.isoformat() + "Z" if ws.derived_computed_at else None}


@router.get("/context")
def context(ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    """Compact, structured business context pack for the local LLM (profile, ops summary, open alerts, learned preferences)."""
    snap = load_snapshot(db, ws.id)
    open_alerts = db.query(Analysis).filter(Analysis.workspace_id == ws.id, Analysis.status.in_(["new", "reviewed"])).all()
    return {"language": ws.language, "profile": ob.fact_values(db, ws.id), "operations": ops.overview(snap),
            "open_alerts": [_alert(a) for a in open_alerts if a.severity != "low"], "preferences": preference_stats(db, ws.id)}
