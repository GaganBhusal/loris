"""Configuration management for loris (.loris/config.toml)."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

LORIS_DIR_NAME = ".loris"

DEFAULT_CONFIG_TOML = """# loris project configuration
max_file_size_mb = 5

ignore_dirs = [
    ".git",
    "__pycache__",
    ".loris",
    "node_modules",
    ".venv",
    "venv",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "dist",
    "build",
]

ignore_files = []

ignore_extensions = [
    ".pyc", ".pyo", ".so", ".dylib", ".dll", ".exe", ".bin",
    ".pt", ".pth", ".onnx", ".ckpt", ".safetensors", ".h5",
    ".npy", ".npz", ".png", ".jpg", ".jpeg", ".gif", ".webp",
    ".mp4", ".avi", ".mov", ".mkv", ".zip", ".tar", ".gz",
    ".bz2", ".xz", ".pdf", ".db", ".sqlite", ".sqlite3",
]

training_upgrade_seconds = 45
notify_min_seconds = 15
gui_poll_interval = 0.5
gui_snapshot_delay = 1.5
gui_clip_prompt_delay = 3.0
ui_host = "127.0.0.1"
ui_port = 8420
"""


@dataclass
class LorisConfig:
    """Resolved loris configuration."""

    max_file_size_mb: int = 5
    ignore_dirs: list[str] = field(
        default_factory=lambda: [
            ".git",
            "__pycache__",
            ".loris",
            "node_modules",
            ".venv",
            "venv",
            ".mypy_cache",
            ".pytest_cache",
            ".ruff_cache",
            "dist",
            "build",
        ]
    )
    ignore_extensions: list[str] = field(
        default_factory=lambda: [
            ".pyc", ".pyo", ".so", ".dylib", ".dll", ".exe", ".bin",
            ".pt", ".pth", ".onnx", ".ckpt", ".safetensors", ".h5",
            ".npy", ".npz", ".png", ".jpg", ".jpeg", ".gif", ".webp",
            ".mp4", ".avi", ".mov", ".mkv", ".zip", ".tar", ".gz",
            ".bz2", ".xz", ".pdf", ".db", ".sqlite", ".sqlite3",
        ]
    )
    ignore_files: list[str] = field(default_factory=list)
    training_upgrade_seconds: int = 45
    notify_min_seconds: int = 15
    gui_poll_interval: float = 0.5
    gui_snapshot_delay: float = 1.5
    gui_clip_prompt_delay: float = 3.0
    ui_host: str = "127.0.0.1"
    ui_port: int = 8420


def find_loris_root(start_dir: Path | None = None) -> Path | None:
    """Walk upward from start_dir (default cwd) to locate a directory containing .loris/."""
    cur = (start_dir or Path.cwd()).resolve()
    for candidate in [cur, *cur.parents]:
        if (candidate / LORIS_DIR_NAME).is_dir():
            return candidate
    return None


def get_loris_dir(root: Path) -> Path:
    """Return the .loris directory path for a project root."""
    return root / LORIS_DIR_NAME


def load_config(root: Path) -> LorisConfig:
    """Load .loris/config.toml if present, otherwise return defaults."""
    cfg_path = get_loris_dir(root) / "config.toml"
    if not cfg_path.is_file():
        return LorisConfig()
    with cfg_path.open("rb") as f:
        raw = tomllib.load(f)
    defaults = LorisConfig()
    return LorisConfig(
        max_file_size_mb=int(raw.get("max_file_size_mb", defaults.max_file_size_mb)),
        ignore_dirs=list(raw.get("ignore_dirs", defaults.ignore_dirs)),
        ignore_files=list(raw.get("ignore_files", defaults.ignore_files)),
        ignore_extensions=list(raw.get("ignore_extensions", defaults.ignore_extensions)),
        training_upgrade_seconds=int(
            raw.get("training_upgrade_seconds", defaults.training_upgrade_seconds)
        ),
        notify_min_seconds=int(raw.get("notify_min_seconds", defaults.notify_min_seconds)),
        gui_poll_interval=float(raw.get("gui_poll_interval", defaults.gui_poll_interval)),
        gui_snapshot_delay=float(raw.get("gui_snapshot_delay", defaults.gui_snapshot_delay)),
        gui_clip_prompt_delay=float(
            raw.get("gui_clip_prompt_delay", defaults.gui_clip_prompt_delay)
        ),
        ui_host=str(raw.get("ui_host", defaults.ui_host)),
        ui_port=int(raw.get("ui_port", defaults.ui_port)),
    )


def write_default_config(root: Path, overwrite: bool = False) -> Path:
    """Write default config.toml inside .loris/."""
    cfg_path = get_loris_dir(root) / "config.toml"
    if overwrite or not cfg_path.exists():
        cfg_path.write_text(DEFAULT_CONFIG_TOML, encoding="utf-8")
    return cfg_path
