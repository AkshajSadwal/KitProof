# KitProof

KitProof turns a school-supply shopping list into a verified basket. Three agents divide the work: Mira assigns the task, Bo finds the cheapest available basket, and Cy rechecks stock and prices before signing the receipt. The marketplace is fictional and no purchases are made.

**Stack** · Next.js, React and Tailwind for the dashboard. FastAPI and SQLite for the agent workflow. A second FastAPI service serves the marketplace. Qwen2.5 runs locally through llama.cpp.

## Install

Use Python 3.11 or newer and Node.js 24. Run these commands from the repository root in PowerShell.

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm.cmd --prefix web ci
.\.venv\Scripts\python.exe web/scripts/capture_checks.py
```

The last command creates the dashboard's local attack report. It runs the three attack checks in disposable state and needs no running services or model. On macOS or Linux, use `python3 -m venv .venv`, `.venv/bin/python` and `npm` in place of their Windows equivalents.

## Set up the local model

1. Install a native [llama.cpp release](https://github.com/ggml-org/llama.cpp/releases) that includes `llama-cli`. Put the executable and its runtime files in `tools/llama/`, or put the executable on PATH.
2. Save the [Qwen2.5-1.5B-Instruct Q4_K_M GGUF](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/tree/main) as `models/qwen2.5-1.5b-instruct-q4_k_m.gguf`. If either file lives elsewhere, set `executable` and `file` under `[model]` in `config.toml`. Paths are relative to the repository root unless absolute.
3. For CPU inference, set `gpu_layers = 0` and raise `timeout_seconds` if needed. The dashboard uses local inference and reports model errors without switching to mock mode.

## Run locally

Open three PowerShell terminals in the repository root and leave each service running.

**Terminal 1 — Marketplace**

```powershell
.\.venv\Scripts\python.exe -m uvicorn marketplace.main:app --host 127.0.0.1 --port 8001
```

**Terminal 2 — KitProof API**

```powershell
.\.venv\Scripts\python.exe -m kit operator-token
.\.venv\Scripts\python.exe -m uvicorn kit.api:app --host 127.0.0.1 --port 8000
```

**Terminal 3 — Dashboard**

```powershell
npm.cmd --prefix web run dev -- --hostname 127.0.0.1 --port 3000
```

Open [the dashboard](http://127.0.0.1:3000). Paste the token printed in terminal 2 into **Operator token**. Keep it private. Enter `4 noteboks and 6 pens under ₹150` and select **Start run**. The recorded run verified a ₹128 basket. Use **Stop** to block further writes to the active run. Run the API on loopback with one worker.

## Attack checks and tests

Run these from the repository root. The commands use disposable state and run without a GPU, model or separately started services.

```powershell
.\.venv\Scripts\python.exe -m kit attack impersonation
.\.venv\Scripts\python.exe -m kit attack reviews
.\.venv\Scripts\python.exe -m kit attack bad-work
.\.venv\Scripts\python.exe -m pytest -q
```

See [SUBMISSION.md](SUBMISSION.md) for the recorded results and project limits.
