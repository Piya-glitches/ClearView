from app.db import session_factory
from app.models import Workspace
from app.services.analysis import recompute


def recompute_workspaces(ws_ids: list[str] | None = None) -> None:
    """Background job: rebuild matches/analyses for stale workspaces (or the given ones)."""
    with session_factory()() as db:
        q = db.query(Workspace)
        q = q.filter(Workspace.id.in_(ws_ids)) if ws_ids else q.filter(Workspace.derived_stale.is_(True))
        for ws in q.all():
            recompute(db, ws)
