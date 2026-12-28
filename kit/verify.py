from collections import Counter
from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)


class Pack(StrictModel):
    id: str = Field(pattern="^[A-E]$")
    books: int = Field(ge=0)
    pens: int = Field(ge=0)
    paise: int = Field(ge=0)


class Catalog(StrictModel):
    packs: list[Pack] = Field(min_length=5, max_length=5)


class Basket(StrictModel):
    ids: list[str] = Field(min_length=1, max_length=5)
    paise: int = Field(ge=0)


class PupilRow(StrictModel):
    pupil: int
    books: list[str]
    pens: list[str]


class Slip(StrictModel):
    rows: list[PupilRow]


# The runner never passes this answer key to an agent or a prompt.
# This is an interface boundary within the local process.
_REFERENCE = (
    ("A", 4, 0, 3000), ("B", 0, 4, 1000), ("C", 2, 2, 1900),
    ("D", 2, 2, 2000), ("E", 4, 4, 3901),
)


def reference_catalog():
    fields = ("id", "books", "pens", "paise")
    return [dict(zip(fields, row)) for row in _REFERENCE]


def check_catalog(payload):
    catalog = Catalog.model_validate(payload).model_dump()["packs"]
    expected = reference_catalog()
    if sorted(catalog, key=lambda pack: pack["id"]) != expected:
        mismatched = [item["id"] for item in expected
                      if [pack for pack in catalog if pack["id"] == item["id"]] != [item]]
        return False, "Parsed quotes differ from the reference catalog.", {"pack_ids": mismatched}
    return True, "All five parsed quotes match the reference catalog.", {"pack_count": 5}


def totals(packs):
    return {field: sum(pack[field] for pack in packs) for field in ("books", "pens", "paise")}


def covers(total, demand):
    return all(total[kind] >= demand["pupils"] * demand[kind + "_per_pupil"]
               for kind in ("books", "pens"))


def best_basket(demand, catalog):
    # Fixed-size demo input makes full enumeration cheap and independently checkable.
    candidates = []
    for mask in range(1 << len(catalog)):
        packs = [pack for index, pack in enumerate(catalog) if mask & (1 << index)]
        total = totals(packs)
        if total["paise"] <= demand["cap"] and covers(total, demand):
            candidates.append((total["paise"], sorted(pack["id"] for pack in packs)))
    if not candidates:
        return None
    cost, ids = min(candidates)
    return {"ids": ids, "paise": cost}


def check_basket(payload, demand, catalog):
    basket = Basket.model_validate(payload)
    packs = [pack for pack in catalog if pack["id"] in basket.ids]
    total = totals(packs)
    checks = {
        "stock": len(packs) == len(basket.ids),
        "quantities": covers(total, demand),
        "arithmetic": total["paise"] == basket.paise,
        "cap": total["paise"] <= demand["cap"],
    }
    best = best_basket(demand, catalog)
    evidence = {"visible_checks": checks, "best": best, "offered": basket.model_dump()}
    if not checks["stock"]:
        unknown = sorted(set(basket.ids) - {pack["id"] for pack in packs})
        reason = ("Basket lists unknown packs " + ", ".join(unknown) + "."
                  if unknown else "Basket lists a pack more than once.")
        return False, reason, evidence
    if not checks["quantities"]:
        return False, "Basket contains too few books or pens.", evidence
    if not checks["arithmetic"]:
        return False, (f"Basket reports {basket.paise} paise. "
                       f"Selected packs total {total['paise']} paise."), evidence
    if not checks["cap"]:
        return False, "Basket exceeds the spending cap.", evidence
    if best != {"ids": sorted(basket.ids), "paise": basket.paise}:
        difference = basket.paise - best["paise"]
        evidence["difference_paise"] = difference
        reason = f"Basket costs {difference} paisa more than necessary." if difference else (
            "Basket fails the alphabetical tie-break.")
        return False, reason, evidence
    return True, "Basket meets the requirements at the verified minimum.", evidence


def check_slip(payload, demand, basket, catalog):
    rows = Slip.model_validate(payload).rows
    pupils = sorted(row.pupil for row in rows)
    expected = list(range(1, demand["pupils"] + 1))
    if pupils != expected:
        missing = sorted(set(expected) - set(pupils))
        if missing:
            return False, "Slip is missing required pupils.", {"missing_pupils": missing}
        return False, "Slip has duplicate or unexpected pupils.", {}
    for kind in ("books", "pens"):
        per_pupil = demand[kind + "_per_pupil"]
        for row in rows:
            count = len(getattr(row, kind))
            if count != per_pupil:
                return False, (f"Pupil {row.pupil} has {count} {kind}. "
                               f"Expected {per_pupil}."), {}
        used = Counter(source for row in rows for source in getattr(row, kind))
        stock = {pack["id"]: pack[kind] for pack in catalog if pack["id"] in basket["ids"]}
        for source, count in used.items():
            if source not in stock:
                return False, f"Slip uses unselected pack {source}.", {}
            if count > stock[source]:
                return False, (f"Slip uses {count} {kind} from pack {source}. "
                               f"Only {stock[source]} available."), {}
    return True, "Every pupil has one of each item within selected stock.", {"pupils": pupils}
