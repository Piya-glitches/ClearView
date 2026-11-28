"""In-memory view of a workspace's validated records, used by the pure analytics modules."""
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy.orm import Session

from app.models import Record
from app.services.onboarding import fact_values

DATE_FIELDS = {"start_date", "end_date", "order_date", "due_date", "expected_date"}
OPEN_ORDER = {"open", "in_progress"}
ACTIVE_PLAN = {"planned", "in_progress"}


def _hydrate(key: str, d: dict) -> dict:
    out = {**d, "_key": key}
    for f in DATE_FIELDS & d.keys():
        out[f] = date.fromisoformat(d[f])
    return out


@dataclass
class Snapshot:
    today: date
    suppliers: dict[str, dict] = field(default_factory=dict)
    materials: dict[str, dict] = field(default_factory=dict)
    supplier_materials: list[dict] = field(default_factory=list)
    products: dict[str, dict] = field(default_factory=dict)
    bom: list[dict] = field(default_factory=list)
    production: list[dict] = field(default_factory=list)
    orders: list[dict] = field(default_factory=list)
    purchase_orders: list[dict] = field(default_factory=list)
    facts: dict = field(default_factory=dict)

    def bom_lines(self, material: str) -> list[dict]:
        return [b for b in self.bom if b["material_code"] == material]

    def products_using(self, material: str) -> set[str]:
        return {b["product_code"] for b in self.bom_lines(material)}

    def materials_of_supplier(self, supplier: str) -> set[str]:
        s = {k for k, m in self.materials.items() if m.get("supplier_code") == supplier}
        return s | {sm["material_code"] for sm in self.supplier_materials if sm["supplier_code"] == supplier}

    def suppliers_of_material(self, material: str) -> set[str]:
        s = {sm["supplier_code"] for sm in self.supplier_materials if sm["material_code"] == material}
        p = self.materials.get(material, {}).get("supplier_code")
        return s | ({p} if p else set())

    def lead_time(self, supplier: str, material: str) -> int | None:
        for sm in self.supplier_materials:
            if sm["supplier_code"] == supplier and sm["material_code"] == material and sm.get("lead_time_days") is not None:
                return sm["lead_time_days"]
        m = self.materials.get(material, {})
        if m.get("supplier_code") == supplier and m.get("lead_time_days") is not None:
            return m["lead_time_days"]
        return self.suppliers.get(supplier, {}).get("lead_time_days")


def load_snapshot(db: Session, ws_id: str, today: date | None = None) -> Snapshot:
    snap = Snapshot(today=today or date.today(), facts=fact_values(db, ws_id))
    rows = db.query(Record).filter_by(workspace_id=ws_id).order_by(Record.id).all()
    for r in rows:
        d = _hydrate(r.natural_key, r.data)
        c = r.category
        if c == "suppliers":
            snap.suppliers[r.natural_key] = d
        elif c == "materials":
            snap.materials[r.natural_key] = d
        elif c == "products":
            snap.products[r.natural_key] = d
        elif c == "supplier_materials":
            snap.supplier_materials.append(d)
        elif c == "bom":
            snap.bom.append(d)
        elif c == "production":
            snap.production.append(d)
        elif c == "orders":
            snap.orders.append(d)
        elif c == "purchase_orders":
            snap.purchase_orders.append(d)
    return snap
