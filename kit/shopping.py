"""Interpret shopping text, then plan and verify baskets against HTTP results."""

from decimal import Decimal
import json
import re
import unicodedata

from . import model
from .identity import canonical
from .market_provider import AmbiguousQuery, MarketplaceError

FIXTURE = "marketplace"
DEFAULT_URL = "http://127.0.0.1:8001"
GRAMMAR = r'''
root ::= "{" ws "\"items\"" ws ":" ws "[" ws row (ws "," ws row){0,5} ws "]" ws "," ws "\"budget\"" ws ":" ws price ws "}"
row ::= "[" ws [1-9] [0-9]{0,2} ws "," ws literal ws "," ws term ws "]"
literal ::= "\"" source-word (" " source-word){0,7} "\""
term ::= "\"" [a-zA-Z0-9 \-]{1,80} "\""
price ::= "\"" ([0-9]{1,7} ("." [0-9]{1,2})?)? "\""
ws ::= [ \t\n\r]{0,4}
'''
PRICE = r"[0-9]{1,7}(?:\.[0-9]{1,2})?"
GROUPED_PRICE = r"[0-9]{1,3}(?:,[0-9]{3}){1,2}(?:\.[0-9]{1,2})?"
BUDGET = re.compile(
    rf"\b(?:budget(?:\s+(?:of|is|limit))?|(?:spending\s+)?limit|under|up to|at most|within|"
    rf"no more than|cap(?:\s+of)?|max(?:imum)?)\s*[:=]?\s*(?:₹|inr|rs\.?)?\s*"
    rf"({GROUPED_PRICE}|{PRICE})(?!\d|[.,]\d)", re.IGNORECASE,
)
FORMAT = "Enter quantities and item names, for example 4 notebooks, 6 pens; budget ₹150."
SMALL_COUNTS = {word: number for number, word in enumerate(
    "one two three four five six seven eight nine ten".split(), start=1)}


class ShoppingError(ValueError):
    pass


def split_budget(text):
    budget = BUDGET.search(text)
    if not budget:
        return text, None
    cap = int(Decimal(budget[1].replace(",", "")) * 100)
    return (text[:budget.start()] + " " + text[budget.end():]).strip(" ,;:"), cap


def mock_requirements(brief):
    text, cap = split_budget(brief.strip().rstrip("."))
    text = re.sub(r"^(?:i (?:need|want)|please (?:find|get)|find|get|buy)\s+", "",
                  text.strip(), flags=re.IGNORECASE)
    items = []
    for part in re.split(r"\s*,\s*(?:and\s+)?|\s+and\s+|\s*;\s*|\n", text, flags=re.IGNORECASE):
        line = re.fullmatch(r"([1-9]\d{0,2})\s+([a-z][a-z0-9 \-]{0,79})", part.strip(), re.IGNORECASE)
        if not line or int(line[1]) > 100:
            raise ShoppingError(FORMAT)
        items.append((int(line[1]), " ".join(line[2].lower().split())))
    if not 1 <= len(items) <= 6:
        raise ShoppingError("Enter between one and six items, with up to 100 units per item.")
    return items, cap


def words(text):
    return re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", text.casefold())


def singular(word):
    if word.endswith(("ches", "shes", "sses", "xes", "zzes")):
        return word[:-2]
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith("s") and not word.endswith(("ss", "is", "us")):
        return word[:-1]
    return word


def item_key(tokens):
    return (*tokens[:-1], singular(tokens[-1])) if tokens else ()


def explicit_count(token):
    return int(token) if token.isdecimal() else SMALL_COUNTS.get(token)


def retry_grammar(grammar, source):
    parts = re.split(r"\s*(?:[,;]|\band\b)\s*", source.strip(" .,:;!?"))
    counted = [re.fullmatch(r"([1-9]\d{0,2})\s+([a-z0-9 -]{1,80})", part) for part in parts]
    if not 2 <= len(counted) <= 6 or not all(counted):
        return grammar
    # Clearly counted clauses can pin one row per item while Qwen still generates the queries.
    rows = [f"required-{index}" for index in range(len(counted))]
    grammar = grammar.replace('row (ws "," ws row){0,5}', ' ws "," ws '.join(rows))
    for name, match in zip(rows, counted):
        product = json.dumps(json.dumps(match[2].strip()))
        grammar += f'{name} ::= "[" ws "{match[1]}" ws "," ws {product} ws "," ws term ws "]"\n'
    return grammar


def validate_interpretation(output, source, explicit_cap):
    parsed = model.read_model_json(output, "items")
    rows = parsed["items"]
    price = parsed.get("budget")
    if (not isinstance(rows, list) or not 1 <= len(rows) <= 6 or not isinstance(price, str)
            or (price and not re.fullmatch(PRICE, price))):
        raise model.ModelError("Return up to six shopping items and an optional numeric INR budget.")
    cap = explicit_cap if explicit_cap is not None else int(Decimal(price) * 100) if price else None
    if explicit_cap is None and cap is not None:
        amounts = {int(Decimal(value) * 100) for value in re.findall(rf"(?<![\d.]){PRICE}(?!\d|\.\d)", source)}
        if cap not in amounts:
            raise model.ModelError("Could not confirm the budget. Use an INR amount or leave it blank.")

    tokens = words(source)
    used_items = set()
    used_counts = set()
    original, queries = [], []
    for row in rows:
        if (not isinstance(row, list) or len(row) != 3 or type(row[0]) is not int
                or any(not isinstance(value, str) or not words(value) for value in row[1:])):
            raise model.ModelError("Each item needs a quantity, its original wording and a search query.")
        quantity, raw, corrected = row
        name = words(raw)
        if len(name) > 1 and name[0] in {"a", "an"}:
            name = name[1:]
        query = " ".join(words(corrected))
        size = len(name)
        matches = [
            index for index in range(len(tokens) - size + 1)
            if item_key(tokens[index:index + size]) == item_key(name)
        ]
        if not matches:
            raise model.ModelError(f"Copy the item wording from the request. Could not ground {raw}.")
        start = next((index for index in matches
                      if not any(i in used_items for i in range(index, index + size))), None)
        if start is None:
            continue  # The model emitted a second row for the same mention.
        end = start + size
        used_items.update(range(start, end))
        term = " ".join(tokens[start:end])
        count_index = start - 1
        if end + 1 < len(tokens) and tokens[end] == "x":
            count_index = end + 1
        count = explicit_count(tokens[count_index]) if count_index >= 0 else None
        if count is not None:
            quantity = count
            used_counts.add(count_index)
        if not 1 <= quantity <= 100:
            raise model.ModelError("Each requested item needs 1 to 100 units.")
        original.append((quantity, term))
        queries.append((quantity, query))

    # Catch a count whose product or modifier the model may have omitted.
    missing_counts = [index for index, token in enumerate(tokens)
                      if explicit_count(token) is not None and index not in used_items | used_counts]
    if missing_counts:
        missing = ", ".join(" ".join(tokens[index:index + 2]) for index in missing_counts)
        raise model.ModelError(f"Include every requested quantity and its complete product name. Review {missing}.")
    return original, queries, cap


def interpret(brief, mode, settings, *, checkpoint=lambda: None):
    if mode == "mock":
        original, cap = mock_requirements(brief)
        return original, original, cap, {"mode": "mock"}

    source = unicodedata.normalize("NFKC", brief).casefold()
    source = re.sub(r"[\u2010-\u2015]", "-", source)
    source = re.sub(r"(?<=\d)\s*[x×](?=\s*[a-z])", " ", source)
    source = re.sub(r"\s*[&+]\s*", " and ", source)
    source, explicit_cap = split_budget(source)
    source = " ".join(source.split()).strip(" ,;:!?")
    source = re.sub(r"(?:[ ,;]+)(?:please|pls)\.?$", "", source)
    source = re.sub(r"^(?:(?:can|could|would|will) you |please )"
                    r"(?:find|get|grab|buy|show|order)(?: me| us)?\s+", "", source)
    vocabulary = sorted({word for word in words(source) if explicit_count(word) is None})
    if not vocabulary:
        raise model.ModelError("Name the school supplies you want.")
    grammar = GRAMMAR + "\nsource-word ::= " + " | ".join(map(json.dumps, vocabulary)) + "\n"
    if explicit_cap is not None or not re.search(r"₹|\b(?:inr|rs|rupees?|budget|limit|spend|cap)\b", source):
        grammar = re.sub(r"(?m)^price ::= .*", lambda _: r'price ::= "\"\""', grammar)
    prompt = (
        "Return compact JSON with items and budget keys. Budget is an empty string when no amount is in the list. "
        "Each item row is [count, full item name copied from the list, search query]. "
        "Use the same name for search unless correcting a typo. Keep all modifiers and unknown items. "
        "Return each requested item once. Never treat money or polite wording as an item. "
    )
    seconds = 0.0
    correction = ""
    prompt_source = source
    active_grammar = grammar
    for attempt in (1, 2):
        checkpoint()
        try:
            output, evidence = model.run_llama(prompt + correction + "List: " + json.dumps(prompt_source, ensure_ascii=True),
                                               active_grammar, {**settings, "tokens": max(settings["tokens"], 240)})
        except model.ModelProcessError:
            if attempt == 2:
                raise
            continue
        seconds += evidence.get("seconds", 0)
        try:
            original, queries, cap = validate_interpretation(output, source, explicit_cap)
            return original, queries, cap, {**evidence, "seconds": round(seconds, 2), "attempts": attempt}
        except model.ModelError as exc:
            if attempt == 2:
                raise
            correction = f"Correct your extraction. {exc} Use only products actually requested. "
            prompt_source = re.sub(r"\b(?:" + "|".join(SMALL_COUNTS) + r")\b",
                                   lambda match: str(SMALL_COUNTS[match[0]]), source)
            active_grammar = retry_grammar(grammar, prompt_source)


def search(provider, original, queries, cap, checkpoint):
    items = []
    used = set()
    for (quantity, term), (_, query) in zip(original, queries):
        checkpoint()
        matches = provider.search(term)
        if not matches:
            raise ShoppingError(f"No marketplace matches for {term}.")
        if query != term:
            checkpoint()
            try:
                corrected = provider.search(query)
            except AmbiguousQuery:
                corrected = {}  # Only a suggestion was ambiguous. The original already matched.
            if corrected and matches != corrected:
                raise ShoppingError(f"Model query {query} does not match the requested item {term}.")
            # A failed suggestion can safely leave the original HTTP match in place.
            query = query if corrected else term
        item_names = {offer["item"] for offer in matches.values()}
        if len(item_names) == 1:
            canonical_name = next(iter(item_names))
            if item_key(words(query)) != item_key(words(canonical_name)):
                checkpoint()
                if provider.search(canonical_name) == matches:
                    query = canonical_name
        if used.intersection(matches):
            raise ShoppingError("Combine repeated or overlapping items into one quantity.")
        used.update(matches)
        items.append({"term": term, "query": query, "quantity": quantity, "products": matches})
    return {"items": items, "cap": cap}


def search_summary(snapshot):
    searches = []
    for item in snapshot["items"]:
        entry = {key: item[key] for key in ("term", "query", "quantity")}
        entry["matches"] = len(item["products"])
        if item["term"] != item["query"]:
            entry["correction_reason"] = "Both spellings returned identical marketplace offers."
        searches.append(entry)
    return searches


def cheapest_packs(quantity, products):
    # Positive prices make totals above quantity + largest pack - 1 unnecessary.
    limit = quantity + max(offer["pack_quantity"] for offer in products.values()) - 1
    costs = {0: (0, ())}
    for product_id, offer in sorted(products.items()):
        units = offer["pack_quantity"]
        updated = {}
        for supplied, (cost, packs) in costs.items():
            for count in range(min(offer["stock"], (limit - supplied) // units) + 1):
                total = supplied + count * units
                proposed = cost + count * offer["paise"], packs + (((product_id, count),) if count else ())
                if total not in updated or proposed < updated[total]:
                    updated[total] = proposed
        costs = updated
    feasible = [(cost, total, packs) for total, (cost, packs) in costs.items() if total >= quantity]
    if not feasible:
        return None
    _, _, packs = min(feasible)
    return packs


def optimize(snapshot):
    lines = []
    for item in snapshot["items"]:
        offers = item["products"]
        packs = cheapest_packs(item["quantity"], offers)
        if packs is None:
            available = sum(offer["stock"] * offer["pack_quantity"] for offer in offers.values())
            raise ShoppingError(f"Insufficient stock for {item['term']}. Requested {item['quantity']}, available {available}.")
        for product_id, count in packs:
            offer = offers[product_id]
            lines.append({"id": product_id, "name": offer["name"], "packs": count,
                          "units": count * offer["pack_quantity"], "paise": count * offer["paise"]})
    cost = sum(line["paise"] for line in lines)
    if snapshot["cap"] is not None and cost > snapshot["cap"]:
        raise ShoppingError(f"Cheapest basket costs {cost} paise. Budget is {snapshot['cap']} paise.")
    return {"lines": lines, "paise": cost}


def verify_inventory(provider, snapshot, basket, checkpoint):
    offers = {product_id: offer for item in snapshot["items"] for product_id, offer in item["products"].items()}
    for line in basket["lines"]:
        checkpoint()
        current = provider.product(line["id"])
        earlier = offers[line["id"]]
        if any(current[key] != earlier[key] for key in ("name", "item", "paise", "pack_quantity")):
            raise MarketplaceError(f"Marketplace product {line['id']} changed after search.")
        if current["stock"] < line["packs"]:
            raise MarketplaceError(f"Insufficient stock for {line['id']} at final lookup.")


def receipt(snapshot, basket):
    return {"rows": [
        {"query": item["query"], "requested": item["quantity"],
         "supplied": sum(line["units"] for line in basket["lines"] if line["id"] in item["products"])}
        for item in snapshot["items"]
    ]}


def check_work(action, payload, result):
    snapshot = result.get("marketplace")
    if snapshot is None or (action == "slip" and not result.get("inventory_verified")):
        return False, "Marketplace verification evidence is missing.", {}
    if action == "catalog":
        expected = snapshot
        success = "Search results match the marketplace HTTP responses."
        failure = "Catalog differs from the marketplace HTTP responses."
        evidence = {"searches": search_summary(snapshot)}
    elif action == "basket":
        expected = optimize(snapshot)
        success = "Basket matches the minimum cost with available stock and the requested budget."
        failure = "Basket differs from the verified minimum-cost marketplace basket."
        evidence = {"best": expected}
    else:
        expected = receipt(snapshot, result["basket"])
        success = "Product lookups verified price and stock. All requested units are covered."
        failure = "Receipt quantities differ from the verified marketplace basket."
        evidence = {"inventory_verified": True}
    valid = canonical(payload) == canonical(expected)
    return valid, success if valid else failure, evidence
