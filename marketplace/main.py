from fastapi import FastAPI, HTTPException, Query

from .matching import resolve

app = FastAPI(title="School Supplies Marketplace")

# Two offers per item, each with (units per pack, paise, packs in stock).
_OFFERS = [
    ("Paper", "notebook", (1, 1800, 24), (5, 7500, 12)),
    ("Paper", "drawing book", (1, 2600, 16), (3, 6900, 6)),
    ("Paper", "graph paper", (10, 2400, 20), (50, 9900, 7)),
    ("Paper", "index card", (25, 3200, 8), (100, 9900, 3)),
    ("Writing", "pen", (1, 1100, 30), (4, 3400, 8)),
    ("Writing", "pencil", (2, 1600, 25), (10, 6300, 9)),
    ("Writing", "highlighter", (1, 2000, 12), (4, 6700, 4)),
    ("Writing", "marker", (1, 1700, 14), (6, 8500, 5)),
    ("Writing", "eraser", (2, 1200, 22), (12, 5900, 6)),
    ("Writing", "sharpener", (1, 1400, 16), (5, 5900, 4)),
    ("Geometry", "ruler", (1, 1500, 20), (5, 6100, 4)),
    ("Geometry", "protractor", (1, 1800, 5), (4, 6200, 2)),
    ("Art", "crayon", (8, 3100, 15), (24, 7900, 4)),
    ("Art", "paintbrush", (1, 2200, 10), (5, 9200, 4)),
    ("Art", "glue stick", (1, 2400, 17), (4, 8100, 5)),
    ("Art", "safety scissors", (1, 3800, 2), (3, 9900, 1)),
    ("Classroom", "folder", (1, 1900, 18), (5, 8000, 4)),
    ("Classroom", "pencil case", (1, 6900, 9), (3, 17900, 3)),
]

PRODUCTS = {}
for index, (category, item, *offers) in enumerate(_OFFERS, start=1):
    for brand, (units, paise, stock), suffix in zip(("Paperfin", "Inkfern"), offers, "AB"):
        product_id = f"SCH-{index:02}{suffix}"
        PRODUCTS[product_id] = {
            "id": product_id, "name": f"{brand} {item.title()} · {units} per pack",
            "category": category, "item": item, "paise": paise,
            "pack_quantity": units, "stock": stock,
        }


def normalize(text):
    return " ".join(text.casefold().split())


@app.get("/search")
def search(q: str = Query(min_length=1, max_length=100)):
    query = normalize(q)
    matches = [
        product for product in PRODUCTS.values()
        if query in {product["id"].casefold(), normalize(product["name"])}
    ]
    suggestions = []
    if not matches:
        item, suggestions = resolve(query, {product["item"] for product in PRODUCTS.values()})
        matches = [product for product in PRODUCTS.values() if product["item"] == item]
    return {"query": q, "currency": "INR", "count": len(matches), "products": matches,
            "suggestions": suggestions}


@app.get("/products/{product_id}")
def product(product_id: str):
    match = PRODUCTS.get(product_id.upper())
    if match is None:
        raise HTTPException(404, "Product not found.")
    return match
