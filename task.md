# Project Specification: `loris` (`lrs`) — Local-First Visual Lab Notebook & Task Companion

## 1. Overview & Core Philosophy
Build **`loris`** (with **`lrs`** registered as its primary short CLI command), a local-first, zero-code-change project tracker and live task companion built for iterative coding, machine learning experiments, and robotics/simulation workflows on **Ubuntu 24.04 LTS (GNOME / Wayland)** with **Miniconda**, **pip** and **`zsh`**.

Unlike traditional ML trackers (`Weights & Biases`, `MLflow`) that require invasive SDK imports inside user scripts, `loris` watches passively around any initialized project directory. It captures development as a timeline of **Causal Phases**:
1. **What Changed:** Uncommitted file and config diffs since the previous phase.
2. **What Ran:** Exact command, active Conda environment, Git state, and auto-detected run mode (`TRAINING`, `QUICK_CHECK`, `BUILD_SETUP`, or `SCRIPT`).
3. **What Resulted:** Live-streamed terminal logs, parsed metrics/errors, and **PID-locked GUI window captures** (automatic snapshots + permission-based video clips).

### Strict Engineering Constraints
- **Zero External Paid API Calls:** Never integrate external LLM API keys or background cloud telemetry. All tracking, diffing, metric extraction, and UI rendering must run 100% locally and deterministically.
- **Agent-Native Reporting (Antigravity + Gemini Hydrogen Ready):** Instead of calling an external API, `loris` compiles clean, token-efficient Markdown/JSON context bundles inside `.loris/bundles/` so the user can generate reports directly inside Antigravity using their existing Google AI Pro / Gemini Hydrogen subscription.
- **Offline-First Web UI:** Do not rely on external CDNs (no external Tailwind, FontAwesome, or Google Fonts links) so the Companion UI loads instantly even without internet access.

---

## 2. Target Tech Stack & Repository Structure

- **Language:** Python 3.11+
- **Packaging (`pyproject.toml`):** Register both `loris = "loris.cli:app"` and `lrs = "loris.cli:app"` under `[project.scripts]` so `lrs` is globally available in any terminal immediately after `pip install -e .`.
- **CLI Framework:** `typer` + `rich`
- **Process & PTY Engine:** `ptyprocess` (or stdlib `pty` + `asyncio`) to preserve interactive prompts, ANSI colors, and `tqdm` progress bars while streaming output live
- **Database & Storage:** `sqlite3` (WAL mode) for phase indexing + flat files inside `<project>/.loris/`
- **Backend & Live Stream:** `FastAPI` + `Uvicorn` + native `WebSockets`
- **Frontend Companion UI:** Clean, responsive single-page HTML/CSS/Vanilla JS dark-mode interface (designed to snap cleanly to a `380px–500px` desktop sidebar or expand full-screen), featuring a minimal inline SVG "loris nocturnal eyes" brand mark in the header.

### Repository Layout
```text
loris/
├── pyproject.toml
├── README.md
└── loris/
    ├── __init__.py
    ├── cli.py                 # CLI commands: init, run, ui, diff, status, bundle
    ├── config.py              # Default settings & per-project .loris/config.toml parser
    ├── storage.py             # SQLite schema, phase CRUD, phases.json & timeline.md sync
    ├── differ.py              # Uncommitted workspace snapshot & unified patch generator
    ├── runner.py              # PTY execution engine, Conda resolver, queue/parallel manager
    ├── classifier.py          # Heuristic phase classifier (TRAINING vs QUICK_CHECK vs SCRIPT)
    ├── parser.py              # Deterministic regex extractor for metrics, epochs, & tracebacks
    ├── gui_watcher.py         # PID-tree window detector, Wayland/X11 screenshot & clip recorder
    ├── notifier.py            # Ubuntu desktop notifications via notify-send
    ├── bundler.py             # Compact context pack & Antigravity report prompt generator
    ├── server.py              # FastAPI REST + WebSocket server & GUI recording approval endpoint
    └── web/
        ├── index.html         # Companion Sidebar UI
        ├── styles.css         # Sleek dark-mode responsive CSS (sidebar & wide modes)
        └── app.js             # WebSocket live log viewer, phase cards, diff modal, media player
```

---

## 3. Detailed Functional Specifications

### A. Workspace Initialization (`lrs init` / `loris init`)
When `lrs init` is executed inside any folder:
1. Create `.loris/` with subdirectories: `diffs/`, `logs/`, `media/`, `bundles/`, plus `loris.db`, `phases.json`, `timeline.md`, and `config.toml`.
2. Automatically append `.loris/` to the project's `.gitignore` (if `.gitignore` exists, avoid duplicate entries) so tracking artifacts never clutter Git commits.
3. Capture **Phase 0 (`BASELINE`)**: snapshot all non-ignored text/code/config files (ignoring binary files, `.git/`, `__pycache__/`, `.loris/`, and files larger than `5 MB` by default, configurable in `config.toml`).
4. Print a clean confirmation message showing the `lrs` quick-start commands (`lrs run`, `lrs ui`, `lrs status`, `lrs bundle`).

### B. Causal Phase Execution (`lrs run <command>`)
Whenever a user runs `lrs run python train.py --epochs 50` (or launches a task from the Companion UI):
1. **Pre-Run Diff Engine (`differ.py`):**
   - Compare the current workspace files against the state saved at the end of the previous phase.
   - Generate a unified patch saved to `.loris/diffs/phase_XXX.patch` and compute structured stats (`files_modified`, `files_added`, `files_deleted`, `insertions`, `deletions`).
2. **Environment & Context Capture:**
   - Record active Conda environment (`CONDA_DEFAULT_ENV` or UI-selected env), Python executable path, working directory, current Git branch & short commit hash (if inside a Git repo), and quick GPU status via `nvidia-smi --query-gpu=name,memory.used,memory.total --format=csv,noheader` (fail gracefully if no NVIDIA GPU).
3. **Smart Phase Auto-Classification (`classifier.py`):**
   - Automatically tag each phase as `TRAINING`, `QUICK_CHECK`, `BUILD_SETUP`, or `SCRIPT`:
     - **Pre-run heuristics:** Commands containing `--eval`, `--test`, `--val`, `infer`, `check`, `verify`, `pytest` start as `QUICK_CHECK`; `pip`, `conda`, `make`, `cmake` start as `BUILD_SETUP`; `train`, `fit` start as `TRAINING`.
     - **Dynamic runtime upgrade:** If a run initially tagged `SCRIPT` or `QUICK_CHECK` runs longer than `45 seconds` OR emits repeating `epoch` / `step` / `iter` progress logs OR writes `.pt`/`.pth`/`.onnx`/`.ckpt` checkpoint files, automatically upgrade its tag to `TRAINING`.
4. **Live PTY Execution & Metric Extraction (`runner.py` & `parser.py`):**
   - Run the command inside a pseudo-terminal (`ptyprocess`) so terminal output renders identically in the user's shell *and* broadcasts live chunks over WebSockets to the Companion UI.
   - Save raw output to `.loris/logs/phase_XXX.log`.
   - Extract key terminal signals into structured JSON (`metrics`: e.g., `loss`, `val_loss`, `accuracy`, `psnr`, `bleu`, `reward`, `fps`; `error_summary`: last exception/traceback block if `exit_code != 0`).
   - Update `.loris/phases.json` and append a human-readable entry to `.loris/timeline.md`.
5. **Desktop Notifications (`notifier.py`):**
   - Send a non-intrusive Ubuntu desktop notification via `notify-send` if:
     - Any run exits with `exit_code != 0` (immediate alert with error snippet), OR
     - A run lasting longer than `15 seconds` completes successfully.

### C. PID-Locked GUI Window Detection, Auto-Snapshot & Clip Recording (`gui_watcher.py`)
When a running script spawns a visual window (e.g., Matplotlib, OpenCV `cv2.imshow`, MuJoCo/Genesis viewer, PyQt/Tkinter GUI):
1. **Process-Tree Isolation:** Track the root command PID and all descendant child PIDs (`psutil`). Never capture unrelated windows (like the user's browser or editor).
2. **Window Detection (Wayland + XWayland Compatible):**
   - Poll active windows matching the tracked PIDs (via `wmctrl -lp` / `xprop` for XWayland windows and GNOME Shell / Wayland window inspection fallbacks).
3. **Auto-Snapshot:**
   - ~1.5 seconds after a matching GUI window appears (allowing initial frame render), capture a PNG screenshot to `.loris/media/phase_XXX_snap.png` using `gnome-screenshot -w` / `import` / `grim` (falling back gracefully if headless or restricted by Wayland compositor permissions).
4. **Permission-Based Clip Recording:**
   - If the GUI window remains open for more than `3 seconds`, emit a `gui_clip_prompt` WebSocket event to the Companion UI (and a subtle terminal notice): *"GUI window detected for Phase #X — Record clip?"*
   - Only if the user clicks **Record Clip** in the UI (or approves via CLI prompt), record the window/screen region using `wf-recorder` (Wayland) or `ffmpeg -f x11grab` (X11) until the window closes or the user clicks **Stop**, saving `.loris/media/phase_XXX_clip.mp4`.

### D. Live Companion Sidebar Web UI (`lrs ui`)
Starts the local `FastAPI` server (default `http://127.0.0.1:8420`, with `--lan` flag to bind `0.0.0.0:8420` for phone monitoring over Wi-Fi):
1. **Task Launcher & Queue Controls:**
   - Command input box + Conda environment dropdown (auto-populated by parsing `conda info --envs`).
   - Toggle between **Queue Mode** (sequential execution, safe for heavy installs/training) and **Parallel Mode** (concurrent execution).
2. **Causal Timeline Feed (Collapsible Phase Cards):**
   - Each card displays: Phase `#`, auto-classification badge (`TRAINING`, `QUICK_CHECK`, `BUILD_SETUP`, `SCRIPT`), status badge (`QUEUED`, `RUNNING`, `DONE`, `FAILED`), live ticking stopwatch, Conda env pill, and changed-file summary (`+2 modified, +18/-4 lines`).
   - Expandable card drawer containing:
     - Live/saved ANSI-clean terminal log viewer with search filter
     - Inline code diff viewer (`phase_XXX.patch`)
     - Attached GUI screenshot preview & inline HTML5 `<video>` player for recorded clips
     - **1-Click Re-Run** button (re-executes that exact command in its original Conda env)
3. **Side-by-Side Phase Diff View:**
   - Dropdown selectors to compare any two phases (`Phase A` vs `Phase B`) side-by-side: command & flag diffs, code changes between those phases, extracted metric deltas, and GUI snapshots next to each other.

### E. Antigravity & Gemini Hydrogen Report Bundler (`lrs bundle`)
Provide both a CLI command (`lrs bundle --phases 1..8`) and a **"Prepare Antigravity Bundle"** button in the UI:
1. Compile selected phases into `.loris/bundles/bundle_<timestamp>.md`:
   - Strip noisy progress-bar carriage returns (`\r`) while preserving exact code diffs, commands, Conda/Git metadata, extracted metrics, final log tails, error tracebacks, and relative paths to `.loris/media/` screenshots/clips.
2. Generate `.loris/ANTIGRAVITY_REPORT_PROMPT.md` containing a pre-written prompt template instructing Gemini Hydrogen (or Gemini Pro) inside Antigravity to read the bundle and attached media to produce a structured engineering progress report, experiment comparison table, or LaTeX summary—requiring **zero external API keys**.

---

## 4. Implementation & Verification Plan

Build the project cleanly in this order and verify each step before finishing:
1. **Core Package & Storage:** Create `pyproject.toml` (with both `loris` and `lrs` entry points), `storage.py`, `config.py`, and `differ.py`. Install in editable mode (`pip install -e .`).
2. **Runner, Classifier & Parser:** Implement `runner.py` (PTY streaming + Conda activation), `classifier.py`, `parser.py`, and `notifier.py`.
3. **GUI Watcher:** Implement `gui_watcher.py` with safe fallbacks for Wayland/XWayland and headless environments.
4. **FastAPI Backend & Companion UI:** Implement `server.py` and the offline responsive frontend (`index.html`, `styles.css`, `app.js`).
5. **Report Bundler:** Implement `bundler.py` and `.loris/ANTIGRAVITY_REPORT_PROMPT.md` generation.
6. **End-to-End Verification:** Create a temporary test directory `/tmp/loris_test`, run `lrs init`, modify a dummy Python script, run a quick check (`lrs run python test.py --check`), modify the script again, run a simulated training script emitting loss metrics, verify `phases.json`, `timeline.md`, `diffs/`, `lrs bundle`, and confirm the FastAPI server responds cleanly on `http://127.0.0.1:8420`. Clean up `/tmp/loris_test` once verified.