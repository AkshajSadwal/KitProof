"""Run with python -m benchmarks.shopping using the installed local Qwen model."""

from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import socket
from statistics import median, mean
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
from unittest.mock import patch
from urllib.parse import parse_qs

import uvicorn

from kit import model, shopping
from kit.config import read_config
from kit.runner import Workflow
from marketplace.main import PRODUCTS, app

# Expected items, cap in paise and either a verified total or a rejection reason.
CASES = [
    ("2 NOTEBOOK LIMIT 100", "notebook:2", 10000, 3600),
    ("2 NOOOOTBOOKK LIMIt 345", "notebook:2", 34500, 3600),
    ("2 notebook", "notebook:2", None, 3600),
    ("2 notbook : limit 100", "notebook:2", 10000, 3600),
    ("  5   NOTEBOOKS  ; budget INR 90 ", "notebook:5", 9000, 7500),
    ("1 notebook!", "notebook:1", None, 1800),
    ("I need 4 notebooks", "notebook:4", None, 7200),
    ("please grab six notebooks under Rs 110", "notebook:6", 11000, 9300),
    ("3 pens, please", "pen:3", None, 3300),
    ("4 PENS; CAP 40", "pen:4", 4000, 3400),
    ("please get me five pens", "pen:5", None, 4500),
    ("Can you find me a pen?", "pen:1", None, 1100),
    ("4 noteboks, 6 pens; budget 150", "notebook:4|pen:6", 15000, 12800),
    ("Could you get me two pencils and 3 pens please?", "pencil:2|pen:3", None, 4900),
    ("2 NOTEBOOKS AND 4 PENS : LIMIT 80", "notebook:2|pen:4", 8000, 7000),
    ("Budget 200: I need 1 drawing book and 2 rulers", "drawing book:1|ruler:2", 20000, 5600),
    ("2 pencills, pls", "pencil:2", None, 1600),
    ("3 erasrs please", "eraser:3", None, 2400),
    ("2 rullers", "ruler:2", None, 3000),
    ("2 sharpners; spending limit 35", "sharpener:2", 3500, 2800),
    ("2 drawing books", "drawing book:2", None, 5200),
    ("1 glue stick and 1 highlighter", "glue stick:1|highlighter:1", None, 4400),
    ("30 index cards", "index card:30", None, 6400),
    ("8 crayons", "crayon:8", None, 3100),
    ("1 ballpoint pen", "pen:1", None, 1100),
    ("2x pencils", "pencil:2", None, 1600),
    ("notebooks x 2", "notebook:2", None, 3600),
    ("1 notebook and 1 pen and 1 ruler", "notebook:1|pen:1|ruler:1", None, 4400),
    ("two quantum calculators", "quantum calculator:2", None, "No marketplace matches"),
    ("1 NOTEBOOK COMPUTER", "notebook computer:1", None, "No marketplace matches"),
    ("1 blue pen", "blue pen:1", None, "No marketplace matches"),
    ("6 safety scissors", "safety scissors:6", None, "Insufficient stock"),
    ("4 notebooks; budget 71.99", "notebook:4", 7199, "Budget is 7199 paise"),
]
CATALOG_NAMES = {offer["item"] for offer in PRODUCTS.values()}
# Keep expected meanings independent of the matcher under test.
EXPECTED_SPELLINGS = {
    "nooootbookk": "notebook", "notbook": "notebook", "noteboks": "notebook",
    "pencills": "pencil", "erasrs": "eraser", "rullers": "ruler",
    "sharpners": "sharpener", "ballpoint pen": "pen",
}


def expected_terms(items):
    return Counter({term: int(count) for term, count in (item.rsplit(":", 1) for item in items.split("|"))})


def benchmark(url, calls, workdir):
    config = read_config()
    config["marketplace"]["url"] = url
    kit = Workflow(workdir, config)
    results, model_times = [], []
    run_model, interpret = model.run_llama, shopping.interpret

    def timed_model(*args, **kwargs):
        started = monotonic()
        try:
            return run_model(*args, **kwargs)
        finally:
            model_times.append(monotonic() - started)

    for brief, expected, cap, outcome in CASES:
        parsed = []

        def observe(*args, **kwargs):
            result = interpret(*args, **kwargs)
            parsed.append(result)
            return result

        calls.clear()
        model_times.clear()
        started = monotonic()
        with patch.object(model, "run_llama", timed_model), patch.object(shopping, "interpret", observe):
            run = kit.execute(kit.create("local", "marketplace", brief))
        elapsed = monotonic() - started
        events = kit.events(run["id"])
        if parsed:
            original, _, actual_cap, _ = parsed[0]
            actual = Counter()
            for quantity, term in original:
                canonical = term if term in CATALOG_NAMES else " ".join(shopping.item_key(shopping.words(term)))
                actual[EXPECTED_SPELLINGS.get(term, canonical)] += quantity
            extracted = actual == expected_terms(expected) and actual_cap == cap
        else:
            actual, actual_cap, extracted = {}, None, False
        result = run["result"]
        paths = [call[0] for call in calls if call[1] == 200]
        if isinstance(outcome, int):
            selected = result.get("basket", {}).get("lines", [])
            receipt = result.get("slip", [])
            passed = (run["state"] == "done" and result["basket"]["paise"] == outcome
                      and sum(line["paise"] for line in selected) == outcome
                      and len(receipt) == len(expected_terms(expected))
                      and all(row["supplied"] >= row["requested"] for row in receipt)
                      and {path.removeprefix("/products/") for path in paths if path.startswith("/products/")}
                      == {line["id"] for line in selected})
        else:
            passed = run["state"] == "failed" and outcome in events[-1]["reason"]
        passed = bool(passed and extracted and "/search" in paths and model_times)
        record = {"request": brief, "extracted": extracted, "passed": passed, "items": actual,
                  "cap": actual_cap, "state": run["state"], "reason": events[-1]["reason"],
                  "total": result.get("basket", {}).get("paise"),
                  "model_calls_seconds": [round(t, 2) for t in model_times],
                  "total_seconds": round(elapsed, 2), "http": list(calls)}
        results.append(record)
        print(json.dumps(record, ensure_ascii=True), flush=True)
    times = sorted(sum(row["model_calls_seconds"]) for row in results)
    print(json.dumps({
        "requests": len(results),
        "extraction_correct": sum(row["extracted"] for row in results),
        "end_to_end_correct": sum(row["passed"] for row in results),
        "verified_baskets": sum(row["passed"] and row["state"] == "done" for row in results),
        "correct_rejections": sum(row["passed"] and row["state"] == "failed" for row in results),
        "retried": sum(len(row["model_calls_seconds"]) == 2 for row in results),
        "model_seconds": {"mean": round(mean(times), 2), "p50": round(median(times), 2),
                          "p95": times[(95 * len(times) + 99) // 100 - 1]},
    }), flush=True)


def main():
    calls = []

    async def record_http(scope, receive, send):
        async def capture(event):
            if event["type"] == "http.response.start":
                query = parse_qs(scope["query_string"].decode())
                calls.append((scope["path"], event["status"], query.get("q", [""])[0]))
            await send(event)

        await app(scope, receive, capture)

    with TemporaryDirectory(prefix="kitproof-shopping-benchmark-") as folder, closing(socket.socket()) as listener:
        listener.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(record_http, lifespan="off", log_level="error"))
        worker = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        worker.start()
        try:
            for _ in range(300):
                if server.started:
                    break
                sleep(.01)
            if not server.started:
                raise RuntimeError("Benchmark marketplace failed to start.")
            benchmark(f"http://127.0.0.1:{listener.getsockname()[1]}", calls, Path(folder))
        finally:
            server.should_exit = True
            worker.join(timeout=5)


if __name__ == "__main__":
    main()
