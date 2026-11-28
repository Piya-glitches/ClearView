"""Match an event's affected entities against the local business graph using a controlled vocabulary."""
from dataclasses import dataclass

from app.services.snapshot import Snapshot
from app.services.util import load_json, norm


@dataclass(frozen=True)
class Match:
    entity_type: str  # material | supplier | product | business_region | sector
    entity_code: str
    reason: str
    score: float


def _has_phrase(text: str, phrase: str) -> bool:
    return f" {phrase} " in f" {text} "


def concepts(text: str) -> set[str]:
    t, v = norm(text), load_json("vocab")["materials"]
    return {c for c, syns in v.items() if any(_has_phrase(t, norm(s)) for s in syns)}


def _broader(cs: set[str]) -> set[str]:
    b = load_json("vocab")["broader"]
    return cs | {p for c in cs for p in b.get(c, [])}


def _affects(cs: set[str]) -> set[str]:
    a = load_json("vocab")["affects"]
    return {p for c in cs for p in a.get(c, [])}


def region_ids(text: str) -> set[str]:
    t = norm(text)
    return {r for r, syns in load_json("vocab")["regions"].items() if any(_has_phrase(t, norm(s)) for s in syns)}


def _tokens_overlap(a: str, b: str) -> bool:
    ta, tb = set(norm(a).split()), set(norm(b).split())
    return bool(ta and tb) and (ta <= tb or tb <= ta)


def match_materials(snap: Snapshot, terms: list[str]) -> list[Match]:
    out = {}
    for term in terms:
        ec = concepts(term)
        direct, via_aff = ec, _affects(ec)
        for code, m in snap.materials.items():
            text = " ".join(str(m.get(k, "")) for k in ("material_code", "name", "category")) + " " + code
            mc = concepts(text)
            mb = _broader(mc)
            if norm(term) in (norm(code), norm(m.get("name", ""))):
                out[code] = Match("material", code, f"'{term}' is exactly this material", 1.0)
            elif direct & mb:
                score = 0.95 if direct & mc else 0.8
                out.setdefault(code, Match("material", code, f"'{term}' covers {m.get('name', code)}", score))
            elif via_aff & mb:
                out.setdefault(code, Match("material", code, f"'{term}' is an upstream driver of {m.get('name', code)}", 0.6))
            elif not ec and _tokens_overlap(term, text):
                out.setdefault(code, Match("material", code, f"name match on '{term}'", 0.6))
    return list(out.values())


def match_suppliers(snap: Snapshot, terms: list[str]) -> list[Match]:
    out = {}
    for term in terms:
        for code, s in snap.suppliers.items():
            if norm(term) in (norm(code), norm(s.get("name", ""))):
                out[code] = Match("supplier", code, f"'{term}' is this supplier", 1.0)
            elif _tokens_overlap(term, s.get("name", "")):
                out.setdefault(code, Match("supplier", code, f"'{term}' resembles supplier name '{s.get('name')}'", 0.7))
    return list(out.values())


def match_products(snap: Snapshot, terms: list[str]) -> list[Match]:
    out = {}
    for term in terms:
        for code, p in snap.products.items():
            if _tokens_overlap(term, f"{p.get('name', '')} {p.get('category', '')}") or norm(term) == norm(code):
                out[code] = Match("product", code, f"'{term}' relates to product {p.get('name', code)}", 0.8)
    return list(out.values())


def _supplier_regions(s: dict) -> set[str]:
    ids = set()
    for k in ("state", "city", "country"):
        if s.get(k):
            ids |= region_ids(str(s[k]))
    if ids - {"india"}:
        ids.add("india")
    return ids


def match_regions(snap: Snapshot, terms: list[str], supplier_hits: bool) -> list[Match]:
    ev = set().union(*[region_ids(t) for t in terms]) if terms else set()
    out = []
    if not ev:
        return out
    nat = load_json("vocab")["national_region"]
    if supplier_hits:
        for code, s in snap.suppliers.items():
            common = (ev & _supplier_regions(s))
            if common:
                out.append(Match("supplier", code, f"supplier located in affected region ({', '.join(sorted(common))})", 0.7))
    own = set(region_ids(str(snap.facts.get("location_state", ""))))
    for r in snap.facts.get("operating_regions") or []:
        own |= region_ids(str(r))
    if own:
        own.add(nat)
        common = ev & own
        if common:
            out.append(Match("business_region", ",".join(sorted(common)), "event region overlaps where the business operates", 0.7))
    return out


def match_sector(snap: Snapshot, sectors: list[str]) -> list[Match]:
    mine = [norm(snap.facts.get(k, "")) for k in ("sector", "manufacturing_subtype")]
    mine = [m for m in mine if m]
    return [Match("sector", s, f"event is tagged for sector '{s}'", 0.5) for s in sectors if any(norm(s) in (m, m.replace(" ", "")) or _tokens_overlap(s, m) for m in mine)]


def match_event(snap: Snapshot, d: dict, event_type: str) -> list[Match]:
    supply_type = event_type in ("supply_disruption", "supplier_shutdown", "weather", "infrastructure", "geopolitical")
    ms = match_materials(snap, d.get("affected_materials", []))
    ss = match_suppliers(snap, d.get("affected_suppliers", []))
    ps = match_products(snap, d.get("affected_products", []))
    rs = match_regions(snap, d.get("affected_regions", []), supplier_hits=supply_type)
    sec = match_sector(snap, d.get("sectors", []))
    seen, out = set(), []
    for m in ms + ss + ps + rs + sec:
        k = (m.entity_type, m.entity_code)
        if k not in seen:
            seen.add(k)
            out.append(m)
    return out
