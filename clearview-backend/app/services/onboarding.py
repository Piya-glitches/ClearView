"""Schema-backed onboarding: deterministic next-question selection, strict answer parsing, versioned facts."""
import re

from sqlalchemy.orm import Session

from app.models import Fact, Record, Workspace
from app.services.util import load_json, norm, parse_number

SOURCES = {"typed", "option", "voice", "file", "llm_extracted"}


class AnswerError(ValueError):
    pass


def items() -> list[dict]:
    return load_json("checklist")["items"]


def item(key: str) -> dict:
    for it in items():
        if it["key"] == key:
            return it
    raise KeyError(key)


def current_facts(db: Session, ws_id: str) -> dict[str, Fact]:
    return {f.key: f for f in db.query(Fact).filter_by(workspace_id=ws_id, is_current=True)}


def fact_values(db: Session, ws_id: str) -> dict:
    return {k: f.value for k, f in current_facts(db, ws_id).items() if f.status in ("confirmed", "unconfirmed")}


def _applicable(it: dict, values: dict) -> bool:
    dep = it.get("depends_on")
    return not dep or all(norm(values.get(k, "")) == norm(v) for k, v in dep.items())


def parse_answer(it: dict, raw: object) -> tuple[object, float, list[str]]:
    """Return (normalised value, confidence, warnings). Raises AnswerError."""
    t, warns = it["type"], []
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        raise AnswerError("An answer is required (or skip this question).")
    if t == "text":
        v = re.sub(r"\s+", " ", str(raw)).strip()
        if len(v) > 500:
            raise AnswerError("Please keep this under 500 characters.")
        return v, 1.0, warns
    if t == "enum":
        if isinstance(raw, dict):
            raw = raw.get("value") if raw.get("value") != "other" else raw.get("other_text")
        s = norm(raw)
        for o in it["options"]:
            if s in (norm(o["value"]), norm(o["label"])):
                return o["value"], 1.0, warns
        if it.get("allow_other"):
            warns.append("Saved as a custom answer outside the suggested options.")
            return {"value": "other", "other_text": str(raw).strip()[:200]}, 0.7, warns
        raise AnswerError(f"Choose one of: {', '.join(o['value'] for o in it['options'])}")
    if t == "number":
        try:
            n = parse_number(raw, allow_words=True)
        except ValueError as e:
            raise AnswerError(str(e)) from e
        if "min" in it and n < it["min"]:
            raise AnswerError(f"Must be at least {it['min']}")
        return n, 0.9 if isinstance(raw, str) else 1.0, warns
    if t == "list":
        parts = raw if isinstance(raw, list) else re.split(r"[,;\n]|\band\b", str(raw))
        out, seen = [], set()
        for p in parts:
            p = re.sub(r"\s+", " ", str(p)).strip()
            if p and norm(p) not in seen:
                seen.add(norm(p))
                out.append(p)
        if not out:
            raise AnswerError("Please give at least one item.")
        if len(out) > 30:
            raise AnswerError("Too many items (max 30).")
        return out, 1.0, warns
    if t == "bool":
        s = norm(raw)
        if s in ("yes", "y", "true", "1", "haan", "ha"):
            return True, 1.0, warns
        if s in ("no", "n", "false", "0", "nahi", "nahin"):
            return False, 1.0, warns
        raise AnswerError("Please answer yes or no.")
    raise AnswerError(f"{t} questions are answered by uploading a file.")


def save_fact(db: Session, ws: Workspace, key: str, value: object, status: str, source_type: str, confidence: float) -> Fact:
    prev = db.query(Fact).filter_by(workspace_id=ws.id, key=key, is_current=True).one_or_none()
    version = 1
    if prev:
        prev.is_current = False
        version = prev.version + 1
    f = Fact(workspace_id=ws.id, key=key, value=value, status=status, source_type=source_type, confidence=confidence, version=version)
    db.add(f)
    if key == "owner_name" and isinstance(value, str):
        ws.owner_name = value
    db.commit()
    return f


def item_states(db: Session, ws: Workspace) -> list[dict]:
    facts, values = current_facts(db, ws.id), fact_values(db, ws.id)
    counts = {c: n for c, n in db.query(Record.category, _count()).filter_by(workspace_id=ws.id).group_by(Record.category)}
    out = []
    for it in items():
        if not _applicable(it, values):
            continue
        f = facts.get(it["key"])
        if it["type"] == "file_request":
            n = counts.get(it["file_category"], 0)
            state = "confirmed" if n else ("skipped" if f and f.status == "skipped" else "missing")
            value = {"records": n} if n else None
        else:
            state = f.status if f else "missing"
            value = f.value if f else None
        out.append({"key": it["key"], "label": it["label"], "section": it["section"], "type": it["type"],
                    "required": it["required"], "state": state, "value": value,
                    "source_type": f.source_type if f else None, "version": f.version if f else None})
    return out


def _count():
    from sqlalchemy import func
    return func.count(Record.id)


def render_question(it: dict, lang: str, values: dict) -> dict:
    tmpl = it["prompt"].get(lang) or it["prompt"]["en"]
    ctx = {k: (v if isinstance(v, str) else (v.get("other_text") if isinstance(v, dict) else str(v))) for k, v in values.items() if v is not None}
    ctx.setdefault("owner_name", "there")
    ctx.setdefault("business_name", "your business")
    prompt = tmpl.format_map(_Safe(ctx))
    return {"key": it["key"], "type": it["type"], "label": it["label"], "section": it["section"], "prompt": prompt,
            "options": it.get("options"), "allow_other": it.get("allow_other", False), "required": it["required"],
            "file_category": it.get("file_category"), "can_skip": True,
            "consequential": it.get("consequential", False)}


class _Safe(dict):
    def __missing__(self, k):
        return "{" + k + "}"


def next_question(db: Session, ws: Workspace) -> dict | None:
    """Deterministic: required-missing, then optional-missing, then skipped items. The LLM only rephrases the result."""
    states = item_states(db, ws)
    values = fact_values(db, ws.id)
    for pred in (lambda s: s["state"] == "missing" and s["required"],
                 lambda s: s["state"] == "missing",
                 lambda s: s["state"] == "unconfirmed",
                 lambda s: s["state"] == "skipped"):
        for s in states:
            if pred(s):
                q = render_question(item(s["key"]), ws.language, values)
                q["state"] = s["state"]
                return q
    return None


def progress(states: list[dict]) -> dict:
    req = [s for s in states if s["required"]]
    done = [s for s in req if s["state"] == "confirmed"]
    return {"required_total": len(req), "required_confirmed": len(done),
            "percent": round(100 * len(done) / len(req)) if req else 100,
            "missing_required": [s["key"] for s in req if s["state"] != "confirmed"]}
