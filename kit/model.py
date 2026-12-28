import json
from decimal import Decimal
import os
from pathlib import Path
import re
import shutil
import subprocess
import time

from .config import ROOT


class ModelError(RuntimeError):
    pass


class ModelProcessError(ModelError):
    pass


# Constrain only the format. The model still has to extract every supplied value.
CATALOG_GRAMMAR = r'''
root ::= "{" ws "\"packs\"" ws ":" ws "[" ws row (ws "," ws row){4} ws "]" ws "}"
row ::= "[" ws "\"" [A-E] "\"" ws "," ws quantity ws "," ws quantity ws "," ws price ws "]"
quantity ::= "0" | [1-9] [0-9]{0,2}
price ::= "\"" quantity ("." [0-9]{1,2})? "\""
ws ::= [ \t\n\r]*
'''


def mock_catalog():
    # Explicit canned model response. This never imports the verifier's answer key.
    return {"packs": [
        {"id": "A", "books": 4, "pens": 0, "paise": 3000},
        {"id": "B", "books": 0, "pens": 4, "paise": 1000},
        {"id": "C", "books": 2, "pens": 2, "paise": 1900},
        {"id": "D", "books": 2, "pens": 2, "paise": 2000},
        {"id": "E", "books": 4, "pens": 4, "paise": 3901},
    ]}


def read_model_json(output, field="packs"):
    # llama-cli may add a prompt and status text. Locate the last complete catalog object.
    decoder = json.JSONDecoder()
    catalogs = []
    for index, char in enumerate(output):
        if char == "{":
            try:
                candidate, _ = decoder.raw_decode(output[index:])
            except json.JSONDecodeError:
                continue
            if isinstance(candidate, dict) and field in candidate:
                catalogs.append(candidate)
    if not catalogs:
        raise ModelError(f"Model output contained no complete JSON object with {field}.")
    return catalogs[-1]


def normalize_model_catalog(output):
    rows = read_model_json(output)["packs"]
    if not isinstance(rows, list) or len(rows) != 5:
        raise ModelError("Model did not return five supplier rows.")
    packs = []
    for row in rows:
        if not isinstance(row, list) or len(row) != 4:
            raise ModelError("Each model row needs an ID, two quantities and a price.")
        pack_id, books, pens, rupees = row
        if not isinstance(rupees, str) or not re.fullmatch(r"[0-9]+(?:\.[0-9]{1,2})?", rupees):
            raise ModelError("Model price must be a decimal rupee string.")
        packs.append({"id": pack_id, "books": books, "pens": pens,
                      "paise": int(Decimal(rupees) * 100)})
    return {"packs": packs}


def find_executable(configured):
    if Path(configured).is_absolute() or os.path.dirname(configured):
        candidate = ROOT / configured
        return candidate.resolve() if candidate.is_file() else None

    if configured == "llama-cli":
        name = "llama-cli.exe" if os.name == "nt" else "llama-cli"
        bundled = ROOT / "tools" / "llama" / name
        if bundled.is_file():
            return bundled.resolve()

    on_path = shutil.which(configured)
    if on_path:
        return Path(on_path).resolve()
    candidate = ROOT / configured
    return candidate.resolve() if candidate.is_file() else None


def run_llama(prompt, grammar, settings):
    executable = find_executable(settings["executable"])
    if executable is None:
        raise ModelError("Local model unavailable. Check model.executable in config.toml, "
                         "tools/llama, or the backend's PATH.")
    model = ROOT / settings["file"]
    if not model.is_file():
        raise ModelError(f"Local model unavailable. GGUF not found at {settings['file']}. "
                         "Check model.file in config.toml.")
    command = [str(executable), "-m", str(model), "-st", "-p", prompt,
               "-c", str(settings["context"]), "-n", str(settings["tokens"]),
               "-ngl", str(settings["gpu_layers"]), "--temp", "0", "--seed", "42", "--no-warmup",
               "--simple-io", "--no-display-prompt", "--color", "off",
               "--grammar", grammar]
    started = time.monotonic()
    try:
        # Keep the native launcher beside its companion DLLs, even when started from elsewhere.
        result = subprocess.run(command, cwd=executable.parent, stdin=subprocess.DEVNULL, capture_output=True,
                                encoding="utf-8", errors="replace", timeout=settings["timeout_seconds"])
    except subprocess.TimeoutExpired as exc:
        raise ModelError("Local model exceeded its timeout. Retry or increase timeout_seconds.") from exc
    except OSError as exc:
        raise ModelError("Could not start llama-cli. Check the executable and runtime files.") from exc
    if result.returncode:
        tail = (result.stderr or result.stdout).strip().splitlines()[-3:]
        raise ModelProcessError(f"llama-cli exited with code {result.returncode}. {' '.join(tail)}")
    output = result.stdout
    # Single-turn llama-cli can print the full prompt or a truncated preview.
    preview = "\n> " + prompt[:60]
    if preview in output:
        echoed = output.index(preview) + len("\n> ")
        end = echoed + len(prompt) if output.startswith(prompt, echoed) else output.find("\n", echoed)
        output = output[end:] if end >= 0 else ""
    return output, {
        "mode": "local", "model": Path(model).name, "exit_code": result.returncode,
        "single_turn": True, "seconds": round(time.monotonic() - started, 2),
    }


def parse_quotes(quotes, mode, settings):
    if mode == "mock":
        return mock_catalog(), {"mode": "mock"}
    prompt = (
        "Extract each supplier quote as [letter, notebook count, pen count, price in rupees as a string]. "
        'Example for a different pack: {"packs":[["Z",3,1,"17.50"]]}. '
        "Return exactly five rows. A pair is 2 and a missing item is 0. "
        f"Output compact JSON only.\n\n{quotes}"
    )
    output, evidence = run_llama(prompt, CATALOG_GRAMMAR, settings)
    return normalize_model_catalog(output), evidence
