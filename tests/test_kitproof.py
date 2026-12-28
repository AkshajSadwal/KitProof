from concurrent.futures import ThreadPoolExecutor
import os
from threading import Event
import subprocess

from fastapi.testclient import TestClient
import pytest

from kit import agents, model, scenarios, verify
from kit.api import make_app, operator_token
from kit.config import read_config
from kit.fixtures import DEMAND
from kit.identity import sign
from kit.runner import Workflow


def test_generated_secrets_keep_owner_only_mode_on_posix(tmp_path):
    kit = Workflow(tmp_path)
    assert len(kit.profiles()) == 3
    assert operator_token(tmp_path) == operator_token(tmp_path)
    if os.name == "posix":
        secrets = [tmp_path / "operator.token", *(tmp_path / "keys").glob("*.key")]
        assert len(secrets) == 4
        assert all(secret.stat().st_mode & 0o077 == 0 for secret in secrets)


@pytest.mark.parametrize("scenario", [scenarios.impersonation, scenarios.reviews])
def test_judge_scenarios(tmp_path, scenario):
    scenario(tmp_path)


@pytest.mark.parametrize("case", scenarios.BAD_WORK_CASES)
def test_bad_work_variant(tmp_path, case):
    scenarios.bad_work_case(tmp_path, case)


def test_bad_work_valid_control(tmp_path):
    kit = scenarios.bad_work_case(tmp_path, "Suboptimal basket")
    scenarios.bad_work_control(kit)


def test_success_and_repeat_awards(tmp_path):
    kit = Workflow(tmp_path)
    run = kit.execute(kit.create("mock"))
    assert run["result"]["basket"] == {"ids": ["C", "D"], "paise": 3900}
    assert len(run["result"]["slip"]) == 4
    assert set(scenarios.snapshot(kit).values()) == {55}
    assert kit.execute(kit.create("mock"))["state"] == "done"
    assert set(scenarios.snapshot(kit).values()) == {55}


def test_discovery_permissions_and_rank(tmp_path):
    config = read_config()
    scenarios.add_profile(config, "ace", optimizer=True)
    kit = Workflow(tmp_path, config)
    with kit.store.connection(write=True) as db:
        db.execute("update agents set score=60 where id='bo'")
    first = kit.execute(kit.create("mock"))
    assert first["assignments"] == {"optimizer": "bo", "packer": "cy"}
    config["agents"]["bo"]["permissions"].remove("basket")
    second = kit.execute(kit.create("mock"))
    assert second["assignments"] == {"optimizer": "ace", "packer": "cy"}
    event = next(event for event in kit.events(second["id"]) if event["action"] == "discover")
    assert any(row["agent"] == "bo" and "permissions" in row["reason"]
               for row in event["evidence"]["candidates"])


def test_signed_replay_survives_restart(tmp_path):
    kit = Workflow(tmp_path)
    run_id = kit.create("mock")
    message = kit.signed(run_id, "mira", "intake", DEMAND)
    assert kit.dispatch(run_id, *message)["decision"] == "accepted"
    restarted = Workflow(tmp_path)
    assert "Replay" in restarted.dispatch(run_id, *message)["reason"]
    assert scenarios.snapshot(restarted)["mira"] == 50


def test_two_simultaneous_impersonation_messages_are_penalized_once(tmp_path):
    config = read_config()
    scenarios.add_profile(config, "mallory")
    kit = Workflow(tmp_path, config)
    run = kit.run(kit.create("mock"))
    messages = [sign(kit.keys["mallory"], "bo", run, "accept_optimize", {}) for _ in range(2)]
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda msg: kit.dispatch(run["id"], *msg), messages))
    assert all(result["decision"] == "rejected" for result in results)
    assert sorted(result["evidence"]["score"]["delta"] for result in results) == [-15, 0]
    assert scenarios.snapshot(kit)["bo"] == 50


def test_expired_and_wrong_role(tmp_path):
    kit = Workflow(tmp_path)
    run_id = kit.create("mock")
    expired = sign(kit.keys["mira"], "mira", kit.run(run_id), "intake", DEMAND, expiry=1)
    assert "expired" in kit.dispatch(run_id, *expired)["reason"]
    for action, payload in [("intake", DEMAND), ("discover", {})]:
        assert kit.dispatch(run_id, *kit.signed(run_id, "mira", action, payload))["decision"] == "accepted"
    wrong = kit.signed(run_id, "cy", "accept_optimize", {})
    assert "permissions" in kit.dispatch(run_id, *wrong)["reason"]


def test_basket_changes_ties_and_impossible_demand():
    catalog = verify.reference_catalog()
    catalog[-1]["paise"] = 3900
    assert agents.optimize(catalog, DEMAND) == verify.best_basket(DEMAND, catalog)
    assert verify.best_basket(DEMAND, catalog)["ids"] == ["C", "D"]
    catalog[-1]["paise"] -= 1
    assert verify.best_basket(DEMAND, catalog)["ids"] == ["E"]
    assert verify.best_basket({**DEMAND, "pupils": 100}, catalog) is None


def test_bad_catalog_and_slip_are_charged_to_their_signers(tmp_path):
    kit = Workflow(tmp_path)
    wrong = model.mock_catalog()
    wrong["packs"][2]["paise"] += 1
    run = kit.execute(kit.create("mock"), overrides={"catalog": wrong})
    assert run["state"] == "failed"
    assert scenarios.snapshot(kit)["bo"] == 35
    run = kit.execute(kit.create("mock"), overrides={"slip": {"rows": [
        {"pupil": index, "books": ["A"], "pens": ["D"]} for index in range(1, 5)]}})
    assert run["state"] == "failed"
    assert scenarios.snapshot(kit) == {"bo": 35, "cy": 35, "mira": 50}


def test_stop_races_final_write_via_api(tmp_path):
    kit = Workflow(tmp_path)
    app = make_app(tmp_path, kit, pace=0)
    ready, release = Event(), Event()

    def pause(phase):
        if phase == "slip":
            ready.set()
            assert release.wait(5)

    with TestClient(app) as client, ThreadPoolExecutor(1) as pool:
        run_id = kit.create("mock")
        future = pool.submit(kit.execute, run_id, before_send=pause)
        try:
            assert ready.wait(5)
            assert client.post(f"/runs/{run_id}/stop").status_code == 403
            headers = {"X-Operator-Token": operator_token(tmp_path)}
            assert client.post(f"/runs/{run_id}/stop", headers=headers).json()["state"] == "stopped"
        finally:
            release.set()
        assert future.result(timeout=5)["state"] == "stopped"
        assert client.post(f"/runs/{run_id}/stop", headers=headers).status_code == 200
        assert client.post("/runs", json={"mode": "mock"}).status_code == 403
        assert client.get("/runs/latest").json()["id"] == run_id
    assert kit.events(run_id)[-1]["action"] == "stop"
    assert "slip" not in kit.run(run_id)["result"]
    assert set(scenarios.snapshot(kit).values()) == {50}


def test_model_timeout_and_malformed_json(monkeypatch, tmp_path):
    gguf = tmp_path / "test.gguf"
    gguf.touch()
    monkeypatch.setattr(model.shutil, "which", lambda executable: executable)

    def timeout(*args, **kwargs):
        assert "-st" in args[0]
        assert kwargs["stdin"] == subprocess.DEVNULL
        raise subprocess.TimeoutExpired(args[0], kwargs["timeout"])

    monkeypatch.setattr(model.subprocess, "run", timeout)
    settings = {**read_config()["model"], "file": str(gguf)}
    with pytest.raises(model.ModelError, match="timeout"):
        model.parse_quotes("example", "local", settings)
    with pytest.raises(model.ModelError, match="JSON"):
        model.read_model_json("no output")


def test_local_runtime_discovery_without_path(monkeypatch, tmp_path):
    bundled = tmp_path / "tools" / "llama" / ("llama-cli.exe" if os.name == "nt" else "llama-cli")
    bundled.parent.mkdir(parents=True)
    bundled.touch()
    gguf = tmp_path / "models" / "quotes.gguf"
    gguf.parent.mkdir()
    gguf.touch()
    monkeypatch.setattr(model, "ROOT", tmp_path)
    monkeypatch.setattr(model.shutil, "which", lambda _: None)
    monkeypatch.chdir(gguf.parent)

    def check_launch(command, **kwargs):
        assert command[:3] == [str(bundled), "-m", str(gguf)]
        assert kwargs["cwd"] == bundled.parent
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(model.subprocess, "run", check_launch)
    settings = {**read_config()["model"], "file": "models/quotes.gguf"}
    with pytest.raises(model.ModelError, match="timeout"):
        model.parse_quotes("example", "local", settings)


def test_model_price_normalization():
    parsed = model.normalize_model_catalog(
        'model text {"packs":[["A",4,0,"30"],["B",0,4,"10"],["C",2,2,"19"],'
        '["D",2,2,"20"],["E",4,4,"39.01"]]}'
    )
    assert parsed == model.mock_catalog()
    with pytest.raises(model.ModelError, match="decimal"):
        model.normalize_model_catalog(
            '{"packs":[["A",4,0,"30"],["B",0,4,"10"],["C",2,2,"19"],'
            '["D",2,2,"20"],["E",4,4,"39.011"]]}'
        )


def test_stockout_is_read_only(tmp_path):
    kit = Workflow(tmp_path)
    run = kit.execute(kit.create("mock"))
    before = kit.profiles(), kit.events(run["id"])
    with TestClient(make_app(tmp_path, kit)) as client:
        response = client.get("/stockout")
        assert response.status_code == 200
        assert response.json() == {"removed": "C", "basket": {"ids": ["E"], "paise": 3901}}
        assert client.get("/runs/latest").json() == run
    assert (kit.profiles(), kit.events(run["id"])) == before
