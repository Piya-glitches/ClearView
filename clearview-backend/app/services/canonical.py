"""Canonical schema helpers + column-mapping suggestion."""
from dataclasses import dataclass
from difflib import SequenceMatcher

from app.services.parsing import Table
from app.services.util import load_json, norm, parse_date, parse_number

CONFIRM_MIN = 0.6
AUTO_MIN = 0.92


def schemas() -> dict:
    return load_json("canonical")


def schema(category: str) -> dict:
    s = schemas().get(category)
    if s is None:
        raise KeyError(category)
    return s


def categories() -> list[str]:
    return list(schemas().keys())


def key_satisfied(category: str, mapped_fields: set[str]) -> bool:
    sc = schema(category)
    if all(k in mapped_fields for k in sc["key"]):
        return True
    fb = sc.get("key_fallback")
    return bool(fb) and all(k in mapped_fields for k in fb)


def missing_required(category: str, mapped_fields: set[str]) -> list[str]:
    sc = schema(category)
    miss = [f for f, sp in sc["fields"].items() if sp.get("required") and f not in mapped_fields]
    if not key_satisfied(category, mapped_fields):
        miss += [k for k in sc["key"] if k not in mapped_fields and k not in miss]
    return miss


def _compat(spec: dict, samples: list[object], date_format: str = "dayfirst") -> float:
    vals = [v for v in samples if v not in (None, "")]
    if not vals:
        return 1.0
    t, ok = spec["type"], 0
    for v in vals:
        try:
            if t in ("int", "float"):
                parse_number(v)
            elif t == "date":
                parse_date(v, date_format)
            elif t == "enum":
                if norm(v) not in {norm(s) for syns in spec["values"].values() for s in syns}:
                    raise ValueError
            ok += 1
        except (ValueError, TypeError):
            pass
    return ok / len(vals)


def _name_score(field: str, spec: dict, header: str) -> float:
    h = norm(header)
    best = 0.0
    for cand in [norm(field)] + [norm(a) for a in spec.get("aliases", [])]:
        if h == cand:
            return 1.0
        s = SequenceMatcher(None, h, cand).ratio()
        ht, ct = set(h.split()), set(cand.split())
        if ht and ct and (ht <= ct or ct <= ht):
            s = max(s, 0.7)
        best = max(best, s)
    return best


@dataclass
class Suggestion:
    field: str
    column: str | None
    score: float
    status: str  # auto | confirm | unmapped


def suggest_mapping(category: str, table: Table, date_format: str = "dayfirst") -> dict:
    sc = schema(category)
    samples = {h: [r[i] for r in table.rows[:50]] for i, h in enumerate(table.headers)}
    pairs = []
    for f, spec in sc["fields"].items():
        for h in table.headers:
            ns = _name_score(f, spec, h)
            if ns < CONFIRM_MIN:
                continue
            compat = _compat(spec, samples[h], date_format)
            pairs.append((ns * (1.0 if compat >= 0.8 else 0.5 + 0.5 * compat) * (1.0 if compat >= 0.5 else 0.7), compat, f, h))
    pairs.sort(key=lambda p: -p[0])
    used_f, used_h, chosen = set(), set(), {}
    for score, compat, f, h in pairs:
        if f in used_f or h in used_h or score < CONFIRM_MIN:
            continue
        used_f.add(f)
        used_h.add(h)
        chosen[f] = Suggestion(f, h, round(score, 3), "auto" if score >= AUTO_MIN and compat >= 0.8 else "confirm")
    out = []
    for f, spec in sc["fields"].items():
        s = chosen.get(f) or Suggestion(f, None, 0.0, "unmapped")
        out.append({"field": f, "type": spec["type"], "required": bool(spec.get("required")) or f in sc["key"] and not sc.get("key_fallback"),
                    "column": s.column, "score": s.score, "status": s.status,
                    "samples": [str(v) for v in samples.get(s.column, []) if v not in (None, "")][:3] if s.column else []})
    return {"fields": out, "unmapped_columns": [h for h in table.headers if h not in used_h],
            "mapping": {f: s.column for f, s in chosen.items()},
            "needs_confirmation": [f for f, s in chosen.items() if s.status == "confirm"]}
