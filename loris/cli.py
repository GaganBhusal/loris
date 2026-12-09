"""Typer CLI entry point for loris (lrs)."""

from __future__ import annotations

import json
import os
import queue
import shlex
import shutil
import sys
import threading
import urllib.request
from pathlib import Path
from typing import Any, Optional

import typer
import uvicorn
from rich.console import Console
from rich.panel import Panel
from rich.syntax import Syntax
from rich.table import Table

from loris import __version__
from loris.bundler import create_bundle
from loris.config import find_loris_root, get_loris_dir, load_config, write_default_config
from loris.differ import save_snapshot
from loris.recorder import ClipRecorder
from loris.runner import CondaEnvironmentError, capture_runtime_context, execute_phase
from loris.server import create_app
from loris.storage import LorisStorage

app = typer.Typer(
    name="loris",
    help="Local-first visual lab notebook & live task companion.",
    no_args_is_help=True,
)
console = Console()


def _require_root() -> Path:
    root = find_loris_root()
    if root is None:
        console.print("[red]Not a loris project.[/red] Run [bold]lrs init[/bold] first.")
        raise typer.Exit(code=1)
    return root


def _ensure_gitignore(root: Path) -> None:
    gi = root / ".gitignore"
    entry = ".loris/"
    if gi.is_file():
        lines = gi.read_text(encoding="utf-8", errors="replace").splitlines()
        if any(ln.strip() in (".loris", ".loris/") for ln in lines):
            return
        prefix = "\n" if lines and lines[-1].strip() else ""
        gi.write_text("\n".join(lines) + f"{prefix}{entry}\n", encoding="utf-8")
    else:
        gi.write_text(f"{entry}\n", encoding="utf-8")


@app.command()
def version() -> None:
    """Show loris version."""
    console.print(f"loris v{__version__}")


@app.command()
def init(
    path: Optional[Path] = typer.Argument(None, help="Directory to initialize (default: cwd)."),
) -> None:
    """Initialize .loris/ tracking and capture Phase 0 (BASELINE)."""
    root = (path or Path.cwd()).resolve()
    loris_dir = get_loris_dir(root)
    already = loris_dir.is_dir()

    storage = LorisStorage(root)
    storage.init_db()
    write_default_config(root, overwrite=False)
    _ensure_gitignore(root)
    config = load_config(root)

    if not already or storage.get_phase(0) is None:
        file_count = save_snapshot(root, loris_dir, config)
        ctx = capture_runtime_context(root, None)
        storage.create_phase(
            phase_num=0,
            command="lrs init",
            classification="BASELINE",
            status="BASELINE",
            conda_env=ctx["conda_env"],
            python_path=ctx["python_path"],
            cwd=str(root),
            git_branch=ctx["git_branch"],
            git_commit=ctx["git_commit"],
            gpu_info=ctx["gpu_info"],
            duration_sec=0.0,
            exit_code=0,
            notes=f"Baseline snapshot ({file_count} files tracked)",
        )
        snap_msg = f"Captured Phase 0 (BASELINE) with {file_count} tracked files."
    else:
        snap_msg = "Workspace already initialized; verified .loris/ structure."

    console.print(
        Panel.fit(
            f"[bold green]loris initialized[/bold green] in [cyan]{root}[/cyan]\n"
            f"{snap_msg}\n\n"
            "[bold]Quick-start commands:[/bold]\n"
            "  [yellow]lrs run <command>[/yellow]   Run & track a command as a causal phase\n"
            "  [yellow]lrs ui[/yellow]              Launch the live Companion Sidebar Web UI\n"
            "  [yellow]lrs status[/yellow]          View phase timeline summary\n"
            "  [yellow]lrs bundle[/yellow]          Prepare an Antigravity / Gemini report bundle",
            title="loris",
        )
    )


@app.command(
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
)
def run(
    ctx: typer.Context,
    loris_env: Optional[str] = typer.Option(
        None, "--loris-env", help="Override Conda environment for this run."
    ),
) -> None:
    """Execute a command inside a tracked PTY phase."""
    root = _require_root()
    if not ctx.args:
        console.print("[red]No command provided.[/red] Example: [bold]lrs run python train.py[/bold]")
        raise typer.Exit(code=2)

    command = shlex.join(ctx.args)
    loris_dir = get_loris_dir(root)
    server_json = loris_dir / "server.json"
    event_q: queue.Queue[tuple[str, Any] | None] | None = None
    sender_thread: threading.Thread | None = None

    if server_json.is_file():
        try:
            srv = json.loads(server_json.read_text(encoding="utf-8"))
            srv_pid = srv.get("pid")
            if isinstance(srv_pid, int):
                os.kill(srv_pid, 0)
            srv_port = int(srv.get("port", 8420))
            event_q = queue.Queue()

            def _forward_loop() -> None:
                url = f"http://127.0.0.1:{srv_port}/api/internal/event"
                while True:
                    item = event_q.get()
                    if item is None:
                        break
                    ev_name, ev_data = item
                    try:
                        body = json.dumps({"event": ev_name, "data": ev_data}).encode("utf-8")
                        req = urllib.request.Request(
                            url,
                            data=body,
                            headers={"Content-Type": "application/json"},
                            method="POST",
                        )
                        urllib.request.urlopen(req, timeout=1.0).close()
                    except Exception:
                        pass

            sender_thread = threading.Thread(target=_forward_loop, daemon=True)
            sender_thread.start()
        except (OSError, ValueError, json.JSONDecodeError):
            server_json.unlink(missing_ok=True)
            event_q = None

    def _on_event(ev_name: str, ev_data: dict[str, Any]) -> None:
        if event_q is not None:
            event_q.put((ev_name, ev_data))

    try:
        phase = execute_phase(
            root=root,
            command=command,
            conda_env=loris_env,
            echo_to_terminal=True,
            on_phase_event=_on_event if event_q is not None else None,
        )
    except CondaEnvironmentError as exc:
        console.print(str(exc), style="red", markup=False)
        raise typer.Exit(code=2) from exc
    finally:
        if event_q is not None:
            event_q.put(None)
        if sender_thread is not None:
            sender_thread.join(timeout=1.5)

    exit_code = phase.get("exit_code")
    if exit_code is not None and exit_code != 0:
        raise typer.Exit(code=int(exit_code))


@app.command()
def record(
    phase_num: Optional[int] = typer.Argument(
        None, help="Phase number to attach clip to (default: running or latest)."
    ),
) -> None:
    """Record screen video on demand and attach it to a phase."""
    root = _require_root()
    rec = ClipRecorder(root)
    ok, target, msg = rec.start(phase_num)
    if not ok:
        console.print(f"[red]{msg}[/red]")
        raise typer.Exit(code=1)

    console.print(
        f"[bold red]REC[/bold red] Recording Phase #{target} — press [bold]Enter[/bold] or [bold]Ctrl+C[/bold] to stop."
    )
    try:
        input()
    except (KeyboardInterrupt, EOFError):
        pass
    saved_phase, clip_rel = rec.stop()
    if clip_rel:
        console.print(f"[green]Saved clip for Phase #{saved_phase}:[/green] [cyan].loris/{clip_rel}[/cyan]")
    else:
        console.print("[yellow]Recording stopped (no video saved).[/yellow]")


@app.command()
def ui(
    lan: bool = typer.Option(False, "--lan", help="Bind 0.0.0.0 for LAN / phone access."),
    port: Optional[int] = typer.Option(None, "--port", "-p", help="Port to bind (default: 8420)."),
) -> None:
    """Launch the local FastAPI Companion Web UI."""
    root = _require_root()
    config = load_config(root)
    host = "0.0.0.0" if lan else config.ui_host
    bind_port = port or config.ui_port
    console.print(
        f"[bold green]loris Companion UI[/bold green] running at [cyan]http://{host}:{bind_port}[/cyan]"
    )
    fastapi_app = create_app(root, port=bind_port)
    uvicorn.run(fastapi_app, host=host, port=bind_port, log_level="warning")


@app.command()
def status(
    limit: int = typer.Option(15, "--limit", "-n", help="Number of recent phases to show."),
) -> None:
    """Show the causal phase timeline."""
    root = _require_root()
    storage = LorisStorage(root)
    phases = storage.list_phases(limit=limit)

    table = Table(title=f"Loris Timeline — {root.name}")
    table.add_column("#", justify="right", style="bold")
    table.add_column("Class")
    table.add_column("Status")
    table.add_column("Dur", justify="right")
    table.add_column("Env")
    table.add_column("Diff")
    table.add_column("Metrics")
    table.add_column("Command")

    for p in phases:
        dur = f"{p['duration_sec']:.2f}s" if p["duration_sec"] is not None else "—"
        ds = p.get("diff_stats") or {}
        n_files = (ds.get("files_modified", 0) + ds.get("files_added", 0) + ds.get("files_deleted", 0))
        diff_str = f"{n_files}f (+{ds.get('insertions', 0)}/-{ds.get('deletions', 0)})" if n_files else "—"
        metrics_str = ", ".join(f"{k}={v}" for k, v in (p.get("metrics") or {}).items()) or "—"
        st = p["status"]
        st_style = "green" if st in ("DONE", "BASELINE") else ("red" if st == "FAILED" else "yellow")
        table.add_row(
            str(p["phase_num"]),
            p["classification"],
            f"[{st_style}]{st}[/{st_style}]",
            dur,
            p.get("conda_env") or "system",
            diff_str,
            metrics_str,
            p["command"],
        )
    console.print(table)


@app.command()
def diff(
    phase_num: Optional[int] = typer.Argument(None, help="Phase number to inspect (default: latest)."),
) -> None:
    """Display the code diff captured before a phase."""
    root = _require_root()
    storage = LorisStorage(root)
    loris_dir = get_loris_dir(root)

    if phase_num is None:
        phases = storage.list_phases()
        if not phases:
            console.print("No phases recorded yet.")
            return
        phase = phases[-1]
    else:
        phase = storage.get_phase(phase_num)
        if not phase:
            console.print(f"[red]Phase #{phase_num} not found.[/red]")
            raise typer.Exit(code=1)

    patch_rel = phase.get("diff_patch")
    if not patch_rel or not (loris_dir / patch_rel).is_file():
        console.print(f"Phase #{phase['phase_num']} has no code diff.")
        return

    patch_text = (loris_dir / patch_rel).read_text(encoding="utf-8", errors="replace")
    console.print(f"[bold]Diff for Phase #{phase['phase_num']}[/bold] ({phase['command']}):")
    console.print(Syntax(patch_text, "diff", theme="monokai", line_numbers=False))


@app.command()
def bundle(
    phases: Optional[str] = typer.Option(
        None, "--phases", "-p", help="Phase range or list, e.g. '1..8' or '1,3,5'."
    ),
) -> None:
    """Compile selected phases into an Antigravity-ready bundle & report prompt."""
    root = _require_root()
    bundle_path, prompt_path = create_bundle(root, phases)
    console.print(
        Panel.fit(
            f"[bold green]Bundle created:[/bold green] [cyan]{bundle_path.relative_to(root)}[/cyan]\n"
            f"[bold green]Prompt template:[/bold green] [cyan]{prompt_path.relative_to(root)}[/cyan]\n\n"
            "Open the prompt template inside Antigravity to generate your report with Gemini Hydrogen.",
            title="loris bundle",
        )
    )


if __name__ == "__main__":
    app()
