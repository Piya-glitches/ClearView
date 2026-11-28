from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import current_workspace
from app.models import Workspace
from app.services import operations as ops
from app.services.snapshot import load_snapshot

router = APIRouter(prefix="/api/operations", tags=["operations"])
SECTIONS = {"supply_chain": ops.supply_chain, "warehouse": ops.warehouse, "production": ops.production, "orders": ops.orders}


@router.get("")
def overview(ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    return ops.overview(load_snapshot(db, ws.id))


@router.get("/graph")
def graph(include_orders: bool = True, limit: int = Query(300, ge=1, le=2000), ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    return ops.graph(load_snapshot(db, ws.id), include_orders, limit)


@router.get("/{section}")
def section(section: str, ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    fn = SECTIONS.get(section)
    if fn is None:
        raise HTTPException(404, f"Unknown section. Use one of {', '.join(SECTIONS)}")
    return fn(load_snapshot(db, ws.id))
