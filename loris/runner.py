"""PTY execution engine, Conda resolver, context capture, and phase runner."""

from __future__ import annotations

import fcntl
import os
import select
import shutil
import signal
import struct
import subprocess
import sys
import termios
import time
import tty
from pathlib import Path
from typing import Any, Callable

import ptyprocess

from loris.classifier import classify_command, should_upgrade_to_training
from loris.config import LorisConfig, get_loris_dir, load_config
from loris.differ import compute_diff_and_update_snapshot
from loris.notifier import send_notification
from loris.parser import extract_error_summary, extract_metrics
from loris.storage import LorisStorage, utc_now_iso

CHECKPOINT_EXTS = (".pt", ".pth", ".onnx", ".ckpt", ".safetensors")


def resolve_conda_envs() -> list[dict[str, Any]]:
    """Parse `conda info --envs` to list available Conda environments."""
    conda_bin = shutil.which("conda")
    if not conda_bin:
        return []
    try:
        res = subprocess.run(
            [conda_bin, "info", "--envs"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if res.returncode != 0:
            return []
        envs: list[dict[str, Any]] = []
        for line in res.stdout.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            active = "*" in line
            cleaned = line.replace("*", " ").split()
            if len(cleaned) >= 2:
                envs.append({"name": cleaned[0], "path": cleaned[-1], "active": active})
            elif len(cleaned) == 1:
                p = cleaned[0]
                envs.append({"name": Path(p).name, "path": p, "active": active})
        return envs
    except (OSError, subprocess.SubprocessError):
        return []


class CondaEnvironmentError(ValueError):
    """The requested Conda environment could not be resolved."""


def build_conda_env_vars(conda_env: str | None) -> tuple[dict[str, str], str, str]:
    """Prepare child environment variables with selected Conda environment activated."""
    env = os.environ.copy()
    env.setdefault("TERM", "xterm-256color")

    active_env = env.get("CONDA_DEFAULT_ENV")
    target_env = active_env or "system"
    if conda_env and conda_env not in (active_env, "system"):
        match = next((e for e in resolve_conda_envs() if e["name"] == conda_env), None)
        if match is None or not Path(match["path"]).is_dir():
            raise CondaEnvironmentError(f"Conda environment {conda_env!r} was not found.")
        prefix = Path(match["path"])
        old_path = env.get("PATH", "")
        env["PATH"] = os.pathsep.join(filter(None, [str(prefix / "bin"), old_path]))
        env["CONDA_DEFAULT_ENV"] = conda_env
        env["CONDA_PREFIX"] = str(prefix)
        target_env = conda_env

    python_path = shutil.which("python", path=env.get("PATH")) or sys.executable
    return env, target_env, python_path


def _run_quick(cmd: list[str], cwd: Path) -> str | None:
    try:
        res = subprocess.run(
            cmd,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        out = res.stdout.strip()
        return out if res.returncode == 0 and out else None
    except (OSError, subprocess.SubprocessError):
        return None


def capture_runtime_context(cwd: Path, conda_env: str | None) -> dict[str, Any]:
    """Capture Conda env, Python path, Git branch/commit, and GPU info."""
    env_vars, resolved_env, python_path = build_conda_env_vars(conda_env)
    git_branch = _run_quick(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd)
    git_commit = _run_quick(["git", "rev-parse", "--short", "HEAD"], cwd)
    gpu_info = None
    if shutil.which("nvidia-smi"):
        gpu_info = _run_quick(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.used,memory.total",
                "--format=csv,noheader",
            ],
            cwd,
        )
    return {
        "env_vars": env_vars,
        "conda_env": resolved_env,
        "python_path": python_path,
        "git_branch": git_branch,
        "git_commit": git_commit,
        "gpu_info": gpu_info,
    }


def _scan_checkpoint_mtimes(root: Path, since_ts: float) -> bool:
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in (".git", ".loris", "__pycache__", "node_modules")]
        for name in filenames:
            if name.lower().endswith(CHECKPOINT_EXTS):
                fp = Path(dirpath) / name
                try:
                    if fp.stat().st_mtime >= since_ts:
                        return True
                except OSError:
                    continue
    return False


def _sync_winsize(proc: ptyprocess.PtyProcess) -> None:
    try:
        if sys.stdout.isatty():
            packed = fcntl.ioctl(sys.stdout.fileno(), termios.TIOCGWINSZ, b"\x00" * 8)
            rows, cols, _, _ = struct.unpack("HHHH", packed)
            if rows > 0 and cols > 0:
                proc.setwinsize(rows, cols)
    except OSError:
        pass


def execute_phase(
    *,
    root: Path,
    command: str,
    conda_env: str | None = None,
    echo_to_terminal: bool = True,
    phase_num: int | None = None,
    on_phase_event: Callable[[str, dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Execute a command as a tracked causal phase with live PTY streaming."""
    config: LorisConfig = load_config(root)
    storage = LorisStorage(root)
    storage.init_db()
    loris_dir = get_loris_dir(root)

    ctx = capture_runtime_context(root, conda_env)
    classification = classify_command(command)
    if phase_num is None:
        reserved = storage.create_phase(
            command=command, classification=classification, status="QUEUED",
            conda_env=conda_env, cwd=str(root),
        )
        phase_num = reserved["phase_num"]

    log_rel = f"logs/phase_{phase_num:03d}.log"
    log_path = loris_dir / log_rel
    try:
        patch_rel, diff_stats = compute_diff_and_update_snapshot(root, loris_dir, phase_num, config)
        phase = storage.update_phase(
            phase_num,
            classification=classification,
            status="RUNNING",
            conda_env=ctx["conda_env"],
            python_path=ctx["python_path"],
            cwd=str(root),
            git_branch=ctx["git_branch"],
            git_commit=ctx["git_commit"],
            gpu_info=ctx["gpu_info"],
            started_at=utc_now_iso(),
            diff_patch=patch_rel,
            diff_stats=diff_stats,
            log_path=log_rel,
        )
    except Exception as exc:
        if echo_to_terminal:
            storage.update_phase(
                phase_num, status="FAILED", ended_at=utc_now_iso(), exit_code=1,
                error_summary=f"{type(exc).__name__}: {exc}",
            )
        raise

    if on_phase_event:
        on_phase_event("phase_started", phase)

    shell = os.environ.get("SHELL", "/bin/bash")
    if not Path(shell).exists():
        shell = "/bin/bash"

    start_mono = time.monotonic()
    start_wall = time.time()
    raw_chunks: list[str] = []
    last_upgrade_check = start_mono
    upgraded = False

    proc = ptyprocess.PtyProcess.spawn(
        [shell, "-c", command],
        cwd=str(root),
        env=ctx["env_vars"],
    )
    if echo_to_terminal:
        _sync_winsize(proc)

    orig_stdin_fd: int | None = None
    active_stdin_fd: int | None = None
    old_termios: Any = None
    prev_winch: Any = None
    interrupted = False

    if echo_to_terminal and sys.stdin.isatty():
        try:
            orig_stdin_fd = sys.stdin.fileno()
            old_termios = termios.tcgetattr(orig_stdin_fd)
            tty.setraw(orig_stdin_fd)
            active_stdin_fd = orig_stdin_fd
        except (OSError, termios.error):
            orig_stdin_fd = None
            active_stdin_fd = None
            old_termios = None

    if echo_to_terminal:
        try:
            prev_winch = signal.getsignal(signal.SIGWINCH)
            signal.signal(signal.SIGWINCH, lambda _s, _f: _sync_winsize(proc))
        except (OSError, ValueError):
            prev_winch = None

    try:
        with log_path.open("w", encoding="utf-8", errors="replace") as lf:
            watch_fds = [proc.fd] + ([active_stdin_fd] if active_stdin_fd is not None else [])
            while True:
                try:
                    rlist, _, _ = select.select(watch_fds, [], [], 0.15)
                except InterruptedError:
                    continue

                if active_stdin_fd is not None and active_stdin_fd in rlist:
                    try:
                        user_bytes = os.read(active_stdin_fd, 1024)
                        if user_bytes:
                            proc.write(user_bytes)
                    except OSError:
                        watch_fds = [proc.fd]
                        active_stdin_fd = None

                if proc.fd in rlist:
                    try:
                        data = proc.read(4096)
                    except EOFError:
                        break
                    if not data:
                        break
                    text = data.decode("utf-8", errors="replace") if isinstance(data, bytes) else data
                    raw_chunks.append(text)
                    lf.write(text)
                    lf.flush()
                    if echo_to_terminal:
                        sys.stdout.write(text)
                        sys.stdout.flush()
                    if on_phase_event:
                        on_phase_event("log_chunk", {"phase_num": phase_num, "chunk": text})
                elif not proc.isalive():
                    break

                now = time.monotonic()
                if not upgraded and now - last_upgrade_check >= 2.0:
                    last_upgrade_check = now
                    elapsed = now - start_mono
                    ckpt = _scan_checkpoint_mtimes(root, start_wall)
                    combined = "".join(raw_chunks[-50:])
                    if should_upgrade_to_training(
                        classification,
                        elapsed,
                        combined,
                        ckpt,
                        config.training_upgrade_seconds,
                    ):
                        classification = "TRAINING"
                        upgraded = True
                        updated = storage.update_phase(phase_num, classification="TRAINING")
                        if on_phase_event:
                            on_phase_event("phase_updated", updated)
    except KeyboardInterrupt:
        interrupted = True
        try:
            proc.kill(signal.SIGINT)
        except OSError:
            pass
    finally:
        if old_termios is not None and orig_stdin_fd is not None:
            try:
                termios.tcsetattr(orig_stdin_fd, termios.TCSADRAIN, old_termios)
            except (OSError, termios.error):
                pass
        if prev_winch is not None:
            try:
                signal.signal(signal.SIGWINCH, prev_winch)
            except (OSError, ValueError):
                pass

    try:
        proc.wait()
    except ptyprocess.PtyProcessError:
        pass

    if interrupted:
        exit_code = 130
    elif proc.exitstatus is not None:
        exit_code = proc.exitstatus
    elif proc.signalstatus is not None:
        exit_code = 128 + proc.signalstatus
    else:
        exit_code = 1
    duration_sec = round(time.monotonic() - start_mono, 3)

    full_log = "".join(raw_chunks)
    if not upgraded:
        ckpt = _scan_checkpoint_mtimes(root, start_wall)
        if should_upgrade_to_training(
            classification,
            duration_sec,
            full_log,
            ckpt,
            config.training_upgrade_seconds,
        ):
            classification = "TRAINING"

    metrics = extract_metrics(full_log)
    error_summary = extract_error_summary(full_log, exit_code)
    status = "DONE" if exit_code == 0 else "FAILED"

    final_phase = storage.update_phase(
        phase_num,
        classification=classification,
        status=status,
        ended_at=utc_now_iso(),
        duration_sec=duration_sec,
        exit_code=exit_code,
        metrics=metrics,
        error_summary=error_summary,
    )

    if on_phase_event:
        on_phase_event("phase_finished", final_phase)

    if exit_code != 0:
        snippet = (error_summary or f"Exit code {exit_code}").splitlines()[-1][:160]
        send_notification(
            f"Loris Phase #{phase_num} Failed",
            f"{command}\n{snippet}",
            urgency="critical",
        )
    elif duration_sec > config.notify_min_seconds:
        send_notification(
            f"Loris Phase #{phase_num} Done ({duration_sec:.1f}s)",
            command,
            urgency="normal",
        )

    return final_phase
