"""Small, dependency-free helpers: normalisation, number/date parsing, unit conversion, data-file loading."""
import json
import re
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path

from dateutil import parser as dtparser

DATA = Path(__file__).resolve().parent.parent / "data"


@lru_cache
def load_json(name: str) -> dict:
    return json.loads((DATA / f"{name}.json").read_text(encoding="utf-8"))


def norm(s: object) -> str:
    """Lowercase alphanumeric tokens joined by single spaces."""
    return re.sub(r"[^a-z0-9]+", " ", str(s).lower()).strip()


def slug(s: object) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", str(s).strip()).strip("-").upper()


_WORD_MULT = {"k": 1e3, "thousand": 1e3, "lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5,
              "crore": 1e7, "crores": 1e7, "cr": 1e7, "million": 1e6, "mn": 1e6}
_NUM_RE = re.compile(r"^(-?\d+(?:\.\d+)?)\s*([a-z]+)?$")


def parse_number(raw: object, allow_words: bool = False) -> float:
    """Parse '1,25,000', '₹ 4.5', '12%', and (if allow_words) '5 lakh' / '1.5 crore'. Raises ValueError."""
    if isinstance(raw, bool):
        raise ValueError("not a number")
    if isinstance(raw, (int, float)):
        return float(raw)
    s = str(raw).strip().lower()
    s = re.sub(r"(₹|rs\.?|inr|\$|usd|%)", "", s).replace(",", "").strip()
    m = _NUM_RE.match(s)
    if not m:
        raise ValueError(f"'{raw}' is not a number")
    val, word = float(m.group(1)), m.group(2)
    if word:
        if allow_words and word in _WORD_MULT:
            return val * _WORD_MULT[word]
        raise ValueError(f"'{raw}' is not a plain number")
    return val


def parse_date(raw: object, date_format: str = "dayfirst") -> date:
    """date_format: dayfirst (default, Indian convention) | monthfirst | iso. Raises ValueError."""
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    s = str(raw).strip()
    if not s:
        raise ValueError("empty date")
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}([T ].*)?", s):
        return dtparser.isoparse(s).date()
    if date_format == "iso":
        raise ValueError(f"'{raw}' is not an ISO date (YYYY-MM-DD)")
    try:
        return dtparser.parse(s, dayfirst=(date_format == "dayfirst")).date()
    except (ValueError, OverflowError) as e:
        raise ValueError(f"'{raw}' is not a valid date") from e


def _unit_index() -> dict[str, tuple[str, float, str]]:
    idx = {}
    for dim, spec in load_json("units").items():
        for name, f in spec["factors"].items():
            idx[name] = (dim, f, spec["base"])
    return idx


def convert_qty(qty: float, from_unit: str, to_unit: str) -> float | None:
    """Convert between units of the same dimension. None if incompatible/unknown."""
    a, b = from_unit.strip().lower().rstrip("."), to_unit.strip().lower().rstrip(".")
    if a == b:
        return qty
    idx = _unit_index()
    if a in idx and b in idx and idx[a][0] == idx[b][0]:
        return qty * idx[a][1] / idx[b][1]
    return None


def csv_safe(v: object) -> object:
    """Neutralise spreadsheet formula injection in exported cells."""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v
    return v
