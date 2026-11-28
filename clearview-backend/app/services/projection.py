"""Deterministic stock projection: demand from production plan x BOM, supply from open POs."""
from dataclasses import dataclass, field
from datetime import date, timedelta

from app.services.snapshot import ACTIVE_PLAN, OPEN_ORDER, Snapshot


@dataclass
class Disruption:
    """What an event does to supply. delay_days shifts open POs of listed suppliers; shutdown_from cancels them."""
    delay_days: dict[str, int] = field(default_factory=dict)
    delay_from: date | None = None
    shutdown_from: dict[str, date] = field(default_factory=dict)


@dataclass
class Projection:
    material: str
    on_hand: float
    demand_total: float
    incoming_total: float
    has_demand: bool
    stockout_date: date | None
    days_until_stockout: int | None
    shortfall_qty: float
    overdue_pos: int = 0

    @property
    def purchase_need(self) -> float:
        return max(0.0, self.demand_total - self.on_hand - self.incoming_total)


def demand_series(snap: Snapshot, material: str, horizon: int) -> list[float]:
    series = [0.0] * horizon
    lines = {b["product_code"]: b for b in snap.bom_lines(material)}
    for plan in snap.production:
        b = lines.get(plan["product_code"])
        if not b or plan.get("status", "planned") not in ACTIVE_PLAN:
            continue
        total = plan["planned_qty"] * b["qty_per_unit"] * (1 + (b.get("scrap_pct") or 0) / 100)
        start = max(plan["start_date"], snap.today)
        end = max(plan["end_date"], start)
        days = (end - start).days + 1
        for i in range(days):
            idx = (start - snap.today).days + i
            if 0 <= idx < horizon:
                series[idx] += total / days
    return series


def supply_series(snap: Snapshot, material: str, horizon: int, dis: Disruption | None,
                  extra: list[tuple[date, float]] | None) -> tuple[list[float], int]:
    series, overdue = [0.0] * horizon, 0
    for po in snap.purchase_orders:
        if po["material_code"] != material or po.get("status", "open") != "open":
            continue
        d, sup = po["expected_date"], po["supplier_code"]
        if dis:
            if sup in dis.shutdown_from and d >= dis.shutdown_from[sup]:
                continue
            if sup in dis.delay_days and (dis.delay_from is None or d >= dis.delay_from):
                d = d + timedelta(days=dis.delay_days[sup])
        if d < snap.today:
            overdue += 1
            d = snap.today
        idx = (d - snap.today).days
        if idx < horizon:
            series[idx] += po["quantity"]
    for d, q in extra or []:
        idx = max((d - snap.today).days, 0)
        if idx < horizon:
            series[idx] += q
    return series, overdue


def project(snap: Snapshot, material: str, horizon: int, dis: Disruption | None = None,
            extra: list[tuple[date, float]] | None = None) -> Projection:
    on_hand = float(snap.materials[material]["on_hand_qty"])
    dem = demand_series(snap, material, horizon)
    sup, overdue = supply_series(snap, material, horizon, dis, extra)
    bal, worst, stock_idx = on_hand, 0.0, None
    for i in range(horizon):
        bal += sup[i] - dem[i]
        if bal < -1e-9:
            if stock_idx is None:
                stock_idx = i
            worst = min(worst, bal)
    return Projection(material, on_hand, sum(dem), sum(sup), sum(dem) > 0,
                      snap.today + timedelta(days=stock_idx) if stock_idx is not None else None,
                      stock_idx, -worst, overdue)


def exposed_orders(snap: Snapshot, material: str, stockout: date | None) -> list[dict]:
    """Open orders for products that consume `material` and fall due on/after the stockout date."""
    if stockout is None:
        return []
    prods = snap.products_using(material)
    out = []
    for o in snap.orders:
        if o["product_code"] in prods and o.get("status", "open") in OPEN_ORDER and o["due_date"] >= stockout:
            price = o.get("unit_price")
            if price is None:
                price = snap.products.get(o["product_code"], {}).get("unit_price")
            out.append({"order_id": o["order_id"], "customer": o["customer_name"], "product": o["product_code"],
                        "quantity": o["quantity"], "due_date": o["due_date"].isoformat(),
                        "value": round(o["quantity"] * price, 2) if price is not None else None})
    return sorted(out, key=lambda x: x["due_date"])
