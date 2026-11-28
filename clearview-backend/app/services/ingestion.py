"""Staged file ingestion: quarantine -> parse -> map -> validate -> atomic commit."""
import csv
import hashlib
import io
import re
from datetime import timedelta
from pathlib import Path

from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Document, DocumentChunk, Import, Record, Workspace, utcnow
from app.services import canonical, parsing
from app.services.util import csv_safe
from app.services.validation import RefIndex, ValidationResult, validate_table


class IngestError(ValueError):
    pass


def safe_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._ -]", "_", Path(name).name)[:200] or "upload"


def ref_indexes(db: Session, ws_id: str) -> dict[str, RefIndex]:
    out = {}
    for cat in ("suppliers", "materials", "products"):
        rows = db.query(Record.natural_key, Record.data).filter_by(workspace_id=ws_id, category=cat).all()
        out[cat] = RefIndex.build([(k, d) for k, d in rows])
    return out


def stage_upload(db: Session, ws: Workspace, filename: str, content: bytes, category: str, sheet: str | None) -> dict:
    s = get_settings()
    ext = Path(filename).suffix.lower().lstrip(".")
    if ext not in parsing.ALLOWED_EXT:
        raise IngestError(f"Unsupported file type .{ext or '?'}. Allowed: {', '.join(sorted(parsing.ALLOWED_EXT))}")
    if category != "documents" and category not in canonical.categories():
        raise IngestError(f"Unknown category '{category}'")
    if not content:
        raise IngestError("The file is empty.")
    if len(content) > s.max_upload_mb * 1024 * 1024:
        raise IngestError(f"File exceeds the {s.max_upload_mb} MB limit.")
    try:
        parsing.check_magic(ext, content[:16])
    except parsing.ParseError as e:
        raise IngestError(str(e)) from e

    sha = hashlib.sha256(content).hexdigest()
    folder = s.upload_dir / ws.id
    folder.mkdir(parents=True, exist_ok=True)
    imp = Import(workspace_id=ws.id, category=category, filename=safe_name(filename), ext=ext, sha256=sha, size_bytes=len(content))
    db.add(imp)
    db.flush()
    path = folder / f"{imp.id}.{ext}"
    path.write_bytes(content)
    imp.stored_path = str(path)

    try:
        if ext in parsing.TABULAR_EXT and category != "documents":
            table = parsing.read_table(path, ext, sheet, s.max_rows_per_import)
            imp.parse_summary = {"kind": "table", "sheet": table.sheet, "sheets": table.sheets, "columns": table.headers,
                                 "row_count": len(table.rows), "preview": [[None if v is None else str(v) for v in r] for r in table.rows[:5]]}
            imp.suggested_mapping = canonical.suggest_mapping(category, table)
            imp.options = {"date_format": "dayfirst", "mode": canonical.schema(category)["default_mode"], "sheet": table.sheet}
        else:
            doc = _store_document(db, ws, imp, path, content_hash=sha, declared=None if category == "documents" else category)
            imp.parse_summary = {"kind": "document", "document_id": doc.id, "extraction_status": doc.extraction_status, "characters": len(doc.text)}
            imp.status = "committed"
            imp.committed_at = utcnow()
            imp.result = {"document_id": doc.id}
    except parsing.ParseError as e:
        db.rollback()
        path.unlink(missing_ok=True)
        raise IngestError(str(e)) from e
    db.commit()
    return serialize(imp)


def _store_document(db: Session, ws: Workspace, imp: Import, path: Path, content_hash: str, declared: str | None) -> Document:
    existing = db.query(Document).filter_by(workspace_id=ws.id, sha256=content_hash).one_or_none()
    if existing:
        return existing
    if imp.ext in parsing.TABULAR_EXT:
        text, status = "", "pending_structured_extraction"
    else:
        text = parsing.extract_text(path, imp.ext)
        status = "text_extracted" if text.strip() else "needs_ocr"
        if declared and status == "text_extracted":
            status = "pending_structured_extraction"  # text is stored, but structured fields still need the LLM stage
    doc = Document(workspace_id=ws.id, import_id=imp.id, filename=imp.filename, ext=imp.ext, sha256=content_hash,
                   declared_category=declared, extraction_status=status, text=text)
    db.add(doc)
    db.flush()
    for i, c in enumerate(parsing.chunk_text(text)):
        db.add(DocumentChunk(document_id=doc.id, idx=i, text=c))
    return doc


def _table_for(imp: Import):
    if not imp.stored_path or not Path(imp.stored_path).exists():
        raise IngestError("The raw file is no longer available (retention period passed). Please upload it again.")
    return parsing.read_table(Path(imp.stored_path), imp.ext, (imp.options or {}).get("sheet"), get_settings().max_rows_per_import)


def set_mapping(db: Session, imp: Import, mapping: dict, options: dict | None) -> Import:
    if imp.status == "committed":
        raise IngestError("This import is already committed.")
    if imp.parse_summary.get("kind") != "table":
        raise IngestError("Only tabular imports have a column mapping.")
    cols = set(imp.parse_summary["columns"])
    fields = canonical.schema(imp.category)["fields"]
    clean = {}
    for f, c in mapping.items():
        if f not in fields:
            raise IngestError(f"Unknown field '{f}' for {imp.category}")
        if c is not None and c not in cols:
            raise IngestError(f"Column '{c}' is not in the file")
        clean[f] = c
    used = [c for c in clean.values() if c]
    if len(used) != len(set(used)):
        raise IngestError("A column can only be mapped to one field")
    opts = {**(imp.options or {}), **{k: v for k, v in (options or {}).items() if v is not None}}
    if opts.get("date_format") not in ("dayfirst", "monthfirst", "iso"):
        raise IngestError("date_format must be dayfirst, monthfirst or iso")
    if opts.get("mode") not in ("snapshot", "upsert"):
        raise IngestError("mode must be snapshot or upsert")
    if opts.get("sheet") != (imp.options or {}).get("sheet"):
        imp.options = opts
        table = _table_for(imp)
        imp.parse_summary = {**imp.parse_summary, "sheet": table.sheet, "columns": table.headers, "row_count": len(table.rows)}
        if any(c not in table.headers for c in used):
            raise IngestError("Mapping does not fit the chosen sheet's columns; re-map")
    missing = canonical.missing_required(imp.category, {f for f, c in clean.items() if c})
    if missing:
        raise IngestError(f"Required fields not mapped: {', '.join(missing)}")
    imp.mapping, imp.options = clean, opts
    imp.mapping_version += 1
    imp.status, imp.validation = "mapped", None
    db.commit()
    return imp


def run_validation(db: Session, ws: Workspace, imp: Import) -> tuple[ValidationResult, dict]:
    if not imp.mapping:
        raise IngestError("Confirm the column mapping first.")
    table = _table_for(imp)
    res = validate_table(imp.category, table, imp.mapping, imp.options or {}, ref_indexes(db, ws.id))
    summary = {"total_rows": res.total, "accepted": len(res.accepted), "rejected": len(res.rejected), "warnings": len(res.warnings),
               "rejected_sample": res.rejected[:50], "warning_sample": res.warnings[:50],
               "accepted_sample": [{"row": r, "key": k, "data": d} for r, k, d in res.accepted[:10]],
               "mode": imp.options["mode"], "mapping_version": imp.mapping_version}
    if imp.options["mode"] == "snapshot":
        incoming = {k for _, k, _ in res.accepted}
        existing = {k for (k,) in db.query(Record.natural_key).filter_by(workspace_id=ws.id, category=imp.category)}
        summary["will_remove_existing"] = len(existing - incoming)
    return res, summary


def validate(db: Session, ws: Workspace, imp: Import) -> dict:
    _, summary = run_validation(db, ws, imp)
    imp.validation = summary
    imp.status = "validated"
    db.commit()
    return summary


def error_report_csv(db: Session, ws: Workspace, imp: Import) -> str:
    res, _ = run_validation(db, ws, imp)
    buf = io.StringIO()
    w = csv.writer(buf)
    headers = (imp.parse_summary or {}).get("columns", [])
    w.writerow(["row", "errors", *headers])
    for r in res.rejected:
        w.writerow([r["row"], csv_safe("; ".join(r["errors"])), *[csv_safe(r["raw"].get(h, "")) for h in headers]])
    return buf.getvalue()


def commit(db: Session, ws: Workspace, imp: Import, acknowledge_rejects: bool) -> dict:
    if imp.status == "committed":
        return imp.result or {}
    if not imp.mapping:
        raise IngestError("Confirm the column mapping first.")
    res, summary = run_validation(db, ws, imp)
    if not res.accepted:
        raise IngestError("No valid rows to import. Fix the mapping or the data and validate again.")
    if res.rejected and not acknowledge_rejects:
        raise IngestError(f"{len(res.rejected)} rows were rejected. Review them, or resend with acknowledge_rejects=true to import only the valid rows.")
    idem = hashlib.sha256(f"{ws.id}|{imp.category}|{imp.sha256}|{imp.options}|{sorted(imp.mapping.items(), key=lambda x: x[0])}".encode()).hexdigest()
    prior = db.query(Import).filter(Import.workspace_id == ws.id, Import.idempotency_key == idem).first()
    if prior and prior.id != imp.id:
        imp.status = "rejected"
        imp.result = {"duplicate_of": prior.id}
        db.commit()
        return {"duplicate_of": prior.id, "message": "This exact file, mapping and options were already imported."}

    mode = imp.options["mode"]
    existing = {r.natural_key: r for r in db.query(Record).filter_by(workspace_id=ws.id, category=imp.category)}
    created = updated = removed = 0
    try:
        for _, key, data in res.accepted:
            rec = existing.pop(key, None)
            if rec:
                rec.data, rec.import_id, rec.updated_at = data, imp.id, utcnow()
                updated += 1
            else:
                db.add(Record(workspace_id=ws.id, category=imp.category, natural_key=key, data=data, import_id=imp.id))
                created += 1
        if mode == "snapshot":
            for rec in existing.values():
                db.delete(rec)
                removed += 1
        imp.status, imp.committed_at, imp.idempotency_key = "committed", utcnow(), idem
        imp.result = {"created": created, "updated": updated, "removed": removed, "rejected": len(res.rejected),
                      "mapping_version": imp.mapping_version, "source_sha256": imp.sha256}
        ws.derived_stale = True
        db.commit()
    except Exception:
        db.rollback()
        raise
    return imp.result


def serialize(imp: Import) -> dict:
    return {"id": imp.id, "category": imp.category, "filename": imp.filename, "status": imp.status, "size_bytes": imp.size_bytes,
            "parse_summary": imp.parse_summary, "suggested_mapping": imp.suggested_mapping, "mapping": imp.mapping,
            "options": imp.options, "mapping_version": imp.mapping_version, "validation": imp.validation, "result": imp.result,
            "created_at": imp.created_at.isoformat() + "Z", "committed_at": imp.committed_at.isoformat() + "Z" if imp.committed_at else None}


def purge_expired_files(db: Session) -> int:
    cutoff = utcnow() - timedelta(days=get_settings().raw_file_retention_days)
    n = 0
    for imp in db.query(Import).filter(Import.created_at < cutoff, Import.stored_path.is_not(None)):
        Path(imp.stored_path).unlink(missing_ok=True)
        imp.stored_path = None
        n += 1
    db.commit()
    return n
