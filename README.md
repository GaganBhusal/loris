# `loris` (`lrs`) — Local-First Visual Lab Notebook & Task Companion

`loris` passively tracks iterative coding, ML experiments, and robotics/simulation workflows around any initialized directory—without requiring invasive SDK imports in your scripts.

- **Zero External APIs or CDNs:** Runs 100% locally with SQLite (WAL), FastAPI, WebSockets, and an offline dark-mode Companion UI.
- **Causal Phases:** Captures what changed (unified code diffs), what ran (exact command, Conda env, Git state, GPU info, auto-classification), and what resulted (live PTY logs, extracted metrics/tracebacks, and on-demand video clips).

---

## Installation

Loris is tested on Linux and requires Python 3.11 or newer. Conda is optional. Install `ffmpeg` for X11 recording or `wf-recorder` on a compatible Wayland compositor if you want to capture clips.

```bash
pip install -e .
```

Both `loris` and `lrs` are registered as CLI entry points. Install Git to apply `.gitignore` rules when capturing snapshots, including in projects without a Git repository.

### Using Across Multiple Conda Environments

If you install `loris` in your `base` Conda environment and want `lrs` available in other environments (e.g. `rl_robot`), symlink the binaries into `~/.local/bin/`:

```bash
ln -sf "$(which lrs)" ~/.local/bin/lrs
ln -sf "$(which loris)" ~/.local/bin/loris
```

`lrs run` inherits your currently active Conda environment (`CONDA_DEFAULT_ENV` / `PATH`), or you can target any environment explicitly with `--loris-env`.

---

## CLI Commands

### `lrs init [PATH]`
Initialize `.loris/` inside `PATH` (defaults to current working directory), append `.loris/` to `.gitignore`, write `.loris/config.toml`, and capture **Phase 0 (`BASELINE`)**.

```bash
lrs init
lrs init /path/to/project
```

### `lrs run [--loris-env ENV] <COMMAND...>`
Run any command inside a live PTY, streaming output to your terminal (and to `lrs ui` if running) while recording pre-run diffs, runtime context, metrics, and tracebacks.

- `--loris-env TEXT`: Override the Conda environment for this run. An unknown environment stops the run with an error.
- Automatically classifies runs as `TRAINING`, `QUICK_CHECK`, `BUILD_SETUP`, or `SCRIPT` (and upgrades long/checkpoint/epoch runs to `TRAINING`).
- Sends Ubuntu desktop notifications via `notify-send` on failures or successful runs longer than `notify_min_seconds` (default `15s`).

```bash
lrs run python train.py --epochs 50
lrs run --loris-env rl_robot python -m scripts.train_ball_manipulation -e g1_ball_catch_v8
```

### `lrs record [PHASE_NUM]`
Record screen video on demand (`ffmpeg` `x11grab` on X11, `wf-recorder` on Wayland) and attach `.loris/media/phase_XXX_clip.mp4` to a phase.

- `PHASE_NUM` *(optional)*: Target phase number. Defaults to the currently `RUNNING` phase, or the latest non-baseline phase.
- Press `Enter` or `Ctrl+C` to stop recording and save the clip.

```bash
lrs record        # attaches to active/latest phase
lrs record 3      # attaches to Phase #3
```

### `lrs ui [--lan] [--port PORT]`
Launch the local FastAPI + WebSocket **Companion Web UI** (default `http://127.0.0.1:8420`).

- `--lan`: Bind `0.0.0.0` so you can monitor and control runs from another device on your Wi-Fi.
- `-p`, `--port INTEGER`: Override port (default `8420`).

```bash
lrs ui
lrs ui --lan --port 8420
```

To open the Companion UI on your phone, connect it to the same Wi-Fi as the computer running Loris. In your phone's browser, enter `http://<computer-LAN-IP>:8420` using that computer's Wi-Fi IP address. If you set a different port, use it in the URL.

### `lrs status [--limit N]`
Display the causal phase timeline table in the terminal (phase `#`, class, status, duration, Conda env, diff stats, extracted metrics, and command).

- `-n`, `--limit INTEGER`: Number of recent phases to show (default `15`).

```bash
lrs status
lrs status -n 30
```

### `lrs diff [PHASE_NUM]`
Print the syntax-highlighted unified code diff captured before a phase.

- `PHASE_NUM` *(optional)*: Phase to inspect (defaults to the latest phase).

```bash
lrs diff
lrs diff 4
```

### `lrs bundle [--phases SPEC]`
Compile selected phases into a compact Markdown context pack (`.loris/bundles/bundle_<timestamp>.md`) and generate `.loris/ANTIGRAVITY_REPORT_PROMPT.md` for zero-key report generation in Antigravity with Gemini Hydrogen / Gemini Pro.

- `-p`, `--phases TEXT`: Phase range or comma-separated list (e.g. `1..8`, `1-5`, `1,3,5`). Defaults to all non-baseline phases.

```bash
lrs bundle
lrs bundle --phases 1..8
```

### `lrs version`
Print the installed `loris` version.

```bash
lrs version
```

---

## Companion Web UI (`lrs ui`)

The screenshots below use a demo training project.

![Loris timeline showing run status, metrics, terminal output, and a code diff](docs/images/timeline.png)

![Loris phase comparison showing metric changes, command flags, and code diffs](docs/images/compare.png)

- **Task Launcher:** Run commands directly from the browser, select any detected Conda environment, and toggle between **Queue Mode** (sequential) and **Parallel Mode** (concurrent).
- **On-Demand Recording:** Click **Record** in the top bar (or **Record Clip** inside any phase card) while watching an eval/simulation window, and **Stop** to attach the MP4 clip to the phase.
- **Collapsible Phase Cards:** Live ANSI-clean terminal logs with search filter, inline colorized diffs, inline HTML5 `<video>` playback, and **1-Click Re-Run**.
- **Compare Phases Tab:** Side-by-side comparison of any two phases (`Phase A` vs `Phase B`), including command/flag diffs, code diffs between those two phase snapshots, and metric deltas.
- **Bundle Button:** One-click generation of `.loris/bundles/bundle_<timestamp>.md` and `.loris/ANTIGRAVITY_REPORT_PROMPT.md`.

---

## Project Directory Layout (`.loris/`)

```text
.loris/
├── config.toml                   # Project settings (size limits, ignore lists, UI port, thresholds)
├── loris.db                      # SQLite database (WAL mode)
├── phases.json                   # Machine-readable phase timeline
├── timeline.md                   # Human-readable Markdown timeline
├── ANTIGRAVITY_REPORT_PROMPT.md  # Pre-filled Antigravity report prompt
├── diffs/                        # Unified patches (phase_XXX.patch)
├── logs/                         # Raw PTY terminal logs (phase_XXX.log)
├── media/                        # Recorded MP4 clips (phase_XXX_clip.mp4)
├── bundles/                      # Compiled report bundles (bundle_<timestamp>.md)
└── snapshots/                    # Per-phase workspace snapshots (latest, phase_XXX)
```

---

## Configuration (`.loris/config.toml`)

```toml
max_file_size_mb = 5
ignore_dirs = [".git", "__pycache__", ".loris", "node_modules", ".venv", "venv", ".mypy_cache", ".pytest_cache", ".ruff_cache", "dist", "build"]
ignore_files = []
ignore_extensions = [".pyc", ".pyo", ".so", ".dylib", ".dll", ".exe", ".bin", ".pt", ".pth", ".onnx", ".ckpt", ".safetensors", ".h5", ".npy", ".npz", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".mp4", ".avi", ".mov", ".mkv", ".zip", ".tar", ".gz", ".bz2", ".xz", ".pdf", ".db", ".sqlite", ".sqlite3"]
training_upgrade_seconds = 45
notify_min_seconds = 15
ui_host = "127.0.0.1"
ui_port = 8420
```

Use `ignore_files` for Loris-only exclusions such as `[".env", "config/local.toml"]`. Patterns containing a slash match project-relative paths. Other patterns match filenames at any depth. Git ignore patterns also apply to snapshots, including matching files that Git already tracks.
