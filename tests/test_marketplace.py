from contextlib import closing
import socket
from threading import Event, Thread
import time

from fastapi.testclient import TestClient
import pytest
import uvicorn

from kit import model
from kit.api import make_app, operator_token
from kit.config import read_config
from kit.market_provider import Marketplace
from kit.runner import Workflow
from marketplace.main import PRODUCTS, app


@pytest.fixture(scope="module")
def market_url():
    with closing(socket.socket()) as listener:
        listener.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", lifespan="off"))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.01)
            assert server.started
            yield f"http://127.0.0.1:{listener.getsockname()[1]}"
        finally:
            server.should_exit = True
            thread.join(timeout=5)


def workflow(tmp_path, url):
    config = read_config()
    config["marketplace"]["url"] = url
    return Workflow(tmp_path, config)


@pytest.mark.parametrize("spelling, item", [
    ("  NOOOOTBOOKKS  ", "notebook"),
    ("PENNNCIILLL   CAAASES", "pencil case"),
    ("note  books", "notebook"),
    ("pencel", "pencil"),
    ("penciles", "pencil"),
    ("sharpners", "sharpener"),
    ("notebuk", "notebook"),
    ("eraesrs", "eraser"),
    ("paintbrushes", "paintbrush"),
    ("ballpoint pens", "pen"),
])
def test_marketplace_spelling(market_url, spelling, item):
    provider = Marketplace(market_url)
    matches = provider.search(spelling)
    assert matches == provider.search(item)
    assert {offer["item"] for offer in matches.values()} == {item}


def test_severe_typo_verified_and_logged(tmp_path, market_url):
    kit = workflow(tmp_path, market_url)
    run = kit.execute(kit.create("mock", "marketplace", "2 NOOOOTBOOKK LIMIt 345"))
    assert run["state"] == "done"
    assert run["result"]["marketplace"]["cap"] == 34500
    assert run["result"]["basket"]["paise"] == 3600
    assert run["result"]["slip"] == [{"query": "notebook", "requested": 2, "supplied": 2}]
    event = next(e for e in kit.events(run["id"]) if e["action"] == "catalog")
    entry, = event["evidence"]["searches"]
    assert (entry["term"], entry["query"]) == ("nooootbookk", "notebook")
    assert "identical marketplace offers" in entry["correction_reason"]
    kit.execute(kit.create("mock", "marketplace", "2 notebooks"))
    assert {agent["score"] for agent in kit.profiles()} == {55}


def test_model_cannot_resolve_ambiguous_word(tmp_path, market_url, monkeypatch):
    monkeypatch.setattr(model, "run_llama", lambda *args:
                        ('{"items":[[2,"books","notebooks"]],"budget":""}', {"mode": "local"}))
    kit = workflow(tmp_path, market_url)
    run = kit.execute(kit.create("local", "marketplace", "2 books"))
    assert run["state"] == "failed" and not run["result"]
    assert "Please clarify 'books'. Did you mean drawing book or notebook?" in kit.events(run["id"])[-1]["reason"]
    assert {agent["score"] for agent in kit.profiles()} == {50}


def test_marketplace_search_and_model_typo_correction(tmp_path, market_url, monkeypatch):
    assert 30 <= len(PRODUCTS) <= 50
    provider = Marketplace(market_url)
    assert provider.search("noteboks") == provider.search("notebook")
    assert provider.search("notebook computer") == {}
    assert provider.product("SCH-01A")["pack_quantity"] == 1

    def respond(prompt, grammar, settings):
        assert "noteboks" in prompt and '"noteboks"' in grammar
        return '{"items":[[4,"noteboks","notebooks"],[6,"pens","pens"]],"budget":"150"}', {"mode": "local"}

    monkeypatch.setattr(model, "run_llama", respond)
    kit = workflow(tmp_path, market_url)
    with TestClient(make_app(tmp_path, kit, pace=0)) as client:
        headers = {"X-Operator-Token": operator_token(tmp_path)}
        body = {"fixture": "marketplace", "mode": "local", "requirements": "4 noteboks, 6 pens; budget INR 150"}
        assert client.post("/runs", json=body).status_code == 403
        started = client.post("/runs", json=body, headers=headers)
        assert started.status_code == 202
        run = client.get("/runs/" + started.json()["id"]).json()
    assert run["state"] == "done"
    assert run["result"]["basket"]["paise"] == 12800
    assert run["result"]["inventory_verified"]
    assert run["result"]["slip"] == [{"query": "notebooks", "requested": 4, "supplied": 4},
                                    {"query": "pens", "requested": 6, "supplied": 6}]
    assert set(agent["score"] for agent in kit.profiles()) == {55}
    repeat = kit.create("mock", "marketplace", "6 pens, 4 notebooks; budget 200")
    assert kit.execute(repeat)["state"] == "done"
    assert set(agent["score"] for agent in kit.profiles()) == {55}


@pytest.mark.parametrize("brief, reason", [
    ("2 penc", "pencil or pencil case?"),
    ("2 vegetables", "No marketplace matches"),
    ("1 market", "No marketplace matches"),
    ("3 potatoes", "No marketplace matches"),
    ("2 peas", "No marketplace matches"),
    ("1 blue pen", "No marketplace matches"),
    ("2 nooootbookk limit 35", "Budget is 3500 paise"),
    ("2 quantum calculators", "No marketplace matches"),
    ("6 safety scissors", "Insufficient stock"),
    ("4 notebooks; budget 71.99", "Budget is 7199 paise"),
    ("2 notebooks, 3 noteboks", "overlapping items"),
])
def test_fails_without_rewards(tmp_path, market_url, brief, reason):
    kit = workflow(tmp_path, market_url)
    run_id = kit.create("mock", "marketplace", brief)
    assert kit.execute(run_id)["state"] == "failed"
    assert reason in kit.events(run_id)[-1]["reason"]
    assert kit.events(run_id)[-1]["actor"] == "bo"
    assert set(agent["score"] for agent in kit.profiles()) == {50}


def test_model_cannot_change_requested_product(tmp_path, market_url, monkeypatch):
    monkeypatch.setattr(model, "run_llama", lambda *args:
                        ('{"items":[[4,"pencils","pens"]],"budget":""}', {"mode": "local"}))
    kit = workflow(tmp_path, market_url)
    run_id = kit.create("local", "marketplace", "4 pencils")
    assert kit.execute(run_id)["state"] == "failed"
    assert "does not match the requested item" in kit.events(run_id)[-1]["reason"]


def test_unmatched_query_can_use_grounded_http_result(tmp_path, market_url, monkeypatch):
    monkeypatch.setattr(model, "run_llama", lambda *args:
                        ('{"items":[[3,"pens","please"]],"budget":""}', {"mode": "local"}))
    kit = workflow(tmp_path, market_url)
    run = kit.execute(kit.create("local", "marketplace", "3 pens, please"))
    assert run["state"] == "done" and run["result"]["basket"]["paise"] == 3300
    assert run["result"]["marketplace"]["items"][0]["query"] == "pens"


@pytest.mark.parametrize("brief, output, cap, total", [
    ("2 x notebooks & 3 pens, budget is ₹1,000.50",
     '{"items":[[2,"notebooks","notebooks"],[3,"pens","pens"]],"budget":""}', 100050, 6900),
    ("2 notbook : limit 100", '{"items":[[2,"notbook","notebooks"]],"budget":"100"}', 10000, 3600),
    ("Could you get me two pencils and 3 pens please?",
     '{"items":[[2,"pencils","pencils"],[3,"pens","pens"]],"budget":""}', None, 4900),
])
def test_natural_language_reaches_local_model(tmp_path, market_url, monkeypatch, brief, output, cap, total):
    def respond(prompt, *_):
        assert "List: " in prompt
        return output, {"mode": "local"}

    monkeypatch.setattr(model, "run_llama", respond)
    kit = workflow(tmp_path, market_url)
    run = kit.execute(kit.create("local", "marketplace", brief))
    assert run["state"] == "done" and run["result"]["basket"]["paise"] == total
    assert run["result"]["marketplace"]["cap"] == cap


def test_explicit_budget_cannot_be_dropped(tmp_path, market_url, monkeypatch):
    monkeypatch.setattr(model, "run_llama", lambda *args:
                        ('{"items":[[100,"notbook","notebooks"],[2,"notbook","notebooks"]],"budget":""}',
                         {"mode": "local"}))
    kit = workflow(tmp_path, market_url)
    run = kit.execute(kit.create("local", "marketplace", "2 notbook : limit 100"))
    assert run["state"] == "done"
    assert run["result"]["marketplace"]["cap"] == 10000
    assert run["result"]["slip"][0]["requested"] == 2


def test_plural_grounding_and_single_corrective_retry(tmp_path, market_url, monkeypatch):
    replies = iter(["{unfinished", '{"items":[[1,"notebooks","notebooks"]],"budget":""}'])
    prompts = []

    def respond(prompt, *_):
        prompts.append(prompt)
        return next(replies), {"mode": "local", "seconds": 2}

    monkeypatch.setattr(model, "run_llama", respond)
    kit = workflow(tmp_path, market_url)
    run = kit.execute(kit.create("local", "marketplace", "2  NOTEBOOK : LIMIT 100"))
    assert run["state"] == "done" and run["result"]["basket"]["paise"] == 3600
    assert run["result"]["marketplace"]["cap"] == 10000
    assert '"2 notebook"' in prompts[0] and len(prompts) == 2
    assert "Correct your extraction" in prompts[1]
    evidence = next(event["evidence"] for event in kit.events(run["id"]) if event["action"] == "model")
    assert evidence["attempts"] == 2 and evidence["seconds"] == 4


def test_model_cannot_drop_explicit_items_or_modifiers(tmp_path, market_url, monkeypatch):
    monkeypatch.setattr(model, "run_llama", lambda *args:
                        ('{"items":[[2,"pens","pens"]],"budget":""}', {"mode": "local"}))
    kit = workflow(tmp_path, market_url)
    run = kit.execute(kit.create("local", "marketplace", "2 blue pens and 3 notebooks"))
    assert run["state"] == "failed" and not run["result"]
    assert "complete product name" in kit.events(run["id"])[-1]["reason"]


def test_marketplace_unavailable(tmp_path):
    # Keep a port bound without a listening socket so no other service can use it.
    with closing(socket.socket()) as listener:
        listener.bind(("127.0.0.1", 0))
        kit = workflow(tmp_path, f"http://127.0.0.1:{listener.getsockname()[1]}")
        run_id = kit.create("mock", "marketplace", "1 notebook")
        assert kit.execute(run_id)["state"] == "failed"
        assert "Marketplace unavailable" in kit.events(run_id)[-1]["reason"]


def test_final_lookup_detects_inventory_change(tmp_path, market_url, monkeypatch):
    kit = workflow(tmp_path, market_url)
    run_id = kit.create("mock", "marketplace", "1 notebook")

    def empty_stock(phase):
        if phase == "basket":
            monkeypatch.setitem(PRODUCTS["SCH-01A"], "stock", 0)

    assert kit.execute(run_id, before_send=empty_stock)["state"] == "failed"
    assert "final lookup" in kit.events(run_id)[-1]["reason"]
    assert set(agent["score"] for agent in kit.profiles()) == {50}


def test_signed_basket_cannot_invent_a_price(tmp_path, market_url):
    kit = workflow(tmp_path, market_url)
    run_id = kit.create("mock", "marketplace", "1 notebook")
    forged = {"lines": [{"id": "SCH-01A", "name": PRODUCTS["SCH-01A"]["name"],
                         "packs": 1, "units": 1, "paise": 1}], "paise": 1}
    run = kit.execute(run_id, overrides={"basket": forged})
    assert run["state"] == "failed" and "basket" not in run["result"]
    assert kit.events(run_id)[-1]["decision"] == "rejected"
    assert {agent["id"]: agent["score"] for agent in kit.profiles()} == {"bo": 35, "cy": 50, "mira": 50}


def test_stop_during_marketplace_search(tmp_path, market_url, monkeypatch):
    kit = workflow(tmp_path, market_url)
    run_id = kit.create("mock", "marketplace", "2 notebooks")
    waiting, release = Event(), Event()
    search = Marketplace.search

    def pause(provider, query):
        waiting.set()
        assert release.wait(5)
        return search(provider, query)

    monkeypatch.setattr(Marketplace, "search", pause)
    worker = Thread(target=kit.execute, args=(run_id,), daemon=True)
    worker.start()
    try:
        assert waiting.wait(5)
        kit.stop(run_id)
        events = kit.events(run_id)
    finally:
        release.set()
        worker.join(timeout=5)
    assert not worker.is_alive()
    assert kit.run(run_id)["state"] == "stopped" and kit.run(run_id)["result"] == {}
    assert kit.events(run_id) == events
