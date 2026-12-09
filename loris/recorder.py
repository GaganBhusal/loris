"""On-demand screen/window clip recorder for attaching visual clips to phases."""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import threading
from pathlib import Path

from loris.config import get_loris_dir
from loris.storage import LorisStorage


def _detect_x11_screen_size(display: str) -> str | None:
    xdpyinfo = shutil.which("xdpyinfo")
    if xdpyinfo:
        try:
            res = subprocess.run(
                [xdpyinfo, "-display", display],
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            for line in res.stdout.splitlines():
                if "dimensions:" in line:
                    dims = line.split("dimensions:", 1)[1].strip().split()[0]
                    if "x" in dims:
                        w_s, h_s = dims.split("x", 1)
                        w = max(2, int(w_s) - (int(w_s) % 2))
                        h = max(2, int(h_s) - (int(h_s) % 2))
                        return f"{w}x{h}"
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    return None


class ClipRecorder:
    """Manages on-demand video recording attached to a loris phase."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.loris_dir = get_loris_dir(self.root)
        self.storage = LorisStorage(self.root)
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[bytes] | None = None
        self._out_path: Path | None = None
        self._phase_num: int | None = None

    @property
    def is_recording(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    @property
    def active_phase_num(self) -> int | None:
        with self._lock:
            return self._phase_num

    def resolve_target_phase(self, phase_num: int | None = None) -> int | None:
        """Pick specified phase, or currently RUNNING phase, or latest non-baseline phase."""
        if phase_num is not None:
            p = self.storage.get_phase(phase_num)
            return phase_num if p else None
        phases = self.storage.list_phases()
        running = [p for p in phases if p["status"] == "RUNNING"]
        if running:
            return int(running[-1]["phase_num"])
        non_base = [p for p in phases if p["phase_num"] > 0]
        if non_base:
            return int(non_base[-1]["phase_num"])
        return int(phases[-1]["phase_num"]) if phases else None

    def start(self, phase_num: int | None = None) -> tuple[bool, int | None, str]:
        """Start recording a clip for target phase. Returns (ok, phase_num, message)."""
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return True, self._phase_num, f"Already recording Phase #{self._phase_num}"

            target = self.resolve_target_phase(phase_num)
            if target is None:
                return False, None, "No phase found to attach recording to."

            media_dir = self.loris_dir / "media"
            media_dir.mkdir(parents=True, exist_ok=True)
            out_path = media_dir / f"phase_{target:03d}_clip.mp4"

            cmd: list[str] | None = None
            wf_rec = shutil.which("wf-recorder")
            ffmpeg = shutil.which("ffmpeg")

            if wf_rec and os.environ.get("WAYLAND_DISPLAY"):
                cmd = [wf_rec, "-f", str(out_path)]
            elif ffmpeg and os.environ.get("DISPLAY"):
                disp = os.environ["DISPLAY"]
                cmd = [ffmpeg, "-y", "-f", "x11grab", "-framerate", "24"]
                size = _detect_x11_screen_size(disp)
                if size:
                    cmd.extend(["-video_size", size])
                cmd.extend(["-i", disp, "-pix_fmt", "yuv420p", str(out_path)])

            if not cmd:
                return False, target, "No Wayland/X11 recorder found (install ffmpeg or wf-recorder)."

            try:
                self._proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                self._out_path = out_path
                self._phase_num = target
                return True, target, f"Recording Phase #{target}..."
            except OSError as exc:
                self._proc = None
                self._out_path = None
                self._phase_num = None
                return False, target, f"Failed to start recorder: {exc}"

    def stop(self) -> tuple[int | None, str | None]:
        """Stop active recording, attach clip_path to phase, and return (phase_num, rel_path)."""
        with self._lock:
            if self._proc is None:
                return None, None
            proc = self._proc
            out_path = self._out_path
            target = self._phase_num
            self._proc = None
            self._out_path = None
            self._phase_num = None

        try:
            proc.send_signal(signal.SIGINT)
            proc.wait(timeout=5)
        except (OSError, subprocess.SubprocessError):
            try:
                proc.kill()
            except OSError:
                pass

        if target is not None and out_path and out_path.is_file() and out_path.stat().st_size > 0:
            rel = f"media/{out_path.name}"
            self.storage.update_phase(target, clip_path=rel)
            return target, rel
        return target, None
