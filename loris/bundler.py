"""Compact context pack & Antigravity/Gemini Hydrogen report prompt generator."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from loris.config import get_loris_dir
from loris.parser import clean_log_text
from loris.storage import LorisStorage


def parse_phase_range(spec: str | None, all_phases: list[dict[str, Any]]) -> list[int]:
    """Parse phase range like '1..8' or '1,3,5' or None (all non-baseline)."""
    available = [p["phase_num"] for p in all_phases]
    if not spec:
        return [n for n in available if n > 0] or available

    selected: list[int] = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if ".." in part:
            start_s, end_s = part.split("..", 1)
            start = int(start_s)
            end = int(end_s)
            selected.extend(n for n in available if start <= n <= end)
        elif "-" in part and not part.startswith("-"):
            start_s, end_s = part.split("-", 1)
            start = int(start_s)
            end = int(end_s)
            selected.extend(n for n in available if start <= n <= end)
        else:
            num = int(part)
            if num in available:
                selected.append(num)
    seen: set[int] = set()
    return [n for n in selected if not (n in seen or seen.add(n))]


def create_bundle(root: Path, phases_spec: str | None = None) -> tuple[Path, Path]:
    """Compile selected phases into .loris/bundles/bundle_<ts>.md and ANTIGRAVITY_REPORT_PROMPT.md."""
    storage = LorisStorage(root)
    all_phases = storage.list_phases()
    selected_nums = parse_phase_range(phases_spec, all_phases)
    phase_map = {p["phase_num"]: p for p in all_phases}
    loris_dir = get_loris_dir(root)

    bundles_dir = loris_dir / "bundles"
    bundles_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    bundle_path = bundles_dir / f"bundle_{ts}.md"

    lines: list[str] = [
        f"# Loris Experiment & Task Bundle — `{root.name}`",
        "",
        f"- **Project Root:** `{root}`",
        f"- **Generated:** `{datetime.now().isoformat(timespec='seconds')}`",
        f"- **Phases Included:** `{', '.join(str(n) for n in selected_nums) or 'none'}`",
        "",
        "---",
        "",
    ]

    media_refs: list[str] = []

    for num in selected_nums:
        p = phase_map.get(num)
        if not p:
            continue
        dur = f"{p['duration_sec']:.2f}s" if p["duration_sec"] is not None else "—"
        lines.append(f"## Phase #{num} — `{p['classification']}` ({p['status']})")
        lines.append("")
        lines.append(f"- **Command:** `{p['command']}`")
        lines.append(f"- **Conda Env:** `{p.get('conda_env') or 'system'}` | **Python:** `{p.get('python_path') or '—'}`")
        if p.get("git_branch"):
            lines.append(f"- **Git:** `{p['git_branch']}` @ `{p.get('git_commit') or '?'}`")
        if p.get("gpu_info"):
            lines.append(f"- **GPU:** `{p['gpu_info']}`")
        lines.append(f"- **Started:** `{p['started_at']}` | **Duration:** `{dur}` | **Exit Code:** `{p.get('exit_code')}`")

        metrics = p.get("metrics") or {}
        if metrics:
            lines.append(f"- **Extracted Metrics:** {', '.join(f'`{k}={v}`' for k, v in metrics.items())}")

        if p.get("snapshot_path"):
            rel_snap = f".loris/{p['snapshot_path']}"
            media_refs.append(rel_snap)
            lines.append(f"- **GUI Snapshot:** `{rel_snap}`")
        if p.get("clip_path"):
            rel_clip = f".loris/{p['clip_path']}"
            media_refs.append(rel_clip)
            lines.append(f"- **GUI Clip:** `{rel_clip}`")

        diff_rel = p.get("diff_patch")
        if diff_rel and (loris_dir / diff_rel).is_file():
            diff_text = (loris_dir / diff_rel).read_text(encoding="utf-8", errors="replace").strip()
            if diff_text:
                diff_lines = diff_text.splitlines()
                if len(diff_lines) > 250:
                    diff_text = "\n".join(diff_lines[:250]) + "\n... [diff truncated]"
                lines.extend(["", "### Code Diff", "```diff", diff_text, "```"])

        if p.get("error_summary"):
            lines.extend(["", "### Error / Traceback", "```text", p["error_summary"], "```"])

        log_rel = p.get("log_path")
        if log_rel and (loris_dir / log_rel).is_file():
            raw_log = (loris_dir / log_rel).read_text(encoding="utf-8", errors="replace")
            cleaned = clean_log_text(raw_log).strip()
            if cleaned:
                tail_lines = cleaned.splitlines()[-80:]
                lines.extend(["", "### Log Tail", "```text", "\n".join(tail_lines), "```"])

        lines.extend(["", "---", ""])

    bundle_path.write_text("\n".join(lines), encoding="utf-8")

    prompt_path = loris_dir / "ANTIGRAVITY_REPORT_PROMPT.md"
    rel_bundle = bundle_path.relative_to(root).as_posix()
    media_block = "\n".join(f"- `{m}`" for m in media_refs) if media_refs else "- *(none captured)*"
    prompt_content = f"""# Antigravity Report Generation Prompt

Use this prompt inside **Antigravity** (with Gemini Hydrogen / Gemini Pro — zero external API keys required) to turn your local `loris` bundle into a polished report.

---

## Copy-Paste Prompt

> Read `@[{rel_bundle}]` and inspect any attached media files listed below:
> {media_block}
>
> Produce a clear, structured engineering & experiment report covering:
> 1. **Executive Summary:** What changed, what was tested/trained, and final outcome.
> 2. **Phase-by-Phase Progression:** Table comparing each phase's code changes, command, Conda environment, duration, and extracted metrics (`loss`, `accuracy`, `psnr`, `fps`, etc.).
> 3. **Key Findings & Failures:** Root causes of any failed runs and how subsequent code diffs resolved them.
> 4. **Visual Observations:** Summarize what is visible in any attached `.loris/media/` snapshots.
> 5. **Next Recommended Actions:** Concrete next experiments or code fixes.
"""
    prompt_path.write_text(prompt_content, encoding="utf-8")
    return bundle_path, prompt_path
