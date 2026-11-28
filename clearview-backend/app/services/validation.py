"""Row validation and normalisation against the canonical schema. Pure: reads reference data via a lookup callback."""
from dataclasses import dataclass, field
from datetime import date

from app.services import canonical
from app.services.parsing import Table
from app.services.util import convert_qty, norm, parse_date, parse_number, slug


@dataclass
class RefIndex:
    """Resolve a user-supplied reference (code or name) to the canonical natural key."""
    by_norm: dict[str, str] = field(default_factory=dict)
    units: dict[str, str] = field(default_factory=dict)  # natural_key -> unit (materials)

    @classmethod
    def build(cls, rows: list[tuple[str, dict]]) -> "RefIndex":
        idx = cls()
        for nk, data in rows:
            idx.by_norm[norm(nk)] = nk
            for alt in (data.get("name"), data.get("material_code"), data.get("supplier_code"), data.get("product_code")):
                if alt:
                    idx.by_norm.setdefault(norm(alt), nk)
            if data.get("unit"):
                idx.units[nk] = str(data["unit"])
        return idx

    def resolve(self, value: object) -> str | None:
        return self.by_norm.get(norm(value))


@dataclass
class ValidationResult:
    total: int = 0
    accepted: list[tuple[int, str, dict]] = field(default_factory=list)  # (row_no, natural_key, data)
    rejected: list[dict] = field(default_factory=list)
    warnings: list[dict] = field(default_factory=list)


def _blank(v: object) -> bool:
    return v is None or (isinstance(v, str) and v.strip() in ("", "-", "n/a", "N/A", "NA", "null", "NULL", "nan"))


def _coerce(name: str, spec: dict, v: object, opts: dict) -> object:
    t = spec["type"]
    if t == "string" or t == "ref":
        return str(v).strip()
    if t in ("int", "float"):
        n = parse_number(v)
        if t == "int":
            if abs(n - round(n)) > 1e-9:
                raise ValueError(f"{name} must be a whole number")
            n = int(round(n))
        if "min" in spec and (n < spec["min"] or (spec.get("exclusive_min") and n == spec["min"])):
            raise ValueError(f"{name} must be {'>' if spec.get('exclusive_min') else '>='} {spec['min']}")
        if "max" in spec and n > spec["max"]:
            raise ValueError(f"{name} must be <= {spec['max']}")
        return n
    if t == "date":
        d = parse_date(v, opts.get("date_format", "dayfirst"))
        if not (2000 <= d.year <= date.today().year + 10):
            raise ValueError(f"{name} {d.isoformat()} is outside a plausible range")
        return d.isoformat()
    if t == "enum":
        for canon, syns in spec["values"].items():
            if norm(v) == norm(canon) or norm(v) in {norm(s) for s in syns}:
                return canon
        raise ValueError(f"{name} '{v}' is not one of {', '.join(spec['values'])}")
    raise ValueError(f"unsupported type {t}")


def validate_table(category: str, table: Table, mapping: dict[str, str | None], options: dict,
                   refs: dict[str, RefIndex]) -> ValidationResult:
    sc = canonical.schema(category)
    fields = sc["fields"]
    col_idx = {f: table.headers.index(c) for f, c in mapping.items() if c and c in table.headers and f in fields}
    res = ValidationResult(total=len(table.rows))

    # a category may reference itself (e.g. substitute material); include this batch's own keys
    refs = dict(refs)
    if any(sp.get("ref") == category for sp in fields.values()):
        own = []
        for row in table.rows:
            kf = sc["key"][0]
            nm = row[col_idx[kf]] if kf in col_idx and not _blank(row[col_idx[kf]]) else None
            alt = row[col_idx["name"]] if "name" in col_idx and not _blank(row[col_idx["name"]]) else None
            if nm or alt:
                own.append((slug(nm or alt) if not nm else str(nm).strip().upper(), {"name": alt}))
        merged = RefIndex.build(own)
        base = refs.get(category, RefIndex())
        merged.by_norm = {**base.by_norm, **merged.by_norm}
        merged.units = {**base.units}
        refs[category] = merged

    seen: dict[str, int] = {}
    for n, row in enumerate(table.rows, start=2):
        errors, warns, out = [], [], {}
        for f, spec in fields.items():
            raw = row[col_idx[f]] if f in col_idx else None
            if _blank(raw):
                if "default" in spec:
                    out[f] = spec["default"]
                elif spec.get("required") and f in col_idx:
                    errors.append(f"{f}: required value is empty")
                continue
            try:
                val = _coerce(f, spec, raw, options)
            except ValueError as e:
                errors.append(f"{f}: {e}")
                continue
            if spec["type"] == "ref":
                idx = refs.get(spec["ref"])
                resolved = idx.resolve(val) if idx else None
                if resolved is None:
                    msg = f"{f}: '{val}' does not match any known {spec['ref']} record"
                    (errors if spec.get("required") else warns).append(msg + ("" if spec.get("required") else " (link left empty)"))
                    continue
                val = resolved
            out[f] = val
        # required fields whose column was never mapped are blocked earlier; guard anyway
        for f, spec in fields.items():
            if spec.get("required") and f not in out and not any(e.startswith(f + ":") for e in errors):
                errors.append(f"{f}: required value is missing")

        # unit conversion (bom / purchase_orders / supplier_materials)
        uc = sc.get("unit_convert")
        if uc and not errors:
            mat = out.get(uc["ref_field"])
            target = refs.get("materials", RefIndex()).units.get(mat) if mat else None
            row_unit = out.pop("unit", None)
            if row_unit and target:
                factor = convert_qty(1.0, row_unit, target)
                if factor is None:
                    errors.append(f"unit: '{row_unit}' cannot be converted to the material's unit '{target}'")
                elif factor != 1.0:
                    for q in uc["qty"]:
                        if q in out:
                            out[q] = out[q] * factor
                    for p in uc["price"]:
                        if p in out:
                            out[p] = out[p] / factor
            if target:
                out["unit"] = target

        # cross-field semantic checks
        if not errors:
            if category == "production" and out["end_date"] < out["start_date"]:
                errors.append("end_date is before start_date")
            if category == "orders" and out.get("order_date") and out["due_date"] < out["order_date"]:
                warns.append("due_date is before order_date")
            if category == "materials" and out.get("substitution_ratio") and not out.get("substitute_material_code"):
                warns.append("substitution_ratio ignored: no substitute material given")

        # natural key
        key = None
        if not errors:
            parts = [out.get(k) for k in sc["key"]]
            if all(p not in (None, "") for p in parts):
                key = "|".join(str(p).strip().upper() for p in parts)
            elif sc.get("key_fallback"):
                fb = [out.get(k) for k in sc["key_fallback"]]
                if all(p not in (None, "") for p in fb[:1]):
                    key = slug("|".join("" if p is None else str(p) for p in fb))
                    if len(sc["key"]) == 1:
                        out[sc["key"][0]] = key
            if key is None:
                errors.append("could not determine a unique key for this row")
        if key is not None:
            if key.lower() in seen:
                errors.append(f"duplicate key '{key}' (first seen at row {seen[key.lower()]})")
            else:
                seen[key.lower()] = n

        if errors:
            res.rejected.append({"row": n, "errors": errors, "raw": {h: ("" if v is None else str(v)) for h, v in zip(table.headers, row)}})
        else:
            res.accepted.append((n, key, out))
        for w in warns:
            res.warnings.append({"row": n, "message": w})
    return res
