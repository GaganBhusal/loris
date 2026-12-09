"""Deterministic regex extractor for metrics, ANSI cleaning, and tracebacks."""

from __future__ import annotations

import re

ANSI_ESCAPE_RE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")

METRIC_PATTERNS: dict[str, re.Pattern[str]] = {
    "loss": re.compile(r"(?<![a-zA-Z0-9_])loss\s*[:=]\s*([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)", re.I),
    "val_loss": re.compile(r"(?<![a-zA-Z0-9_])val[_ ]loss\s*[:=]\s*([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)", re.I),
    "train_loss": re.compile(r"(?<![a-zA-Z0-9_])train[_ ]loss\s*[:=]\s*([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)", re.I),
    "accuracy": re.compile(r"(?<![a-zA-Z0-9_])(?:accuracy|acc)\s*[:=]\s*([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)", re.I),
    "val_acc": re.compile(r"(?<![a-zA-Z0-9_])val[_ ](?:accuracy|acc)\s*[:=]\s*([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)", re.I),
    "psnr": re.compile(r"(?<![a-zA-Z0-9_])psnr\s*[:=]\s*([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)", re.I),
    "ssim": re.compile(r"(?<![a-zA-Z0-9_])ssim\s*[:=]\s*([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)", re.I),
    "bleu": re.compile(r"(?<![a-zA-Z0-9_])bleu\s*[:=]\s*([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)", re.I),
    "reward": re.compile(r"(?<![a-zA-Z0-9_])reward\s*[:=]\s*([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)", re.I),
    "fps": re.compile(r"(?<![a-zA-Z0-9_])fps\s*[:=]\s*([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)", re.I),
    "lr": re.compile(r"(?<![a-zA-Z0-9_])lr\s*[:=]\s*([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)", re.I),
    "epoch": re.compile(r"(?<![a-zA-Z0-9_])epoch\s*[:=]\s*(\d+)", re.I),
    "step": re.compile(r"(?<![a-zA-Z0-9_])step\s*[:=]\s*(\d+)", re.I),
}


def strip_ansi(text: str) -> str:
    """Remove ANSI escape sequences."""
    return ANSI_ESCAPE_RE.sub("", text)


def clean_log_text(text: str) -> str:
    """Strip ANSI codes and collapse carriage-return progress bar updates."""
    text = strip_ansi(text)
    out_lines: list[str] = []
    for raw_line in text.split("\n"):
        if "\r" in raw_line:
            parts = [p for p in raw_line.split("\r") if p]
            out_lines.append(parts[-1] if parts else "")
        else:
            out_lines.append(raw_line)
    return "\n".join(out_lines)


def extract_metrics(log_text: str) -> dict[str, float]:
    """Extract the latest value of known metrics from terminal logs."""
    cleaned = clean_log_text(log_text)
    metrics: dict[str, float] = {}
    for name, pattern in METRIC_PATTERNS.items():
        matches = pattern.findall(cleaned)
        if matches:
            try:
                val = float(matches[-1])
                metrics[name] = int(val) if name in ("epoch", "step") and val.is_integer() else round(val, 6)
            except ValueError:
                continue
    return metrics


def extract_error_summary(log_text: str, exit_code: int | None) -> str | None:
    """Extract the last Python traceback or trailing error lines if exit_code != 0."""
    if exit_code is None or exit_code == 0:
        return None
    cleaned = clean_log_text(log_text).strip()
    if not cleaned:
        return f"Process exited with code {exit_code}"

    marker = "Traceback (most recent call last):"
    idx = cleaned.rfind(marker)
    if idx != -1:
        tb_lines = cleaned[idx:].splitlines()
        return "\n".join(tb_lines[:40])

    non_empty = [ln for ln in cleaned.splitlines() if ln.strip()]
    return "\n".join(non_empty[-15:]) if non_empty else f"Process exited with code {exit_code}"
