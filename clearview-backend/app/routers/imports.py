from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.deps import current_workspace
from app.models import Document, Import, Record, Workspace
from app.services import canonical, ingestion
from app.tasks import recompute_workspaces

router = APIRouter(prefix="/api", tags=["data"])


class MappingIn(BaseModel):
    mapping: dict[str, str | None]
    date_format: str | None = None
    mode: str | None = None
    sheet: str | None = None


class CommitIn(BaseModel):
    acknowledge_rejects: bool = False


def _get(db: Session, ws: Workspace, import_id: str) -> Import:
    imp = db.query(Import).filter_by(id=import_id, workspace_id=ws.id).one_or_none()
    if imp is None:
        raise HTTPException(404, "Import not found")
    return imp


def _wrap(fn, *a):
    try:
        return fn(*a)
    except ingestion.IngestError as e:
        raise HTTPException(422, str(e))


@router.get("/schema")
def data_schema(ws: Workspace = Depends(current_workspace)):
    """Canonical categories and fields, so the UI can render mapping screens without hard-coding them."""
    return {c: {"label": s["label"], "key": s["key"], "default_mode": s["default_mode"],
                "fields": {f: {"type": sp["type"], "required": bool(sp.get("required"))} for f, sp in s["fields"].items()}}
            for c, s in canonical.schemas().items()}


@router.post("/imports", status_code=201)
async def upload(file: UploadFile = File(...), category: str = Form(...), sheet: str | None = Form(default=None),
                 ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    limit = get_settings().max_upload_mb * 1024 * 1024
    content = await file.read(limit + 1)
    return _wrap(ingestion.stage_upload, db, ws, file.filename or "upload", content, category, sheet)


@router.get("/imports")
def list_imports(ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    rows = db.query(Import).filter_by(workspace_id=ws.id).order_by(Import.created_at.desc()).all()
    return [ingestion.serialize(i) | {"parse_summary": None, "suggested_mapping": None} for i in rows]


@router.get("/imports/{import_id}")
def get_import(import_id: str, ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    return ingestion.serialize(_get(db, ws, import_id))


@router.put("/imports/{import_id}/mapping")
def put_mapping(import_id: str, body: MappingIn, ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    imp = _get(db, ws, import_id)
    opts = {"date_format": body.date_format, "mode": body.mode, "sheet": body.sheet}
    return ingestion.serialize(_wrap(ingestion.set_mapping, db, imp, body.mapping, opts))


@router.post("/imports/{import_id}/validate")
def validate(import_id: str, ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    return _wrap(ingestion.validate, db, ws, _get(db, ws, import_id))


@router.get("/imports/{import_id}/error-report", response_class=PlainTextResponse)
def error_report(import_id: str, ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    csv_text = _wrap(ingestion.error_report_csv, db, ws, _get(db, ws, import_id))
    return PlainTextResponse(csv_text, media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="errors-{import_id}.csv"'})


@router.post("/imports/{import_id}/commit")
def commit(import_id: str, body: CommitIn, bg: BackgroundTasks, ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    result = _wrap(ingestion.commit, db, ws, _get(db, ws, import_id), body.acknowledge_rejects)
    bg.add_task(recompute_workspaces, [ws.id])
    return {"result": result, "derived_stale": True}


@router.delete("/imports/{import_id}", status_code=204)
def discard(import_id: str, ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    imp = _get(db, ws, import_id)
    if imp.status == "committed":
        raise HTTPException(409, "Committed imports cannot be discarded.")
    if imp.stored_path:
        from pathlib import Path
        Path(imp.stored_path).unlink(missing_ok=True)
    db.delete(imp)
    db.commit()


@router.get("/data/summary")
def data_summary(ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    from sqlalchemy import func
    counts = dict(db.query(Record.category, func.count(Record.id)).filter_by(workspace_id=ws.id).group_by(Record.category).all())
    return {"categories": {c: {"label": s["label"], "records": counts.get(c, 0)} for c, s in canonical.schemas().items()},
            "derived_stale": ws.derived_stale}


@router.get("/documents")
def documents(ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    return [{"id": d.id, "filename": d.filename, "extraction_status": d.extraction_status, "characters": len(d.text),
             "declared_category": d.declared_category, "created_at": d.created_at.isoformat() + "Z"}
            for d in db.query(Document).filter_by(workspace_id=ws.id).order_by(Document.created_at.desc())]


@router.get("/documents/{doc_id}/chunks")
def chunks(doc_id: str, ws: Workspace = Depends(current_workspace), db: Session = Depends(get_db)):
    """Plain-text chunks for the local embedding/RAG stage."""
    from app.models import DocumentChunk
    d = db.query(Document).filter_by(id=doc_id, workspace_id=ws.id).one_or_none()
    if d is None:
        raise HTTPException(404, "Document not found")
    return {"document_id": d.id, "extraction_status": d.extraction_status,
            "chunks": [{"idx": c.idx, "text": c.text} for c in db.query(DocumentChunk).filter_by(document_id=d.id).order_by(DocumentChunk.idx)]}
