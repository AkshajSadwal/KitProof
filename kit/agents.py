from itertools import combinations


def optimize(catalog, demand):
    candidates = []
    for count in range(1, len(catalog) + 1):
        for group in combinations(catalog, count):
            ids = sorted(pack["id"] for pack in group)
            candidates.append((sum(pack["paise"] for pack in group), ids, group))
    for cost, ids, group in sorted(candidates):
        sufficient = all(sum(pack[item] for pack in group) >=
                         demand["pupils"] * demand[item + "_per_pupil"]
                         for item in ("books", "pens"))
        if cost <= demand["cap"] and sufficient:
            return {"ids": ids, "paise": cost}
    return None


def pack_kits(catalog, basket, demand):
    stock = {kind: [pack["id"] for pack in catalog if pack["id"] in basket["ids"]
                    for _ in range(pack[kind])] for kind in ("books", "pens")}
    rows = []
    for index in range(demand["pupils"]):
        row = {"pupil": index + 1}
        for kind, sources in stock.items():
            count = demand[kind + "_per_pupil"]
            row[kind] = sources[index * count:(index + 1) * count]
        rows.append(row)
    return {"rows": rows}
