from contextlib import asynccontextmanager
from pathlib import Path
import secrets
from typing import Literal

from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import Field

from .config import ROOT
from .fixtures import DEMAND, FIXTURE_ID
from .identity import create_secret_file
from .runner import BusyError, Workflow
from .store import TERMINAL
from .verify import StrictModel, best_basket, reference_catalog

DATA = ROOT / ".kitproof"


class RunRequest(StrictModel):
    fixture: Literal["school-kits", "marketplace"] = FIXTURE_ID
    mode: Literal["mock", "local"] | None = None
    requirements: str | None = Field(default=None, max_length=600)


def operator_token(directory: Path):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "operator.token"
    try:
        with create_secret_file(path) as file:
            file.write(secrets.token_urlsafe(32).encode("ascii"))
    except FileExistsError:
        pass
    return path.read_text(encoding="ascii").strip()


def make_app(directory=DATA, workflow=None, pace=0.9):
    @asynccontextmanager
    async def lifespan(app):
        app.state.workflow = workflow or Workflow(directory)
        app.state.token = operator_token(directory)
        # An active row on startup was left by the previous single-worker session.
        latest = app.state.workflow.latest()
        if latest and latest["state"] not in TERMINAL:
            app.state.workflow.stop(latest["id"])
        yield

    app = FastAPI(title="KitProof", lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origins=["http://127.0.0.1:3000"],
                       allow_methods=["GET", "POST"], allow_headers=["X-Operator-Token", "Content-Type"])

    def authorize(request, token):
        if not token or not secrets.compare_digest(token.encode(), request.app.state.token.encode()):
            raise HTTPException(403, "Valid local operator token required.")

    @app.get("/agents")
    def profiles(request: Request):
        return request.app.state.workflow.profiles()

    @app.get("/stockout")
    def stockout():
        # Scenario math uses a fresh catalog and does not access the ledger.
        available = [pack for pack in reference_catalog() if pack["id"] != "C"]
        return {"removed": "C", "basket": best_basket(DEMAND, available)}

    @app.get("/runs/latest")
    def latest_run(request: Request):
        return request.app.state.workflow.latest()

    @app.post("/runs", status_code=202)
    def create_run(body: RunRequest, request: Request, background: BackgroundTasks,
                   x_operator_token: str | None = Header(default=None)):
        authorize(request, x_operator_token)
        kit = request.app.state.workflow
        try:
            run_id = kit.create(body.mode or kit.config["model"]["mode"], body.fixture, body.requirements)
        except BusyError as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        background.add_task(kit.execute, run_id, pace=pace)
        return {"id": run_id}

    @app.get("/runs/{run_id}")
    def read_run(run_id: str, request: Request):
        try:
            return request.app.state.workflow.run(run_id)
        except KeyError as exc:
            raise HTTPException(404, "Run not found.") from exc

    @app.get("/runs/{run_id}/events")
    def read_events(run_id: str, request: Request, after: int = Query(default=0, ge=0)):
        try:
            return request.app.state.workflow.events(run_id, after)
        except KeyError as exc:
            raise HTTPException(404, "Run not found.") from exc

    @app.post("/runs/{run_id}/stop")
    def stop_run(run_id: str, request: Request, x_operator_token: str | None = Header(default=None)):
        authorize(request, x_operator_token)
        try:
            return request.app.state.workflow.stop(run_id)
        except KeyError as exc:
            raise HTTPException(404, "Run not found.") from exc

    return app


app = make_app()
