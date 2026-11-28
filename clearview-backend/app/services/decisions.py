"""Decision log + learned owner preferences (simple, transparent counters - no hidden model)."""
from collections import defaultdict

from sqlalchemy.orm import Session

from app.models import Decision


def preference_stats(db: Session, ws_id: str) -> dict:
    rows = db.query(Decision).filter_by(workspace_id=ws_id).all()
    tally = defaultdict(lambda: defaultdict(int))
    reasons = defaultdict(list)
    for d in rows:
        if d.scenario_type:
            tally[d.scenario_type][d.action] += 1
            if d.action == "reject" and d.reason:
                reasons[d.scenario_type].append(d.reason)
    rate, counts = {}, {}
    for t, c in tally.items():
        n = sum(c.values())
        counts[t] = {"decisions": n, **dict(c)}
        rate[t] = round((c["accept"] + 0.5 * c["modify"]) / n, 3)
    return {"accept_rate": rate, "counts": counts, "recent_rejection_reasons": {t: r[-3:] for t, r in reasons.items()},
            "total_decisions": len(rows)}


def outcome_variance(expected: dict | None, actual: dict) -> dict:
    out = {}
    if expected and expected.get("cash_required") is not None and actual.get("actual_cost") is not None:
        out["cost_variance"] = round(actual["actual_cost"] - expected["cash_required"], 2)
    if expected and "resolves_stockout" in expected and actual.get("stockout_occurred") is not None:
        out["expectation_met"] = (not actual["stockout_occurred"]) == bool(expected["resolves_stockout"])
    return out
