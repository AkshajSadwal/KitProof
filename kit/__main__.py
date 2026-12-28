import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from . import scenarios
from .api import DATA, operator_token
from .runner import Workflow


def main():
    parser = argparse.ArgumentParser(description="Run a local KitProof demo or judge command.")
    commands = parser.add_subparsers(dest="command", required=True)
    demo = commands.add_parser("demo")
    demo.add_argument("--mode", choices=["local", "mock"])
    attack = commands.add_parser("attack")
    attacks = {"impersonation": scenarios.impersonation,
               "reviews": scenarios.reviews, "bad-work": scenarios.bad_work}
    attack.add_argument("name", choices=attacks)
    commands.add_parser("operator-token", help="Print the generated local dashboard token privately.")
    args = parser.parse_args()
    if args.command == "operator-token":
        print(operator_token(DATA))
        return 0
    with TemporaryDirectory(prefix="kitproof-") as temporary:
        folder = Path(temporary)
        if args.command == "attack":
            try:
                attacks[args.name](folder)
            except RuntimeError as exc:
                print(f"FAIL: {exc}")
                return 1
            print("PASS")
            return 0
        kit = Workflow(folder)
        run_id = kit.create(args.mode or kit.config["model"]["mode"])
        run = kit.execute(run_id)
        for event in kit.events(run_id):
            print(f'{event["actor"]} / {event["action"]} / {event["decision"]}: {event["reason"]}')
            if event["evidence"]:
                print(json.dumps(event["evidence"], ensure_ascii=True))
        if run["state"] != "done":
            return 1
        basket = run["result"]["basket"]
        print(f'Verified basket {" + ".join(basket["ids"])} at INR {basket["paise"] / 100:.2f}')
        for row in run["result"]["slip"]:
            print(f'Pupil {row["pupil"]}: notebook from {row["books"][0]}, pen from {row["pens"][0]}')
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
