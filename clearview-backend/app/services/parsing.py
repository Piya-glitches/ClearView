"""Allow-listed file parsers. Tabular files -> rows; document files -> text."""
import csv
import io
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

TABULAR_EXT = {"csv", "tsv", "xlsx"}
DOCUMENT_EXT = {"pdf", "docx", "pptx", "txt", "md"}
ALLOWED_EXT = TABULAR_EXT | DOCUMENT_EXT
_ZIP_EXT = {"xlsx", "docx", "pptx"}


class ParseError(ValueError):
    pass


def check_magic(ext: str, head: bytes) -> None:
    """Authoritative content-vs-extension check (the frontend check is only a convenience)."""
    if ext in _ZIP_EXT and not head.startswith(b"PK"):
        raise ParseError(f"File content does not look like a real .{ext} file.")
    if ext == "pdf" and not head.startswith(b"%PDF"):
        raise ParseError("File content does not look like a real PDF.")
    if ext in {"csv", "tsv", "txt", "md"} and b"\x00" in head:
        raise ParseError(f"File content does not look like a text .{ext} file.")


@dataclass
class Table:
    headers: list[str]
    rows: list[list[object]]
    sheet: str | None = None
    sheets: list[dict] = field(default_factory=list)


def _clean_headers(raw: list[object]) -> list[str]:
    out, seen = [], {}
    for i, h in enumerate(raw):
        name = re.sub(r"\s+", " ", str(h).strip()) if h not in (None, "") else f"column_{i + 1}"
        if name in seen:
            seen[name] += 1
            name = f"{name}_{seen[name]}"
        else:
            seen[name] = 1
        out.append(name)
    return out


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            return data.decode(enc)
        except UnicodeError:
            continue
    raise ParseError("Could not decode text file (tried UTF-8, UTF-16, Windows-1252).")


def read_table(path: Path, ext: str, sheet: str | None = None, max_rows: int = 50_000) -> Table:
    if ext in {"csv", "tsv"}:
        text = _decode(path.read_bytes())
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel_tab if ext == "tsv" else csv.excel
        rows = [r for r in csv.reader(io.StringIO(text), dialect)]
        rows = [r for r in rows if any(c.strip() for c in r)]
        if not rows:
            raise ParseError("The file is empty.")
        headers = _clean_headers(rows[0])
        body = [r + [""] * (len(headers) - len(r)) for r in rows[1:max_rows + 1]]
        body = [r[:len(headers)] for r in body]
        if len(rows) - 1 > max_rows:
            raise ParseError(f"Too many rows (limit {max_rows}).")
        return Table(headers, body)
    if ext == "xlsx":
        from openpyxl import load_workbook
        try:
            wb = load_workbook(path, read_only=True, data_only=True)
        except (zipfile.BadZipFile, KeyError) as e:
            raise ParseError("The Excel file is corrupt or unreadable.") from e
        sheets, chosen = [], None
        for ws in wb.worksheets:
            first = next(ws.iter_rows(values_only=True, max_row=1), None)
            sheets.append({"name": ws.title, "columns": _clean_headers(list(first)) if first else [], "rows": max((ws.max_row or 1) - 1, 0)})
            if (sheet and ws.title == sheet) or (not sheet and chosen is None and first):
                chosen = ws
        if sheet and chosen is None:
            raise ParseError(f"Sheet '{sheet}' not found.")
        if chosen is None:
            raise ParseError("The workbook has no data.")
        it = chosen.iter_rows(values_only=True)
        headers = _clean_headers(list(next(it)))
        body = []
        for r in it:
            if not any(c not in (None, "") for c in r):
                continue
            if len(body) >= max_rows:
                raise ParseError(f"Too many rows (limit {max_rows}).")
            r = list(r) + [None] * (len(headers) - len(r))
            body.append(r[:len(headers)])
        wb.close()
        return Table(headers, body, sheet=chosen.title, sheets=sheets)
    raise ParseError(f"Unsupported tabular type .{ext}")


def extract_text(path: Path, ext: str) -> str:
    try:
        if ext in {"txt", "md"}:
            return _decode(path.read_bytes())
        if ext == "pdf":
            from pypdf import PdfReader
            reader = PdfReader(str(path))
            if reader.is_encrypted:
                raise ParseError("The PDF is password-protected.")
            return "\n\n".join((p.extract_text() or "") for p in reader.pages).strip()
        if ext == "docx":
            from docx import Document
            doc = Document(str(path))
            parts = [p.text for p in doc.paragraphs if p.text.strip()]
            for t in doc.tables:
                for row in t.rows:
                    parts.append(" | ".join(c.text.strip() for c in row.cells))
            return "\n".join(parts)
        if ext == "pptx":
            from pptx import Presentation
            prs = Presentation(str(path))
            parts = []
            for i, slide in enumerate(prs.slides, 1):
                parts.append(f"[Slide {i}]")
                for shp in slide.shapes:
                    if shp.has_text_frame and shp.text_frame.text.strip():
                        parts.append(shp.text_frame.text)
            return "\n".join(parts)
    except ParseError:
        raise
    except Exception as e:  # corrupt files surface as a variety of library errors
        raise ParseError(f"Could not read the .{ext} file: {e.__class__.__name__}") from e
    raise ParseError(f"Unsupported document type .{ext}")


def chunk_text(text: str, size: int = 1200, overlap: int = 150) -> list[str]:
    text = text.strip()
    if not text:
        return []
    chunks, i = [], 0
    while i < len(text):
        end = min(i + size, len(text))
        if end < len(text):  # prefer breaking on whitespace
            cut = text.rfind("\n", i + size // 2, end)
            cut = cut if cut != -1 else text.rfind(" ", i + size // 2, end)
            end = cut if cut != -1 else end
        chunks.append(text[i:end].strip())
        if end >= len(text):
            break
        i = max(end - overlap, i + 1)
    return [c for c in chunks if c]
