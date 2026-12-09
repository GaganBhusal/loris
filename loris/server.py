"""FastAPI REST + WebSocket server and task queue/parallel manager."""

from __future__ import annotations

import asyncio
import difflib
import json
import logging
import os
import queue
import shlex
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from loris.bundler import create_bundle
from loris.classifier import classify_command
from loris.config import get_loris_dir
from loris.differ import compute_diff_between_phases
from loris.parser import clean_log_text
from loris.recorder import ClipRecorder
from loris.runner import execute_phase, resolve_conda_envs
from loris.storage import LorisStorage, utc_now_iso

logger = logging.getLogger(__name__)
WEB_DIR = Path(__file__).parent / "web"


class RunRequest(BaseModel):
    command: str
    conda_env: str | None = None


class ModeRequest(BaseModel):
    mode: str


class BundleRequest(BaseModel):
    phases: str | None = None


class RecordStartRequest(BaseModel):
    phase_num: int | None = None


class InternalEventRequest(BaseModel):
    event: str
    data: Any


class ConnectionManager:
    """Manages active WebSocket clients and thread-safe broadcasts."""

    def __init__(self) -> None:
        self.clients: set[WebSocket] = set()
        self.loop: asyncio.AbstractEventLoop | None = None

    def set_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop = loop

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self.clients.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self.clients.discard(ws)

    async def broadcast(self, event: str, data: Any) -> None:
        payload = {"event": event, "data": data}
        dead: list[WebSocket] = []
        for ws in list(self.clients):
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)

    def broadcast_threadsafe(self, event: str, data: Any) -> None:
        if self.loop and self.loop.is_running():
            asyncio.run_coroutine_threadsafe(self.broadcast(event, data), self.loop)


class TaskDispatcher:
    """Supports sequential Queue Mode and concurrent Parallel Mode."""

    def __init__(
        self,
        root: Path,
        ws_manager: ConnectionManager,
    ) -> None:
        self.root = root
        self.storage = LorisStorage(root)
        self.ws_manager = ws_manager
        self.mode = "queue"
        self._queue: queue.Queue[tuple[int, str, str | None]] = queue.Queue()
        self._parallel_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="loris-par")
        self._worker = threading.Thread(target=self._queue_loop, daemon=True)
        self._worker.start()

    def _run_one(self, phase_num: int, command: str, conda_env: str | None) -> None:
        try:
            execute_phase(
                root=self.root,
                command=command,
                conda_env=conda_env,
                echo_to_terminal=False,
                phase_num=phase_num,
                on_phase_event=self.ws_manager.broadcast_threadsafe,
            )
        except Exception as exc:
            logger.exception("Phase %s failed during execution", phase_num)
            try:
                phase = self.storage.update_phase(
                    phase_num, status="FAILED", ended_at=utc_now_iso(), exit_code=1,
                    error_summary=f"{type(exc).__name__}: {exc}",
                )
                self.ws_manager.broadcast_threadsafe("phase_finished", phase)
            except Exception:
                logger.exception("Could not record failure for phase %s", phase_num)

    def _queue_loop(self) -> None:
        while True:
            phase_num, command, conda_env = self._queue.get()
            try:
                self._run_one(phase_num, command, conda_env)
            finally:
                self._queue.task_done()

    def submit(self, command: str, conda_env: str | None = None) -> dict[str, Any]:
        phase = self.storage.create_phase(
            command=command,
            classification=classify_command(command),
            status="QUEUED",
            conda_env=conda_env,
            cwd=str(self.root),
        )
        phase_num = phase["phase_num"]
        self.ws_manager.broadcast_threadsafe("phase_queued", phase)
        if self.mode == "parallel":
            self._parallel_pool.submit(self._run_one, phase_num, command, conda_env)
        else:
            self._queue.put((phase_num, command, conda_env))
        return phase


def create_app(root: Path, port: int = 8420) -> FastAPI:
    """Create the FastAPI Companion UI & API server for a loris project."""
    root = root.resolve()
    loris_dir = get_loris_dir(root)
    storage = LorisStorage(root)
    storage.init_db()

    ws_manager = ConnectionManager()
    dispatcher = TaskDispatcher(root, ws_manager)
    recorder = ClipRecorder(root)
    server_info_path = loris_dir / "server.json"

    app = FastAPI(title="loris Companion", version="0.1.0")

    @app.on_event("startup")
    async def _on_startup() -> None:
        ws_manager.set_loop(asyncio.get_running_loop())
        server_info_path.write_text(
            json.dumps({"port": port, "pid": os.getpid()}),
            encoding="utf-8",
        )

    @app.on_event("shutdown")
    async def _on_shutdown() -> None:
        if recorder.is_recording:
            recorder.stop()
        server_info_path.unlink(missing_ok=True)

    if WEB_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")

    media_dir = loris_dir / "media"
    media_dir.mkdir(parents=True, exist_ok=True)
    app.mount("/media", StaticFiles(directory=str(media_dir)), name="media")

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(WEB_DIR / "index.html")

    @app.get("/api/state")
    async def get_state() -> dict[str, Any]:
        return {
            "project_root": str(root),
            "project_name": root.name,
            "mode": dispatcher.mode,
            "recording": recorder.is_recording,
            "recording_phase": recorder.active_phase_num,
            "conda_envs": resolve_conda_envs(),
            "phases": storage.list_phases(),
        }

    @app.get("/api/phases")
    async def list_phases() -> list[dict[str, Any]]:
        return storage.list_phases()

    @app.get("/api/phases/{phase_num}/log")
    async def get_phase_log(phase_num: int) -> dict[str, str]:
        phase = storage.get_phase(phase_num)
        if not phase:
            raise HTTPException(status_code=404, detail="Phase not found")
        log_rel = phase.get("log_path")
        if not log_rel or not (loris_dir / log_rel).is_file():
            return {"log": ""}
        raw = (loris_dir / log_rel).read_text(encoding="utf-8", errors="replace")
        return {"log": clean_log_text(raw)}

    @app.get("/api/phases/{phase_num}/diff", response_class=PlainTextResponse)
    async def get_phase_diff(phase_num: int) -> str:
        phase = storage.get_phase(phase_num)
        if not phase:
            raise HTTPException(status_code=404, detail="Phase not found")
        diff_rel = phase.get("diff_patch")
        if not diff_rel or not (loris_dir / diff_rel).is_file():
            return ""
        return (loris_dir / diff_rel).read_text(encoding="utf-8", errors="replace")

    @app.get("/api/compare")
    async def compare_phases(a: int, b: int) -> dict[str, Any]:
        pa = storage.get_phase(a)
        pb = storage.get_phase(b)
        if not pa or not pb:
            raise HTTPException(status_code=404, detail="One or both phases not found")

        try:
            toks_a = shlex.split(pa["command"])
        except ValueError:
            toks_a = pa["command"].split()
        try:
            toks_b = shlex.split(pb["command"])
        except ValueError:
            toks_b = pb["command"].split()
        cmd_diff = "\n".join(
            difflib.unified_diff(
                toks_a,
                toks_b,
                fromfile=f"phase_{a}_cmd",
                tofile=f"phase_{b}_cmd",
                lineterm="",
            )
        )

        code_diff, code_stats = compute_diff_between_phases(loris_dir, a, b)

        ma = pa.get("metrics") or {}
        mb = pb.get("metrics") or {}
        deltas: dict[str, Any] = {}
        for k in sorted(set(ma) | set(mb)):
            va, vb = ma.get(k), mb.get(k)
            deltas[k] = {
                "a": va,
                "b": vb,
                "delta": round(vb - va, 6) if isinstance(va, (int, float)) and isinstance(vb, (int, float)) else None,
            }

        return {
            "phase_a": pa,
            "phase_b": pb,
            "command_diff": cmd_diff,
            "code_diff": code_diff,
            "code_diff_stats": code_stats,
            "metric_deltas": deltas,
        }

    @app.post("/api/run")
    async def run_command(req: RunRequest) -> dict[str, Any]:
        cmd = req.command.strip()
        if not cmd:
            raise HTTPException(status_code=400, detail="Command cannot be empty")
        return dispatcher.submit(cmd, req.conda_env)

    @app.post("/api/phases/{phase_num}/rerun")
    async def rerun_phase(phase_num: int) -> dict[str, Any]:
        phase = storage.get_phase(phase_num)
        if not phase:
            raise HTTPException(status_code=404, detail="Phase not found")
        if phase["classification"] == "BASELINE":
            raise HTTPException(status_code=400, detail="Cannot re-run BASELINE phase")
        return dispatcher.submit(phase["command"], phase.get("conda_env"))

    @app.post("/api/mode")
    async def set_mode(req: ModeRequest) -> dict[str, str]:
        if req.mode not in ("queue", "parallel"):
            raise HTTPException(status_code=400, detail="Mode must be 'queue' or 'parallel'")
        dispatcher.mode = req.mode
        await ws_manager.broadcast("mode_changed", {"mode": req.mode})
        return {"mode": req.mode}

    @app.post("/api/record/start")
    async def start_recording(req: RecordStartRequest | None = None) -> dict[str, Any]:
        target = req.phase_num if req else None
        ok, phase_num, msg = recorder.start(target)
        if not ok:
            raise HTTPException(status_code=400, detail=msg)
        await ws_manager.broadcast(
            "recording_state",
            {"recording": True, "phase_num": phase_num},
        )
        return {"recording": True, "phase_num": phase_num, "message": msg}

    @app.post("/api/record/stop")
    async def stop_recording() -> dict[str, Any]:
        phase_num, clip_rel = recorder.stop()
        await ws_manager.broadcast(
            "recording_state",
            {"recording": False, "phase_num": phase_num},
        )
        if phase_num is not None and clip_rel:
            updated = storage.get_phase(phase_num)
            if updated:
                await ws_manager.broadcast("phase_updated", updated)
        return {"recording": False, "phase_num": phase_num, "clip_path": clip_rel}

    @app.post("/api/internal/event")
    async def receive_internal_event(req: InternalEventRequest) -> dict[str, bool]:
        await ws_manager.broadcast(req.event, req.data)
        return {"ok": True}

    @app.post("/api/bundle")
    async def generate_bundle(req: BundleRequest) -> dict[str, str]:
        bundle_path, prompt_path = create_bundle(root, req.phases)
        return {
            "bundle_path": bundle_path.relative_to(root).as_posix(),
            "prompt_path": prompt_path.relative_to(root).as_posix(),
        }

    @app.websocket("/ws")
    async def websocket_endpoint(ws: WebSocket) -> None:
        await ws_manager.connect(ws)
        try:
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            ws_manager.disconnect(ws)

    return app
