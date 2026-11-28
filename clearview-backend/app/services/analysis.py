"""Impact engine: event -> local match -> projection -> alert with ranked scenarios. Fully deterministic."""
from datetime import date, datetime

from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Analysis, Event, EventMatch, Workspace, utcnow
from app.services import matching
from app.services.decisions import preference_stats
from app.services.projection import Disruption, exposed_orders, project
from app.services.scenarios import EventCtx, build_scenarios
from app.services.snapshot import Snapshot, load_snapshot

SEV = ["low", "medium", "high", "critical"]


def _demote(s: str) -> str:
    return SEV[max(SEV.index(s) - 1, 0)]


def gate(ev: Event) -> str | None:
    """basis for analysing this event, or None when it must not drive alerts."""
    routable = set(get_settings().routable_statuses)
    if ev.source == "user_statement" and ev.verification_status == "unverified":
        return "scenario_assumption"
    if ev.verification_status in routable:
        return "verified"
    return None


def _ctx(snap: Snapshot, ev: Event, supplier_hits: set[str]) -> EventCtx:
    eff = (ev.data.get("effects") or {})
    start = ev.effective_date
    dis = None
    shutdown = bool(eff.get("supplier_shutdown")) and ev.event_type in ("supplier_shutdown", "supply_disruption")
    if supplier_hits and (eff.get("disruption_days") or shutdown):
        dis = Disruption()
        for s in supplier_hits:
            if shutdown:
                dis.shutdown_from[s] = start or snap.today
            elif eff.get("disruption_days"):
                dis.delay_days[s] = int(eff["disruption_days"])
                dis.delay_from = start
    return EventCtx(effective=start, price_pct=eff.get("price_change_pct"), disruption=dis,
                    affected_suppliers=supplier_hits, shutdown=shutdown)


def _analyse_material(snap: Snapshot, ev: Event, mat: str, ctx: EventCtx, reasons: list[str], cash: float | None,
                      prefs: dict, basis: str) -> dict:
    s, m = get_settings(), snap.materials[mat]
    H = s.projection_horizon_days
    base = project(snap, mat, H)
    evp = project(snap, mat, H, ctx.disruption)
    unit_cost = m.get("unit_cost")
    price_applies = ctx.price_pct is not None
    cost_impact = None
    gaps, assumptions = [], []
    if price_applies:
        if unit_cost is None:
            gaps.append(f"No unit cost recorded for {m.get('name', mat)}; cost impact cannot be quantified.")
        else:
            cost_impact = round(evp.purchase_need * unit_cost * ctx.price_pct / 100, 2)
    exposed = exposed_orders(snap, mat, evp.stockout_date)
    exposed_value = round(sum(o["value"] or 0 for o in exposed), 2)
    if any(o["value"] is None for o in exposed):
        gaps.append("Some exposed orders have no price, so their value is understated.")
    if evp.overdue_pos:
        assumptions.append(f"{evp.overdue_pos} purchase order(s) are past their expected date and are assumed to arrive today.")
    if not evp.has_demand:
        assumptions.append("No planned production uses this material, so no demand was projected.")
    assumptions.append(f"Projection covers the next {H} days using the current production plan, BOM, stock and open purchase orders.")

    sev = "low"
    if evp.stockout_date:
        d = evp.days_until_stockout
        sev = "critical" if d <= s.coverage_critical_days else "high" if d <= s.coverage_warn_days else "medium"
        if not exposed:
            sev = _demote(sev)
    elif cost_impact is not None and cost_impact > s.alert_min_cost_impact:
        sev = "medium"

    cons = []
    if evp.stockout_date:
        worse = base.stockout_date is None or evp.stockout_date < base.stockout_date
        cons.append(f"{m.get('name', mat)} is projected to run out on {evp.stockout_date.isoformat()} ({evp.days_until_stockout} days), "
                    f"short by {evp.shortfall_qty:,.1f} {m.get('unit', '')} over the projection window"
                    + (" - earlier than without this event." if worse and base.stockout_date else "." if not worse else " - a new risk caused by this event."))
        if exposed:
            cons.append(f"{len(exposed)} open order(s) worth {exposed_value:,.0f} fall due after that date.")
    if cost_impact is not None:
        cons.append(f"Material still to be bought ({evp.purchase_need:,.1f} {m.get('unit', '')}) would cost about {cost_impact:,.0f} more at {ctx.price_pct:+g}%.")
    if not cons:
        cons.append("No quantified impact on the current plan; worth monitoring.")

    scenarios = build_scenarios(snap, mat, ctx, evp, H, cash, prefs, snap.facts.get("risk_appetite")) if (evp.stockout_date or (cost_impact or 0) > 0) else []
    return {"severity": sev, "scenarios": scenarios, "summary": {
        "material": {"code": mat, "name": m.get("name"), "unit": m.get("unit"), "on_hand": m["on_hand_qty"]},
        "baseline": {"stockout_date": base.stockout_date.isoformat() if base.stockout_date else None, "days_until_stockout": base.days_until_stockout},
        "with_event": {"stockout_date": evp.stockout_date.isoformat() if evp.stockout_date else None, "days_until_stockout": evp.days_until_stockout,
                       "shortfall_qty": round(evp.shortfall_qty, 3), "purchase_need": round(evp.purchase_need, 3)},
        "cost_impact": cost_impact, "exposed_orders": exposed, "exposed_value": exposed_value,
        "consequences": cons, "assumptions": assumptions, "data_gaps": gaps, "match_reasons": reasons}}


def _event_header(ev: Event, basis: str) -> dict:
    return {"id": ev.id, "uid": ev.uid, "title": ev.title, "type": ev.event_type, "verification_status": ev.verification_status,
            "confidence": ev.confidence, "effective_date": ev.effective_date.isoformat() if ev.effective_date else None,
            "basis": basis, "label": "Based on an owner-provided, unverified statement - treat as a scenario." if basis == "scenario_assumption"
            else f"External event, {ev.verification_status}."}


def recompute(db: Session, ws: Workspace, today: date | None = None) -> dict:
    snap = load_snapshot(db, ws.id, today)
    prefs = preference_stats(db, ws.id)
    cash = snap.facts.get("cash_available")
    cash = float(cash) if isinstance(cash, (int, float)) else None
    events = db.query(Event).filter((Event.workspace_id.is_(None)) | (Event.workspace_id == ws.id)).all()
    touched, stats = set(), {"events": len(events), "matched": 0, "analyses": 0}
    existing = {(a.event_id, a.material_code): a for a in db.query(Analysis).filter_by(workspace_id=ws.id)}

    for ev in events:
        db.query(EventMatch).filter_by(workspace_id=ws.id, event_id=ev.id).delete()
        matches = matching.match_event(snap, ev.data, ev.event_type)
        for mt in matches:
            db.add(EventMatch(workspace_id=ws.id, event_id=ev.id, entity_type=mt.entity_type, entity_code=mt.entity_code, reason=mt.reason, score=mt.score))
        if matches:
            stats["matched"] += 1
        basis = gate(ev)
        if not matches or basis is None:
            continue
        sup_hits = {m.entity_code for m in matches if m.entity_type == "supplier"}
        eff = ev.data.get("effects") or {}
        ctx = _ctx(snap, ev, sup_hits)
        mats = {m.entity_code: [m.reason] for m in matches if m.entity_type == "material"}
        if ctx.disruption:
            for s in sup_hits:
                for mc in snap.materials_of_supplier(s):
                    mats.setdefault(mc, []).append(next(m.reason for m in matches if m.entity_code == s and m.entity_type == "supplier"))
        if eff.get("price_change_pct") is not None and not mats:
            for s in sup_hits:
                for mc in snap.materials_of_supplier(s):
                    mats.setdefault(mc, []).append("supplier price change")
        hdr = _event_header(ev, basis)
        results = []
        for mc, reasons in mats.items():
            if mc in snap.materials:
                results.append((mc, _analyse_material(snap, ev, mc, ctx, reasons, cash, prefs, basis)))
        if not results:  # qualitative: regulation/weather/demand etc. with no quantified material path
            prods = {m.entity_code for m in matches if m.entity_type == "product"}
            orders = [o for o in snap.orders if o["product_code"] in prods and o.get("status", "open") in ("open", "in_progress")]
            val = round(sum(o["quantity"] * (o.get("unit_price") or snap.products.get(o["product_code"], {}).get("unit_price") or 0) for o in orders), 2)
            cons = ["This development overlaps with your business but its effect cannot be quantified from the data available."]
            if prods:
                cons.append(f"{len(orders)} open order(s) worth {val:,.0f} involve affected products.")
            results.append(("", {"severity": "low", "scenarios": [], "summary": {
                "material": None, "consequences": cons, "assumptions": [], "data_gaps": [], "exposed_orders": [], "exposed_value": val,
                "match_reasons": [m.reason for m in matches]}}))
        for mc, r in results:
            r["summary"]["event"] = hdr
            r["summary"]["sources"] = ev.data.get("sources", [])
            a = existing.get((ev.id, mc))
            if a:
                a.severity, a.summary, a.scenarios, a.basis, a.computed_at = r["severity"], r["summary"], r["scenarios"], basis, utcnow()
                if a.status in ("no_action", "withdrawn"):
                    a.status = "new"
            else:
                a = Analysis(workspace_id=ws.id, event_id=ev.id, material_code=mc, severity=r["severity"], basis=basis,
                             summary=r["summary"], scenarios=r["scenarios"])
                db.add(a)
                existing[(ev.id, mc)] = a
            touched.add((ev.id, mc))
            stats["analyses"] += 1

    for key, a in existing.items():
        if key in touched or a.status in ("decided",):
            continue
        ev = next((e for e in events if e.id == a.event_id), None)
        a.status = "withdrawn" if ev and ev.verification_status in ("withdrawn", "contradicted", "stale") else "no_action"
        a.computed_at = utcnow()
    ws.derived_stale, ws.derived_computed_at = False, utcnow()
    db.commit()
    return stats
