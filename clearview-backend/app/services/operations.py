"""Operations view (Supply chain / Warehouse / Production / Orders) and the dependency graph, computed from live records."""
from datetime import timedelta

from app.config import get_settings
from app.services.projection import exposed_orders, project
from app.services.snapshot import ACTIVE_PLAN, OPEN_ORDER, Snapshot


def _status(days: int | None, has_demand: bool) -> str:
    s = get_settings()
    if not has_demand or days is None:
        return "ok"
    return "risk" if days <= s.coverage_critical_days else "watch" if days <= s.coverage_warn_days else "ok"


def _material_rows(snap: Snapshot) -> list[dict]:
    H, rows = get_settings().projection_horizon_days, []
    for code, m in snap.materials.items():
        p = project(snap, code, H)
        below = m.get("reorder_level") is not None and m["on_hand_qty"] <= m["reorder_level"]
        st = _status(p.days_until_stockout, p.has_demand)
        if below and st == "ok":
            st = "watch"
        rows.append({"code": code, "name": m.get("name"), "category": m.get("category"), "unit": m.get("unit"), "on_hand": m["on_hand_qty"],
                     "reorder_level": m.get("reorder_level"), "below_reorder_level": below, "supplier": m.get("supplier_code"),
                     "storage_location": m.get("storage_location"), "incoming": round(p.incoming_total, 3),
                     "demand_in_window": round(p.demand_total, 3), "stockout_date": p.stockout_date.isoformat() if p.stockout_date else None,
                     "days_until_stockout": p.days_until_stockout, "uses_planned": p.has_demand, "status": st})
    return rows


def _worst(items: list[str]) -> str:
    return "risk" if "risk" in items else "watch" if "watch" in items else "ok"


def warehouse(snap: Snapshot) -> dict:
    rows = _material_rows(snap)
    locs: dict[str, int] = {}
    for r in rows:
        locs[r["storage_location"] or "Unassigned"] = locs.get(r["storage_location"] or "Unassigned", 0) + 1
    return {"section": "warehouse", "status": _worst([r["status"] for r in rows]), "materials": rows, "locations": locs,
            "metrics": {"materials": len(rows), "at_risk": sum(r["status"] == "risk" for r in rows),
                        "watch": sum(r["status"] == "watch" for r in rows), "below_reorder_level": sum(r["below_reorder_level"] for r in rows)}}


def supply_chain(snap: Snapshot) -> dict:
    mrows = {r["code"]: r for r in _material_rows(snap)}
    sup_rows = []
    for code, s in snap.suppliers.items():
        mats = sorted(snap.materials_of_supplier(code))
        open_pos = [p for p in snap.purchase_orders if p["supplier_code"] == code and p.get("status", "open") == "open"]
        sole = [m for m in mats if len(snap.suppliers_of_material(m)) == 1]
        st = _worst([mrows[m]["status"] for m in mats if m in mrows])
        sup_rows.append({"code": code, "name": s.get("name"), "city": s.get("city"), "state": s.get("state"), "country": s.get("country"),
                         "lead_time_days": s.get("lead_time_days"), "on_time_delivery_pct": s.get("on_time_delivery_pct"),
                         "materials": mats, "sole_source_materials": sole, "open_purchase_orders": len(open_pos),
                         "incoming_value": round(sum(p["quantity"] * (p.get("unit_price") or 0) for p in open_pos), 2), "status": st})
    return {"section": "supply_chain", "status": _worst([r["status"] for r in sup_rows]), "suppliers": sup_rows,
            "metrics": {"suppliers": len(sup_rows), "sole_source_materials": len({m for r in sup_rows for m in r["sole_source_materials"]}),
                        "open_purchase_orders": sum(r["open_purchase_orders"] for r in sup_rows)}}


def production(snap: Snapshot) -> dict:
    H, rows = get_settings().projection_horizon_days, []
    stock = {c: project(snap, c, H) for c in snap.materials}
    for p in sorted(snap.production, key=lambda x: x["start_date"]):
        blockers = []
        if p.get("status", "planned") in ACTIVE_PLAN:
            for b in snap.bom:
                if b["product_code"] == p["product_code"]:
                    pr = stock.get(b["material_code"])
                    if pr and pr.stockout_date and pr.stockout_date <= max(p["end_date"], snap.today):
                        blockers.append({"material": b["material_code"], "stockout_date": pr.stockout_date.isoformat()})
        rows.append({"plan_id": p["_key"], "product": p["product_code"], "product_name": snap.products.get(p["product_code"], {}).get("name"),
                     "planned_qty": p["planned_qty"], "start_date": p["start_date"].isoformat(), "end_date": p["end_date"].isoformat(),
                     "line": p.get("line"), "status": p.get("status", "planned"), "material_blockers": blockers,
                     "health": "risk" if blockers else "ok"})
    lines: dict[str, int] = {}
    for r in rows:
        if r["status"] in ACTIVE_PLAN:
            lines[r["line"] or "Unassigned"] = lines.get(r["line"] or "Unassigned", 0) + 1
    return {"section": "production", "status": _worst([r["health"] for r in rows]), "plans": rows, "active_by_line": lines,
            "metrics": {"plans": len(rows), "active": sum(r["status"] in ACTIVE_PLAN for r in rows), "blocked_by_material": sum(bool(r["material_blockers"]) for r in rows)}}


def orders(snap: Snapshot) -> dict:
    H, s = get_settings().projection_horizon_days, get_settings()
    stockouts = {c: project(snap, c, H).stockout_date for c in snap.materials}
    rows, customers = [], {}
    for o in sorted(snap.orders, key=lambda x: x["due_date"]):
        price = o.get("unit_price") if o.get("unit_price") is not None else snap.products.get(o["product_code"], {}).get("unit_price")
        value = round(o["quantity"] * price, 2) if price is not None else None
        status = o.get("status", "open")
        at_risk = []
        if status in OPEN_ORDER:
            for b in snap.bom:
                if b["product_code"] == o["product_code"] and stockouts.get(b["material_code"]) and o["due_date"] >= stockouts[b["material_code"]]:
                    at_risk.append(b["material_code"])
        days_left = (o["due_date"] - snap.today).days
        rows.append({"order_id": o["order_id"], "customer": o["customer_name"], "product": o["product_code"], "quantity": o["quantity"], "value": value,
                     "due_date": o["due_date"].isoformat(), "days_to_due": days_left, "status": status,
                     "overdue": status in OPEN_ORDER and days_left < 0, "at_risk_materials": sorted(set(at_risk)),
                     "health": "risk" if at_risk or (status in OPEN_ORDER and days_left < 0) else "watch" if status in OPEN_ORDER and days_left <= s.due_soon_days else "ok"})
        if status in OPEN_ORDER:
            c = customers.setdefault(o["customer_name"], {"customer": o["customer_name"], "open_orders": 0, "open_value": 0.0})
            c["open_orders"] += 1
            c["open_value"] = round(c["open_value"] + (value or 0), 2)
    openr = [r for r in rows if r["status"] in OPEN_ORDER]
    return {"section": "orders", "status": _worst([r["health"] for r in openr]), "orders": rows, "customers": sorted(customers.values(), key=lambda c: -c["open_value"]),
            "metrics": {"open_orders": len(openr), "open_value": round(sum(r["value"] or 0 for r in openr), 2),
                        "due_soon": sum(0 <= r["days_to_due"] <= s.due_soon_days for r in openr), "overdue": sum(r["overdue"] for r in openr),
                        "at_risk": sum(bool(r["at_risk_materials"]) for r in openr)}}


def overview(snap: Snapshot) -> dict:
    secs = {"supply_chain": supply_chain(snap), "warehouse": warehouse(snap), "production": production(snap), "orders": orders(snap)}
    return {"as_of": snap.today.isoformat(), "sections": {k: {"status": v["status"], "metrics": v["metrics"]} for k, v in secs.items()},
            "has_data": bool(snap.suppliers or snap.materials or snap.products or snap.orders)}


def graph(snap: Snapshot, include_orders: bool = True, limit: int = 300) -> dict:
    mstatus = {r["code"]: r["status"] for r in _material_rows(snap)}
    nodes, edges = [], []
    for c, s in snap.suppliers.items():
        nodes.append({"id": f"supplier:{c}", "type": "supplier", "label": s.get("name", c)})
    for c, m in snap.materials.items():
        nodes.append({"id": f"material:{c}", "type": "material", "label": m.get("name", c), "status": mstatus.get(c, "ok")})
        for sup in snap.suppliers_of_material(c):
            if sup in snap.suppliers:
                edges.append({"from": f"supplier:{sup}", "to": f"material:{c}", "type": "supplies", "primary": m.get("supplier_code") == sup})
    for c, p in snap.products.items():
        nodes.append({"id": f"product:{c}", "type": "product", "label": p.get("name", c)})
    for b in snap.bom:
        if b["material_code"] in snap.materials and b["product_code"] in snap.products:
            edges.append({"from": f"material:{b['material_code']}", "to": f"product:{b['product_code']}", "type": "used_in", "qty_per_unit": b["qty_per_unit"]})
    if include_orders:
        for o in [o for o in snap.orders if o.get("status", "open") in OPEN_ORDER][:limit]:
            oid = f"order:{o['_key']}"
            nodes.append({"id": oid, "type": "order", "label": f"{o['order_id']} · {o['customer_name']}", "due_date": o["due_date"].isoformat()})
            if o["product_code"] in snap.products:
                edges.append({"from": f"product:{o['product_code']}", "to": oid, "type": "fulfils"})
    return {"nodes": nodes, "edges": edges}
