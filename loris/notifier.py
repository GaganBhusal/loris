"""Ubuntu desktop notifications via notify-send."""

from __future__ import annotations

import shutil
import subprocess


def send_notification(title: str, body: str, urgency: str = "normal") -> bool:
    """Send a non-intrusive desktop notification via notify-send if available."""
    notify_bin = shutil.which("notify-send")
    if not notify_bin:
        return False
    try:
        subprocess.run(
            [notify_bin, "-u", urgency, "-a", "loris", title, body],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=3,
        )
        return True
    except (OSError, subprocess.SubprocessError):
        return False
