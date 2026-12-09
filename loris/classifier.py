"""Heuristic phase classifier with dynamic runtime upgrade."""

from __future__ import annotations

import re
import shlex

BUILD_SETUP_TOKENS = {"pip", "pip3", "conda", "mamba", "make", "cmake", "ninja"}
QUICK_CHECK_FLAGS = {"--eval", "--test", "--val", "--check", "--verify"}
QUICK_CHECK_WORDS_RE = re.compile(
    r"\b(?:eval|test|val|infer|inference|check|verify|pytest)\b",
    re.IGNORECASE,
)
TRAINING_WORDS_RE = re.compile(r"\b(?:train|training|fit)\b", re.IGNORECASE)

PROGRESS_LOG_RE = re.compile(
    r"\b(?:epoch|step|iter(?:ation)?)\s*[:=#/\[]?\s*\d+",
    re.IGNORECASE,
)


def classify_command(command: str) -> str:
    """Classify a command pre-run into TRAINING, QUICK_CHECK, BUILD_SETUP, or SCRIPT."""
    try:
        tokens = shlex.split(command)
    except ValueError:
        tokens = command.split()

    lowered = [t.lower() for t in tokens]

    for tok in lowered:
        base = tok.rsplit("/", 1)[-1]
        if base in BUILD_SETUP_TOKENS:
            return "BUILD_SETUP"

    if any(tok in QUICK_CHECK_FLAGS for tok in lowered):
        return "QUICK_CHECK"

    non_flag_tokens = [tok for tok in lowered if not tok.startswith("-")]
    for tok in non_flag_tokens:
        base = tok.rsplit("/", 1)[-1]
        if TRAINING_WORDS_RE.search(base):
            return "TRAINING"

    for tok in non_flag_tokens:
        base = tok.rsplit("/", 1)[-1]
        if QUICK_CHECK_WORDS_RE.search(base):
            return "QUICK_CHECK"

    return "SCRIPT"


def should_upgrade_to_training(
    current_class: str,
    elapsed_sec: float,
    log_text: str,
    checkpoint_detected: bool,
    threshold_sec: int = 45,
) -> bool:
    """Return True if a SCRIPT or QUICK_CHECK run should upgrade to TRAINING."""
    if current_class not in ("SCRIPT", "QUICK_CHECK"):
        return False
    if checkpoint_detected:
        return True
    if elapsed_sec > threshold_sec:
        return True
    matches = PROGRESS_LOG_RE.findall(log_text)
    if len(matches) >= 2:
        return True
    return False
