"""Uncommitted workspace snapshot & unified patch generator."""

from __future__ import annotations

import difflib
import fcntl
import json
import os
import shutil
import subprocess
import tempfile
import threading
from contextlib import contextmanager
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath
from typing import Any, Iterator

from loris.config import LorisConfig

_DIFF_THREAD_LOCK = threading.Lock()


@contextmanager
def _snapshot_lock(loris_dir: Path) -> Iterator[None]:
    """Serialize snapshot reads/writes across threads and processes."""
    loris_dir.mkdir(parents=True, exist_ok=True)
    lock_file = loris_dir / ".diff.lock"
    with _DIFF_THREAD_LOCK:
        with lock_file.open("w", encoding="utf-8") as lf:
            fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lf.fileno(), fcntl.LOCK_UN)


def _is_binary(path: Path, ignore_extensions: set[str]) -> bool:
    if path.suffix.lower() in ignore_extensions:
        return True
    try:
        with path.open("rb") as f:
            chunk = f.read(8192)
        return b"\x00" in chunk
    except OSError:
        return True


def _git_ignored_paths(root: Path, paths: set[str], has_gitignore: bool) -> set[str]:
    if not paths:
        return set()
    git = shutil.which("git")
    if git is None:
        if has_gitignore or (root / ".git").exists():
            raise RuntimeError("Git is required to apply workspace ignore rules.")
        return set()

    command = [git, "-C", str(root)]
    inside_repo = subprocess.run(
        [*command, "rev-parse", "--is-inside-work-tree"], capture_output=True, check=False,
    ).stdout.strip() == b"true"
    if not inside_repo and not has_gitignore:
        return set()

    args = ["check-ignore", "--no-index", "-z", "--stdin"]
    data = b"".join(os.fsencode(path) + b"\0" for path in sorted(paths))
    if inside_repo:
        result = subprocess.run([*command, *args], input=data, capture_output=True)
    else:
        # Git applies nested .gitignore rules even in folders without a repository.
        with tempfile.TemporaryDirectory(prefix="loris-git-") as git_dir:
            subprocess.run([git, "init", "--bare", "--quiet", "--template=", git_dir], check=True)
            result = subprocess.run(
                [*command, f"--git-dir={git_dir}", f"--work-tree={root}", *args],
                input=data, capture_output=True,
            )
    if result.returncode not in (0, 1):
        raise RuntimeError(f"Could not apply Git ignore rules: {os.fsdecode(result.stderr).strip()}")
    return {os.fsdecode(path) for path in result.stdout.split(b"\0") if path}


def _ignored_paths(
    root: Path, paths: set[str], config: LorisConfig, has_gitignore: bool,
) -> set[str]:
    ignored_dirs = set(config.ignore_dirs) | {".git"}
    ignored_extensions = {extension.lower() for extension in config.ignore_extensions}
    ignored = set()
    for rel in paths:
        path = PurePosixPath(rel)
        if (
            any(part in ignored_dirs or part.startswith(".loris") for part in path.parts[:-1])
            # A directory from an older snapshot may now be a symlink.
            or any((root / parent).is_symlink() for parent in path.parents if parent.parts)
            or path.suffix.lower() in ignored_extensions
            or any(
                fnmatchcase(rel if "/" in pattern else path.name, pattern)
                for pattern in config.ignore_files
            )
        ):
            ignored.add(rel)

    return ignored | _git_ignored_paths(root, paths - ignored, has_gitignore)


def _collect_workspace_files(root: Path, config: LorisConfig) -> tuple[dict[str, Path], bool]:
    ignore_dirs = set(config.ignore_dirs) | {".git"}
    ignore_exts = {e.lower() for e in config.ignore_extensions}
    max_bytes = config.max_file_size_mb * 1024 * 1024
    files: dict[str, Path] = {}
    has_gitignore = False

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in ignore_dirs and not d.startswith(".loris"))
        cur = Path(dirpath)
        has_gitignore |= ".gitignore" in filenames
        for name in sorted(filenames):
            fp = cur / name
            if fp.is_symlink() or not fp.is_file():
                continue
            try:
                if fp.stat().st_size > max_bytes:
                    continue
            except OSError:
                continue
            if _is_binary(fp, ignore_exts):
                continue
            rel = fp.relative_to(root).as_posix()
            files[rel] = fp
    return files, has_gitignore


def _read_lines(path: Path) -> list[str]:
    try:
        return path.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
    except OSError:
        return []


def _write_snapshot_dir(
    snap_dir: Path,
    tmp_dir: Path,
    files: dict[str, Path],
) -> None:
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    tmp_dir.mkdir(parents=True, exist_ok=True)

    for rel, src in files.items():
        dst = tmp_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)

    manifest = {"file_count": len(files), "files": sorted(files.keys())}
    (tmp_dir / ".loris_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    if snap_dir.exists():
        shutil.rmtree(snap_dir)
    tmp_dir.rename(snap_dir)


def save_snapshot(
    root: Path,
    loris_dir: Path,
    config: LorisConfig,
    phase_num: int | None = 0,
) -> int:
    """Capture a workspace snapshot into .loris/snapshots/latest (and optional phase_XXX)."""
    with _snapshot_lock(loris_dir):
        candidates, has_gitignore = _collect_workspace_files(root, config)
        ignored = _ignored_paths(root, set(candidates), config, has_gitignore)
        files = {path: source for path, source in candidates.items() if path not in ignored}
        snap_dir = loris_dir / "snapshots" / "latest"
        tmp_dir = loris_dir / "snapshots" / "latest.tmp"
        _write_snapshot_dir(snap_dir, tmp_dir, files)

        if phase_num is not None:
            phase_snap = loris_dir / "snapshots" / f"phase_{phase_num:03d}"
            phase_tmp = loris_dir / "snapshots" / f"phase_{phase_num:03d}.tmp"
            _write_snapshot_dir(phase_snap, phase_tmp, files)

        return len(files)


def _list_snapshot_files(snap_dir: Path) -> dict[str, Path]:
    if not snap_dir.exists():
        return {}
    manifest_path = snap_dir / ".loris_manifest.json"
    if manifest_path.is_file():
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        return {rel: snap_dir / rel for rel in data.get("files", []) if (snap_dir / rel).is_file()}
    out: dict[str, Path] = {}
    for fp in snap_dir.rglob("*"):
        if fp.is_file() and fp.name != ".loris_manifest.json":
            out[fp.relative_to(snap_dir).as_posix()] = fp
    return out


def _diff_file_maps(
    old_files: dict[str, Path],
    new_files: dict[str, Path],
) -> tuple[str, dict[str, Any]]:
    all_rels = sorted(set(old_files) | set(new_files))
    patch_chunks: list[str] = []
    files_modified = 0
    files_added = 0
    files_deleted = 0
    insertions = 0
    deletions = 0
    changed_files: list[dict[str, Any]] = []

    for rel in all_rels:
        in_old = rel in old_files
        in_new = rel in new_files

        old_lines = _read_lines(old_files[rel]) if in_old else []
        new_lines = _read_lines(new_files[rel]) if in_new else []
        if in_old and in_new and old_lines == new_lines:
            continue

        fromfile = f"a/{rel}" if in_old else "/dev/null"
        tofile = f"b/{rel}" if in_new else "/dev/null"
        diff_lines = list(
            difflib.unified_diff(old_lines, new_lines, fromfile=fromfile, tofile=tofile, n=3)
        )
        if not diff_lines:
            continue

        file_ins = sum(1 for ln in diff_lines if ln.startswith("+") and not ln.startswith("+++"))
        file_del = sum(1 for ln in diff_lines if ln.startswith("-") and not ln.startswith("---"))
        insertions += file_ins
        deletions += file_del

        if not in_old and in_new:
            status = "added"
            files_added += 1
        elif in_old and not in_new:
            status = "deleted"
            files_deleted += 1
        else:
            status = "modified"
            files_modified += 1

        changed_files.append(
            {"path": rel, "status": status, "insertions": file_ins, "deletions": file_del}
        )
        patch_chunks.append("".join(diff_lines))

    stats = {
        "files_modified": files_modified,
        "files_added": files_added,
        "files_deleted": files_deleted,
        "insertions": insertions,
        "deletions": deletions,
        "changed_files": changed_files,
    }
    return "\n".join(patch_chunks), stats


def compute_diff_and_update_snapshot(
    root: Path,
    loris_dir: Path,
    phase_num: int,
    config: LorisConfig,
) -> tuple[str | None, dict[str, Any]]:
    """Diff current workspace against last snapshot, write patch, and refresh snapshot."""
    with _snapshot_lock(loris_dir):
        snap_dir = loris_dir / "snapshots" / "latest"
        old_files = _list_snapshot_files(snap_dir)
        candidates, has_gitignore = _collect_workspace_files(root, config)
        ignored = _ignored_paths(root, set(old_files) | set(candidates), config, has_gitignore)
        old_files = {path: source for path, source in old_files.items() if path not in ignored}
        new_files = {path: source for path, source in candidates.items() if path not in ignored}
        patch_text, stats = _diff_file_maps(old_files, new_files)

        patch_rel: str | None = None
        if patch_text:
            patch_rel = f"diffs/phase_{phase_num:03d}.patch"
            patch_path = loris_dir / patch_rel
            patch_path.parent.mkdir(parents=True, exist_ok=True)
            patch_path.write_text(patch_text, encoding="utf-8")

        _write_snapshot_dir(
            snap_dir,
            loris_dir / "snapshots" / "latest.tmp",
            new_files,
        )
        _write_snapshot_dir(
            loris_dir / "snapshots" / f"phase_{phase_num:03d}",
            loris_dir / "snapshots" / f"phase_{phase_num:03d}.tmp",
            new_files,
        )
        return patch_rel, stats


def compute_diff_between_phases(
    loris_dir: Path,
    phase_a: int,
    phase_b: int,
) -> tuple[str, dict[str, Any]]:
    """Compute unified diff between two saved phase snapshots."""
    snap_a = loris_dir / "snapshots" / f"phase_{phase_a:03d}"
    snap_b = loris_dir / "snapshots" / f"phase_{phase_b:03d}"
    if not snap_a.is_dir() or not snap_b.is_dir():
        return "", {
            "files_modified": 0,
            "files_added": 0,
            "files_deleted": 0,
            "insertions": 0,
            "deletions": 0,
            "changed_files": [],
        }
    return _diff_file_maps(_list_snapshot_files(snap_a), _list_snapshot_files(snap_b))
