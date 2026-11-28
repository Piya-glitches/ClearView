"""Scenario engine: every option is evaluated by re-running the stock projection, never estimated by hand."""
from dataclasses import dataclass, field
from datetime import date, timedelta
from math import ceil

from app.services.projection import Disruption, Projection, exposed_orders, project
from app.services.snapshot import Snapshot


@dataclass
class EventCtx:
    effective: date | None
    price_pct: float | None
    disruption: Disruption | None
    affected_suppliers: set[str] = field(default_factory=set)
    shutdown: bool = False


def _value(orders: list[dict]) -> float:
    return round(sum(o["value"] or 0 for o in orders), 2)


def _residual(snap: Snapshot, mat: str, proj: Projection) -> tuple[str | None, float]:
    return (proj.stockout_date.isoformat() if proj.stockout_date else None), _value(exposed_orders(snap, mat, proj.stockout_date))


def _base(key: str, typ: str, title: str, desc: str) -> dict:
    return {"key": key, "type": typ, "title": title, "description": desc, "actions": [], "feasible": True, "infeasible_reason": None,
            "cash_required": 0.0, "cost_vs_current": None, "residual_stockout_date": None, "residual_exposure_value": 0.0,
            "resolves_stockout": False, "assumptions": [], "evidence": []}


def _supplier_price(snap: Snapshot, sup: str, mat: str) -> tuple[float | None, float | None]:
    for sm in snap.supplier_materials:
        if sm["supplier_code"] == sup and sm["material_code"] == mat:
            return sm["unit_price"], sm.get("min_order_qty")
    m = snap.materials[mat]
    return (m.get("unit_cost"), None) if m.get("supplier_code") == sup else (None, None)


def build_scenarios(snap: Snapshot, mat: str, ev: EventCtx, ev_proj: Projection, horizon: int, cash: float | None,
                    prefs: dict, risk_appetite: str | None) -> list[dict]:
    m = snap.materials[mat]
    unit = m.get("unit", "")
    out: list[dict] = []
    stockout = ev_proj.stockout_date is not None
    ref_cost = m.get("unit_cost")
    price_events = ev.price_pct is not None

    # 1. do nothing
    dn = _base(f"do_nothing:{mat}", "do_nothing", "Do nothing", "Continue as planned and absorb the impact.")
    dn["residual_stockout_date"], dn["residual_exposure_value"] = _residual(snap, mat, ev_proj)
    if price_events and ref_cost is not None:
        dn["cost_vs_current"] = round(ev_proj.purchase_need * ref_cost * ev.price_pct / 100, 2)
    dn["resolves_stockout"] = not stockout
    out.append(dn)

    need = ev_proj.shortfall_qty if stockout else ev_proj.purchase_need
    primary = m.get("supplier_code")
    base_prices = {s: _supplier_price(snap, s, mat)[0] for s in snap.suppliers_of_material(mat)}
    primary_price = base_prices.get(primary)

    # 2/3. purchase from each known supplier
    if need > 0:
        for sup in sorted(snap.suppliers_of_material(mat)):
            sname = snap.suppliers.get(sup, {}).get("name", sup)
            kind = ("accelerated_purchase" if sup == primary else "alternate_supplier") if stockout else \
                   ("early_procurement" if sup == primary else "alternate_supplier")
            s = _base(f"{kind}:{sup}", kind, f"{'Buy now from' if kind != 'alternate_supplier' else 'Source from'} {sname}",
                      f"Place an order with {sname} for {unit} of {m.get('name', mat)}.")
            price, moq = _supplier_price(snap, sup, mat)
            lead = snap.lead_time(sup, mat)
            affected = sup in ev.affected_suppliers
            if ev.shutdown and affected:
                s.update(feasible=False, infeasible_reason=f"{sname} is expected to stop supplying from {ev.effective or 'the event date'}.")
            elif price is None:
                s.update(feasible=False, infeasible_reason=f"No price known for {sname}; add it to the supplier price list.")
            elif lead is None and stockout:
                s.update(feasible=False, infeasible_reason=f"Lead time for {sname} is not recorded.")
            if not s["feasible"]:
                out.append(s)
                continue
            eff_price = price
            if price_events and sup in {x for x in base_prices if x == primary or x in ev.affected_suppliers} and ev.price_pct:
                if ev.effective is None or ev.effective <= snap.today:
                    eff_price = price * (1 + ev.price_pct / 100)
                    s["assumptions"].append("Price increase is already in effect and applied to this quote.")
                else:
                    s["assumptions"].append(f"Assumes {sname} honours the current price for orders placed before {ev.effective}.")
            qty = max(need, moq or 0)
            if moq:
                qty = ceil(qty / moq) * moq
            qty = round(qty, 3)
            s["cash_required"] = round(qty * eff_price, 2)
            s["cost_vs_current"] = round(qty * (eff_price - ref_cost), 2) if ref_cost is not None else None
            s["actions"] = [{"action": "request_quote_or_order", "detail": f"{qty:g} {unit} from {sname} at {eff_price:g} per {unit}"}]
            s["evidence"] = [f"{sname} price {price:g}/{unit}" + (f", MOQ {moq:g}" if moq else "")]
            if stockout:
                delay = ev.disruption.delay_days.get(sup, 0) if ev.disruption else 0
                arrival = snap.today + timedelta(days=(lead or 0) + delay)
                if delay:
                    s["assumptions"].append(f"{sname}'s lead time is extended by the {delay}-day disruption.")
                proj = project(snap, mat, horizon, ev.disruption, extra=[(arrival, qty)])
                s["residual_stockout_date"], s["residual_exposure_value"] = _residual(snap, mat, proj)
                s["resolves_stockout"] = proj.stockout_date is None
                s["actions"][0]["detail"] += f"; expected arrival {arrival.isoformat()}"
                s["assumptions"].append("Delivery is assumed to arrive on the lead-time date; quotes are not yet confirmed.")
            else:
                s["residual_stockout_date"], s["residual_exposure_value"] = None, 0.0
                s["resolves_stockout"] = True
                if kind == "early_procurement":
                    saving = round(qty * price * ev.price_pct / 100, 2) if ev.price_pct and ev.effective and ev.effective > snap.today else 0
                    if saving <= 0:
                        continue  # nothing to gain by buying early
                    s["cost_vs_current"] = -saving
                    s["description"] += f" Buying before {ev.effective} avoids an estimated {saving:,.0f} of extra cost."
                elif primary_price is not None and ev.price_pct and price >= primary_price * (1 + ev.price_pct / 100):
                    continue  # alternate is not cheaper than the increased primary
            out.append(s)

    # 4. substitute material
    sub = m.get("substitute_material_code")
    if stockout and sub and sub in snap.materials:
        r = m.get("substitution_ratio") or 1.0
        sp = project(snap, sub, horizon)
        spare = max(0.0, sp.on_hand + sp.incoming_total - sp.demand_total)
        cover = min(ev_proj.shortfall_qty, spare / r)
        s = _base(f"substitute_material:{sub}", "substitute_material", f"Use {snap.materials[sub].get('name', sub)} as a partial substitute",
                  f"Shift part of the production onto the defined substitute material.")
        if cover <= 0:
            s.update(feasible=False, infeasible_reason="The substitute has no spare stock after its own planned use.")
        else:
            proj = project(snap, mat, horizon, ev.disruption, extra=[(snap.today, cover)])
            s["residual_stockout_date"], s["residual_exposure_value"] = _residual(snap, mat, proj)
            s["resolves_stockout"] = proj.stockout_date is None
            s["actions"] = [{"action": "substitute", "detail": f"Use {cover * r:g} {snap.materials[sub].get('unit', '')} of {snap.materials[sub].get('name', sub)} in place of {cover:g} {unit}"}]
            s["evidence"] = [f"{sub} spare stock ≈ {spare:g} after planned use"]
            s["assumptions"].append("Substitution ratio " + (f"{r:g}" if m.get("substitution_ratio") else "1.0 (none recorded)") + "; product quality/customer approval for the substitute is not verified.")
        out.append(s)

    # 5. prioritise orders
    exp = exposed_orders(snap, mat, ev_proj.stockout_date)
    if stockout and exp:
        per_unit = {b["product_code"]: b["qty_per_unit"] * (1 + (b.get("scrap_pct") or 0) / 100) for b in snap.bom_lines(mat)}
        avail = max(0.0, sum(o["quantity"] * per_unit[o["product"]] for o in exp) - ev_proj.shortfall_qty)
        served, unserved = [], []
        for o in exp:
            n = o["quantity"] * per_unit[o["product"]]
            if avail >= n:
                avail -= n
                served.append(o)
            else:
                unserved.append(o)
        s = _base(f"prioritise_orders:{mat}", "prioritise_orders", "Prioritise commitments and warn affected customers",
                  "Allocate the remaining material to the earliest-due orders and tell customers of later orders about the risk.")
        s["residual_stockout_date"] = ev_proj.stockout_date.isoformat()
        s["residual_exposure_value"] = _value(unserved)
        s["actions"] = [{"action": "allocate", "detail": f"Serve {len(served)} order(s) first; {len(unserved)} remain at risk"}] + \
                       [{"action": "notify_customer", "detail": f"{o['customer']} - order {o['order_id']} due {o['due_date']}"} for o in unserved[:10]]
        s["assumptions"].append("Assumes the shortfall falls on orders due after the stockout date and earlier due dates are served first.")
        s["feasible"] = True
        out.append(s)

    # cash constraint
    for s in out:
        if s["feasible"] and cash is not None and s["cash_required"] > cash:
            s["feasible"], s["infeasible_reason"] = False, f"Needs {s['cash_required']:,.0f} but stated available cash is {cash:,.0f}."
        elif cash is None and s["cash_required"] > 0:
            s["assumptions"].append("No cash limit was provided, so affordability is not checked.")

    rates = prefs.get("accept_rate", {})
    def cost(s): return s["cost_vs_current"] if s["cost_vs_current"] is not None else s["cash_required"]
    def sort_key(s):
        unresolved = 0 if s["resolves_stockout"] else 1
        if risk_appetite == "aggressive":
            return (not s["feasible"], cost(s), unresolved, s["residual_exposure_value"], -rates.get(s["type"], 0))
        return (not s["feasible"], unresolved if stockout else 0, s["residual_exposure_value"], cost(s), -rates.get(s["type"], 0))
    out.sort(key=sort_key)
    for i, s in enumerate(out, 1):
        s["rank"] = i
    return out
