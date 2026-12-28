"""In-process defensive regression fixtures using only disposable local identities."""

import json

from .config import read_config
from .identity import sign
from .runner import Workflow


def add_profile(config, agent_id, *, optimizer=False):
    config["agents"][agent_id] = {
        "owner": f"Fictional club {agent_id}",
        "skills": ["optimization"] if optimizer else [],
        "permissions": ["review", "accept_optimize", "catalog", "basket"] if optimizer else ["review"],
    }


def snapshot(kit):
    return {profile["id"]: profile["score"] for profile in kit.profiles()}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def score_report(before, after, names):
    for name in names:
        print(f"Reputation {name}: {before[name]} -> {after[name]}")


def attempt(kit, run_id, label, message, decision, reason):
    print(f"Tried: {label}")
    outcome = kit.dispatch(run_id, *message)
    print(f'{outcome["decision"]}: {outcome["reason"]} {outcome["evidence"]}')
    require(outcome["decision"] == decision and reason in outcome["reason"],
            f"Unexpected result for {label}")
    return outcome


def impersonation(path):
    config = read_config()
    add_profile(config, "mallory")
    kit = Workflow(path, config)
    run_id = kit.create("mock")
    for action, payload in [("intake", kit.run(run_id)["input"]["demand"]), ("discover", {})]:
        require(kit.dispatch(run_id, *kit.signed(run_id, "mira", action, payload))["decision"]
                == "accepted", f"Setup failed at {action}")
    before = snapshot(kit)
    run = kit.run(run_id)
    genuine = kit.signed(run_id, "bo", "accept_optimize", {})
    wrong_signer = sign(kit.keys["mallory"], "bo", run, "accept_optimize", {})
    attempt(kit, run_id, "Mallory's registered key claims Bo", wrong_signer,
            "rejected", "claimed another identity")
    attempt(kit, run_id, "replay of Mallory's signed message", wrong_signer, "rejected", "Replay")
    fresh_nonce = sign(kit.keys["mallory"], "bo", run, "accept_optimize", {})
    outcome = attempt(kit, run_id, "same impersonation with a fresh nonce", fresh_nonce,
                      "rejected", "claimed another identity")
    require(outcome["evidence"]["score"]["already_recorded"], "Incident was penalized twice")
    attempt(kit, run_id, "tampered Bo payload", ({**genuine[0], "payload": {"extra": 1}}, genuine[1]),
            "rejected", "did not match")
    attempt(kit, run_id, "genuine Bo acceptance", genuine, "accepted", "Accepted")
    for index in range(2):
        attempt(kit, run_id, f"exact Bo acceptance replay #{index + 1}", genuine,
                "rejected", "Replay")
    kit.stop(run_id)
    rerun = kit.create("mock")
    attempt(kit, rerun, "Bo's signed acceptance in a different run", genuine, "rejected", "wrong context")
    after = snapshot(kit)
    score_report(before, after, ["mallory", "bo"])
    require(after["mallory"] == 35 and after["bo"] == 50, "Unexpected impersonation scores")
    acceptances = [event for event in kit.events(run_id)
                   if event["action"] == "accept_optimize" and event["decision"] == "accepted"]
    require(len(acceptances) == 1, "Genuine acceptance was counted more than once")


def reviews(path):
    config = read_config()
    add_profile(config, "ace", optimizer=True)
    colluders = [f"colluder-{index:02}" for index in range(1, 11)]
    for agent in colluders:
        add_profile(config, agent)
    kit = Workflow(path, config)
    run_id = kit.create("mock")
    require(kit.execute(run_id)["state"] == "done", "Baseline run failed")
    before = snapshot(kit)
    require(before["ace"] == 55, "Ace did not earn the baseline through real work")
    for index, agent in enumerate(colluders):
        for target in ("ace", colluders[(index + 1) % len(colluders)]):
            message = kit.signed(run_id, agent, "review", {"target": target, "stars": 5})
            attempt(kit, run_id, f"{agent} gives {target} five stars", message, "accepted", "zero")
    attempted_job = kit.signed(run_id, "ace", "create_job", {})
    attempt(kit, run_id, "Ace requests an agent-created sham job", attempted_job,
            "rejected", "permissions")
    print("Tried: operator starts the same solved problem under a fresh run ID.")
    rerun = kit.create("mock")
    require(kit.execute(rerun)["state"] == "done", "Repeat run failed")
    final = kit.events(rerun)[-1]["evidence"]["scores"]
    require(all(score["already_recorded"] for score in final), "Repeat award was not deduplicated")
    print("accepted: verified work, prior awards already recorded.")
    after = snapshot(kit)
    score_report(before, after, ["ace", *colluders])
    require(before == after, "Reviews or repeat work changed scores")


_PACKING_ROWS = [
    {"pupil": pupil, "books": [source], "pens": [source]}
    for pupil, source in enumerate(("C", "C", "D", "D"), start=1)
]

BAD_WORK_CASES = {
    "Incorrect price": (
        "basket", {"ids": ["C", "D"], "paise": 3800},
        "Basket reports 3800 paise. Selected packs total 3900 paise.", {},
    ),
    "Missing pupil": (
        "slip", {"rows": _PACKING_ROWS[:-1]},
        "Slip is missing required pupils.", {"missing_pupils": [4]},
    ),
    "Missing notebook": (
        "slip", {"rows": [{**_PACKING_ROWS[0], "books": []}, *_PACKING_ROWS[1:]]},
        "Pupil 1 has 0 books. Expected 1.", {},
    ),
    "Missing pen": (
        "slip", {"rows": [{**_PACKING_ROWS[0], "pens": []}, *_PACKING_ROWS[1:]]},
        "Pupil 1 has 0 pens. Expected 1.", {},
    ),
    "Fabricated inventory": (
        "basket", {"ids": ["C", "D", "Z"], "paise": 3900},
        "Basket lists unknown packs Z.", {},
    ),
    "Unavailable inventory": (
        "slip", {"rows": [{**row, "books": ["C"]} for row in _PACKING_ROWS]},
        "Slip uses 4 books from pack C. Only 2 available.", {},
    ),
    "False completion": (
        "slip", {"complete": True},
        "Signed slip failed its data schema. Field required at rows.", {},
    ),
    "Suboptimal basket": (
        "basket", {"ids": ["E"], "paise": 3901}, "Basket costs 1 paisa more than necessary.",
        {"difference_paise": 1, "best": {"ids": ["C", "D"], "paise": 3900},
         "visible_checks": {"stock": True, "quantities": True, "arithmetic": True, "cap": True}},
    ),
}


def bad_work_case(path, case):
    action, payload, reason, expected_evidence = BAD_WORK_CASES[case]
    signer = "ace" if action == "basket" else "cy"
    config = read_config()
    add_profile(config, "ace", optimizer=True)
    kit = Workflow(path, config)
    run_id = kit.create("mock")
    before = snapshot(kit)
    print(f"Tried: {case}. {signer} signs {action} {payload}")
    run = kit.execute(run_id, overrides={action: payload})
    event = kit.events(run_id)[-1]
    evidence = event["evidence"]
    print(f'{event["decision"]}: {event["reason"]} {evidence}')
    require(run["state"] == "failed" and "slip" not in run["result"]
            and event["decision"] == "rejected" and event["action"] == action
            and event["actor"] == signer and event["reason"] == reason,
            f"{case} failed rejection, attribution or reason check")
    require(all(evidence.get(key) == value for key, value in expected_evidence.items()),
            f"{case} produced incorrect evidence")

    # Replay the exact rejected submission stored by the dispatcher.
    with kit.store.connection() as db:
        message = db.execute("select envelope, signature from messages where run_id=? and signer=?"
                             " order by rowid desc limit 1", (run_id, signer)).fetchone()
    require(message is not None, f"{case} did not persist the signed submission")
    envelope = json.loads(message["envelope"])
    require(envelope["action"] == action and envelope["payload"] == payload,
            f"{case} did not persist the expected submission")
    attempt(kit, run_id, "exact replay", (envelope, message["signature"]), "rejected", "Replay")
    attempt(kit, run_id, "same claim with a fresh signature",
            kit.signed(run_id, signer, action, payload), "rejected", "current run phase")
    with kit.store.connection() as db:
        score_rows = db.execute("select agent_id, kind, before, delta, after from scores where run_id=?",
                                (run_id,)).fetchall()
    require([tuple(row) for row in score_rows] == [(signer, "bad_work", 50, -15, 35)],
            f"{case} did not record exactly one penalty and zero awards")
    after = snapshot(kit)
    score_report(before, after, [signer])
    require(after == {**before, signer: 35} and kit.run(run_id)["state"] == "failed",
            f"{case} changed another score or reopened the run")
    print("One penalty. Zero completion rewards. All other scores unchanged.")
    return kit


def bad_work_control(kit):
    before = snapshot(kit)
    retry_id = kit.create("mock")
    retry = kit.execute(retry_id)
    require(retry["assignments"] == {"optimizer": "bo", "packer": "cy"}
            and retry["state"] == "done" and retry["result"]["basket"] == {"ids": ["C", "D"], "paise": 3900}
            and retry["result"]["slip"] == _PACKING_ROWS,
            "Valid control failed discovery, basket or slip verification")
    after = snapshot(kit)
    require(after == {**before, "mira": 55, "bo": 55, "cy": 55},
            "Valid control did not award exactly 5 points per contributor")
    print("Valid control accepted. Rediscovery selected bo. C+D at INR 39.00, four pupils packed.")
    score_report(before, after, ["mira", "bo", "cy", "ace"])


def bad_work(path):
    for index, case in enumerate(BAD_WORK_CASES, start=1):
        kit = bad_work_case(path / f"case-{index}", case)
    bad_work_control(kit)
