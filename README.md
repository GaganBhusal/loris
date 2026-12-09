# Loris — Project Notebook and Task Logger

Loris (`lrs`) records what changed, what you ran, and what happened. Wrap a command with `lrs run` to save its code diff, terminal output, and metrics. Everything stays in your project's `.loris/` directory.

## Install

On Linux, install Python 3.11+ and Git. From the Loris checkout, run:

```bash
pip install -e .
```

## Try it in a clean folder

Create a tiny script, then initialize Loris. Initialization saves a baseline so the next run can show what changed.

```bash
mkdir loris-demo
cd loris-demo
printf 'print("loss: 0.72")\n' > demo.py
lrs init
lrs run python demo.py
```

Change the script and run it again:

```bash
printf 'print("loss: 0.41")\n' > demo.py
lrs run python demo.py
lrs status
lrs diff 2
```

`lrs status` shows two runs with different loss values. `lrs diff 2` shows the change to `demo.py` before the second run.

## Command reference

Run these commands from an initialized project unless noted otherwise. Loris calls each recorded run a **phase**. Phase `0` is the baseline, and the first command you run is phase `1`.

### `lrs init [path]`

Set up tracking once per project. Loris creates `.loris/`, adds it to `.gitignore`, and saves a baseline snapshot. Pass a path to initialize another folder.

```bash
lrs init
lrs init ~/projects/vision-demo
```

### `lrs run <command>`

Put `lrs run` before a command you already use. Loris records the workspace changes before launch, streams the terminal output, and saves metrics such as `loss: 0.41` when they appear in the output. Use `--loris-env` to select an existing Conda environment.

```bash
lrs run python demo.py
lrs run --loris-env ml python train.py --epochs 10
```

### `lrs status`

List recent phases with their phase numbers, status, duration, and metrics. Use `--limit` to change how many appear.

```bash
lrs status
lrs status --limit 5
```

### `lrs diff [phase]`

Show the code changes Loris captured before a run. Omit the number to show the latest phase. Use **Compare** in the UI to compare two chosen phases.

```bash
lrs diff
lrs diff 2
```

### `lrs bundle`

Export run summaries, diffs, metrics, and log excerpts into a Markdown file in `.loris/bundles/`. Use `--phases` to select a range or a comma-separated list.

```bash
lrs bundle --phases 1..2
lrs bundle --phases 1,3,5
```

### `lrs record [phase]`

Record a screen clip and attach it to a phase. Without a phase number, Loris picks an active run or the latest recorded run. Press Enter to stop. Recording requires `ffmpeg` on X11 or `wf-recorder` on supported Wayland desktops.

```bash
lrs record
lrs record 2
```

### `lrs ui`

Start the Companion UI and leave the terminal running. By default, open [http://127.0.0.1:8420](http://127.0.0.1:8420). For phone access, use `--lan` and open `http://<computer-wifi-ip>:8420` on the same Wi-Fi. If you choose another port, use it in the URL.

```bash
lrs ui
lrs ui --lan
lrs ui --port 9000
```

### `lrs version`

Print the installed Loris version. You can run this from any folder.

```bash
lrs version
```

## Companion UI

- **Run** starts a command from the browser. Open **Run options** to choose a Conda environment or switch between **Queue** (one run at a time) and **Parallel**.
- **Timeline** lists your runs. Expand one to filter its terminal log, open its **Code diff**, record a clip, or run the same command again.
- **Compare** shows the metrics, command flags, and code differences for two selected phases.
- **Export** writes a Markdown bundle to `.loris/bundles/` on the computer running Loris.

**Timeline**

![Updated Loris Timeline with Run options open, terminal output visible, and Code diff collapsed](docs/images/companion-timeline.png)

**Compare**

![Loris comparison view showing two phases, metric changes, command flags, and code diffs](docs/images/compare.png)

## Exclude files from snapshots

Loris follows `.gitignore` when taking snapshots. To exclude additional files just from Loris, edit the `ignore_files` line in `.loris/config.toml`.

```toml
ignore_files = [".env", "config/local.toml"]
```
