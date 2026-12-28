"""Run from the repo root to refresh the dashboard's isolated CLI evidence."""

from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys

root = Path(__file__).resolve().parents[2]
checks = {}
for name in ("impersonation", "reviews", "bad-work"):
    command = ["-m", "kit", "attack", name]
    result = subprocess.run([sys.executable, *command], cwd=root, capture_output=True,
                            text=True, check=True)
    lines = result.stdout.strip().splitlines()
    if lines[-1] != "PASS":
        raise RuntimeError(f"Missing pass result for {name}")
    checks[name] = {"command": "python " + " ".join(command), "output": lines}

report = {"captured": datetime.now(timezone.utc).isoformat(), "checks": checks}
(root / "web/app/checks.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
