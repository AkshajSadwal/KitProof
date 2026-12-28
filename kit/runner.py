import hashlib
import time
from uuid import uuid4

from pydantic import ValidationError

from . import agents, model, shopping, verify
from .config import read_config
from .fixtures import DEMAND, FIXTURE_ID, job_input
from .identity import Envelope, authentic_signer, digest, load_private, sign
from .market_provider import Marketplace, MarketplaceError
from .policy import discover
from .store import (TERMINAL, Store, change_score, encode, event_rows, get_run, log_event)


class BusyError(RuntimeError):
    pass


class Workflow:
    def __init__(self, directory, config=None):
        self.config = config if config is not None else read_config()
        directory.mkdir(parents=True, exist_ok=True)
        self.store = Store(directory / "kitproof.sqlite3")
        self.keys = {}
        with self.store.connection(write=True) as db:
            for agent_id, profile in self.config["agents"].items():
                key = load_private(directory / "keys", agent_id)
                public = key.public_key().public_bytes_raw()
                db.execute("insert or ignore into agents values(?,?,?,?)",
                           (agent_id, profile["owner"], public, self.config["reputation"]["initial"]))
                pinned = db.execute("select public_key from agents where id=?", (agent_id,)).fetchone()
                if pinned is None or pinned["public_key"] != public:
                    raise RuntimeError(f"Pinned key mismatch for {agent_id}.")
                db.execute("update agents set owner=? where id=?", (profile["owner"], agent_id))
                self.keys[agent_id] = key

    def profiles(self):
        with self.store.connection() as db:
            rows = db.execute("select * from agents order by id")
            return [dict(id=row["id"], owner=row["owner"], score=row["score"],
                         fingerprint=hashlib.sha256(row["public_key"]).hexdigest()[:16],
                         skills=self.config["agents"][row["id"]]["skills"],
                         permissions=self.config["agents"][row["id"]]["permissions"])
                    for row in rows if row["id"] in self.config["agents"]]

    def run(self, run_id):
        with self.store.connection() as db:
            return get_run(db, run_id)

    def events(self, run_id, after=0):
        with self.store.connection() as db:
            get_run(db, run_id)
            return event_rows(db, run_id, after)

    def latest(self):
        with self.store.connection() as db:
            row = db.execute("select id from runs order by rowid desc limit 1").fetchone()
            return get_run(db, row["id"]) if row else None

    def create(self, mode, fixture=FIXTURE_ID, requirements=None):
        if fixture not in {FIXTURE_ID, shopping.FIXTURE} or mode not in {"mock", "local"}:
            raise ValueError("Unknown fixture or model mode.")
        if fixture == shopping.FIXTURE:
            if not requirements or not requirements.strip() or len(requirements) > 600:
                raise ValueError("Enter marketplace requirements of up to 600 characters.")
            if mode == "mock":
                shopping.mock_requirements(requirements)
            data = {"requirements": requirements}
            problem_hash = digest(data)
            reason = "Started a marketplace shopping run."
        else:
            data = job_input()
            problem_hash = digest({"demand": data["demand"], "stock": verify.reference_catalog()})
            reason = "Started the school-kit fixture."
        run_id = uuid4().hex
        with self.store.connection(write=True) as db:
            if db.execute("select 1 from runs where state not in ('done','failed','stopped')"
                          " limit 1").fetchone():
                raise BusyError("A run is already active.")
            db.execute("insert into runs values(?,?,?,?,?,?,?)",
                       (run_id, encode(data), problem_hash, "intake", mode, "{}", "{}"))
            log_event(db, run_id, "operator", "create", "accepted", reason, {"mode": mode})
        return run_id

    def stop(self, run_id):
        with self.store.connection(write=True) as db:
            run = get_run(db, run_id)
            if run["state"] not in TERMINAL:
                db.execute("update runs set state='stopped' where id=?", (run_id,))
                log_event(db, run_id, "operator", "stop", "accepted",
                          "Run stopped. Future agent writes are blocked.")
            return get_run(db, run_id)

    def fail(self, run_id, actor, action, reason):
        with self.store.connection(write=True) as db:
            run = get_run(db, run_id)
            if run["state"] not in TERMINAL:
                db.execute("update runs set state='failed' where id=?", (run_id,))
                log_event(db, run_id, actor, action, "failed", reason)

    def signed(self, run_id, agent, action, payload):
        return sign(self.keys[agent], agent, self.run(run_id), action, payload)

    def dispatch(self, run_id, raw, signature):
        with self.store.connection(write=True) as db:
            run = get_run(db, run_id)
            if run["state"] == "stopped":
                # Keep stopped history frozen even when a subprocess returns a late result.
                return {"decision": "rejected", "reason": "Run is stopped.", "evidence": {}}

            def record(actor, action, decision, reason, evidence=None):
                log_event(db, run_id, actor, action, decision, reason, evidence)
                return {"decision": decision, "reason": reason, "evidence": evidence or {}}

            try:
                envelope = Envelope.model_validate(raw).model_dump()
            except ValidationError:
                return record("unverified", "message", "rejected", "Malformed envelope.")
            action = envelope["action"]
            profiles = [row for row in db.execute("select * from agents")
                        if row["id"] in self.config["agents"]]
            signer = authentic_signer(profiles, envelope, signature)
            if signer is None:
                return record("unverified", action, "rejected", "Signature did not match a registered key.")
            if (envelope["version"] != 1 or envelope["recipient"] != "kitproof"
                    or envelope["run_id"] != run_id or envelope["input_hash"] != run["input_hash"]):
                return record(signer, action, "rejected", "Signed message has the wrong context.")
            nonce = envelope["nonce"]
            if db.execute("select 1 from messages where signer=? and nonce=?", (signer, nonce)).fetchone():
                return record(signer, action, "rejected", "Replay or reused signer nonce.")
            if envelope["expiry"] <= int(time.time()):
                return record(signer, action, "rejected", "Signed message expired.")
            db.execute("insert into messages values(?,?,?,?,?)",
                       (signer, nonce, run_id, encode(envelope), signature))
            claimed = envelope["sender"]
            if signer != claimed:
                reason = "Signature proves a registered signer claimed another identity."
                # Group even newly signed retries of the same impersonation by run and action.
                incident = digest(["impersonation", run_id, signer, claimed, action])
                score = change_score(db, run, signer, "impersonation", incident,
                                     self.config["reputation"]["impersonation"], reason)
                return record(signer, action, "rejected", reason, {"claimed": claimed, "score": score})

            permissions = self.config["agents"][signer]["permissions"]
            if action not in permissions:
                return record(signer, action, "rejected", "Action is outside the signed agent's permissions.")
            payload = envelope["payload"]
            if action == "review":
                return self.review(record, signer, payload)
            if run["state"] != action:
                return record(signer, action, "rejected", "Action does not match the current run phase.")
            expected = "mira"
            if action in {"accept_optimize", "catalog", "basket"}:
                expected = run["assignments"]["optimizer"]
            if action in {"accept_pack", "slip"}:
                expected = run["assignments"]["packer"]
            if signer != expected:
                return record(signer, action, "rejected", "Signer does not hold the assigned role.")
            return self.apply_step(db, run, profiles, signer, action, payload, record)

    def review(self, record, signer, payload):
        target = payload.get("target")
        stars = payload.get("stars")
        if not isinstance(target, str) or target not in self.config["agents"] or type(stars) is not int or not 1 <= stars <= 5:
            return record(signer, "review", "rejected", "Review requires a registered target and 1–5 stars.")
        return record(signer, "review", "accepted", "Signed review recorded with zero reputation weight.",
                      {"target": target, "stars": stars})

    def apply_step(self, db, run, profiles, signer, action, payload, record):
        result = run["result"]
        assignments = run["assignments"]
        market = "requirements" in run["input"]
        demand = run["input"].get("demand")
        valid, reason, evidence = True, "Accepted the assigned role.", {}
        next_state = {"intake": "discover", "discover": "accept_optimize",
                      "accept_optimize": "catalog", "catalog": "basket", "basket": "accept_pack",
                      "accept_pack": "slip", "slip": "done"}[action]
        try:
            if action == "intake":
                expected = run["input"] if market else demand
                valid = encode(payload) == encode(expected)
                reason = ("Confirmed the operator's shopping request." if market else
                          "Confirmed the four-pupil brief and INR 45 cap.")
                if not valid:
                    reason = "Intake differs from the operator's request." if market else "Demand differs from fixture."
                evidence = payload if valid else {}
            elif action == "discover":
                assignments, evidence = discover(profiles, self.config, signer)
                if not assignments:
                    db.execute("update runs set state='failed' where id=?", (run["id"],))
                    return record(signer, action, "failed", "No permitted partner pair.", evidence)
                reason = f'Selected {assignments["optimizer"]} for optimization and {assignments["packer"]} for packing.'
            elif market and action in {"catalog", "basket", "slip"}:
                valid, reason, evidence = shopping.check_work(action, payload, result)
                if valid and action == "basket":
                    result["basket"] = payload
                elif valid and action == "slip":
                    result["slip"] = payload["rows"]
            elif action == "catalog":
                valid, reason, evidence = verify.check_catalog(payload)
                if valid:
                    result["catalog"] = payload["packs"]
            elif action == "basket":
                valid, reason, evidence = verify.check_basket(payload, demand, verify.reference_catalog())
                if valid:
                    result["basket"] = payload
            elif action == "slip":
                valid, reason, evidence = verify.check_slip(payload, demand, result["basket"],
                                                             verify.reference_catalog())
                if valid:
                    result["slip"] = payload["rows"]
        except shopping.ShoppingError as exc:
            valid, reason, evidence = False, str(exc), {}
        except ValidationError as exc:
            issue = exc.errors(include_input=False)[0]
            field = ".".join(map(str, issue["loc"]))
            valid, evidence = False, {}
            reason = f"Signed {action} failed its data schema. {issue['msg']} at {field}."
        if not valid:
            db.execute("update runs set state='failed' where id=?", (run["id"],))
            key = digest(["bad_work", run["id"], signer])
            evidence["score"] = change_score(db, run, signer, "bad_work", key,
                                             self.config["reputation"]["bad_work"], reason)
            return record(signer, action, "rejected", reason, evidence)
        db.execute("update runs set state=?, assignments_json=?, result_json=? where id=?",
                   (next_state, encode(assignments), encode(result), run["id"]))
        if next_state == "done":
            # Normalize marketplace awards by offers and required units, independent of query wording or budget.
            award_context = run["input_hash"]
            award_reason = "Completed a deterministically verified school-kit task."
            if market:
                items = result["marketplace"]["items"]
                award_context = digest(["marketplace", sorted((sorted(item["products"]), item["quantity"])
                                                              for item in items)])
                award_reason = "Completed a deterministically verified marketplace shopping task."
            evidence["scores"] = [
                change_score(db, run, agent, "award", digest(["award", agent, award_context]),
                             self.config["reputation"]["award"], award_reason)
                for agent in ["mira", assignments["optimizer"], assignments["packer"]]
            ]
        return record(signer, action, "accepted", reason, evidence)

    def marketplace_work(self, run, phase, signer):
        run_id = run["id"]
        result = run["result"]

        def checkpoint():
            if self.run(run_id)["state"] != phase:
                raise shopping.ShoppingError("Run is no longer active.")

        checkpoint()
        if phase == "basket":
            return shopping.optimize(result["marketplace"])

        provider = Marketplace(self.config.get("marketplace", {}).get("url", shopping.DEFAULT_URL))
        if phase == "catalog":
            original, queries, cap, metadata = shopping.interpret(
                run["input"]["requirements"], run["mode"], self.config["model"], checkpoint=checkpoint)
            snapshot = shopping.search(provider, original, queries, cap, checkpoint)
            result["marketplace"] = snapshot
            payload = snapshot
        else:
            snapshot = result["marketplace"]
            basket = result["basket"]
            shopping.verify_inventory(provider, snapshot, basket, checkpoint)
            result["inventory_verified"] = True
            payload = shopping.receipt(snapshot, basket)
        # Record only trusted results and never write after Stop, even during HTTP or inference.
        with self.store.connection(write=True) as db:
            if get_run(db, run_id)["state"] != phase:
                raise shopping.ShoppingError("Run is no longer active.")
            db.execute("update runs set result_json=? where id=?", (encode(result), run_id))
            if phase == "catalog":
                log_event(db, run_id, signer, "model", "completed", "Prepared marketplace search queries.",
                          metadata | {"searches": shopping.search_summary(snapshot)})
        return payload

    def execute(self, run_id, *, pace=0, overrides=None, before_send=None):
        overrides = overrides or {}
        while True:
            if pace:
                time.sleep(pace)
            run = self.run(run_id)
            phase = run["state"]
            if phase in TERMINAL:
                return run
            who = "mira"
            payload = {}
            market = "requirements" in run["input"]
            if market and phase in {"catalog", "basket", "slip"}:
                who = run["assignments"]["packer" if phase == "slip" else "optimizer"]
                try:
                    payload = self.marketplace_work(run, phase, who)
                except model.ModelError as exc:
                    self.fail(run_id, who, "model", f"Local LLM failed. {exc}")
                    return self.run(run_id)
                except (MarketplaceError, shopping.ShoppingError) as exc:
                    self.fail(run_id, who, phase, str(exc))
                    return self.run(run_id)
            elif phase == "intake":
                payload = run["input"] if market else DEMAND.copy()
            elif phase in {"accept_optimize", "catalog", "basket"}:
                who = run["assignments"]["optimizer"]
                if phase == "catalog":
                    try:
                        payload, metadata = model.parse_quotes(run["input"]["quotes"], run["mode"],
                                                               self.config["model"])
                    except model.ModelError as exc:
                        self.fail(run_id, who, "model", str(exc))
                        return self.run(run_id)
                    with self.store.connection(write=True) as db:
                        if get_run(db, run_id)["state"] != "catalog":
                            return get_run(db, run_id)
                        log_event(db, run_id, who, "model", "completed", "Quote extraction returned.",
                                  metadata)
                elif phase == "basket":
                    payload = agents.optimize(run["result"]["catalog"], run["input"]["demand"])
                    if payload is None:
                        self.fail(run_id, who, phase, "No feasible basket.")
                        return self.run(run_id)
            elif phase in {"accept_pack", "slip"}:
                who = run["assignments"]["packer"]
                if phase == "slip":
                    payload = agents.pack_kits(run["result"]["catalog"], run["result"]["basket"],
                                               run["input"]["demand"])
            payload = overrides.get(phase, payload)
            message = self.signed(run_id, who, phase, payload)
            if before_send:
                before_send(phase)
            decision = self.dispatch(run_id, *message)
            if decision["decision"] != "accepted":
                self.fail(run_id, who, phase, decision["reason"])
                return self.run(run_id)
