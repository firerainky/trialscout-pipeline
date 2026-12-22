"""Candidate-level retry support for completed TrialScout batches."""

from __future__ import annotations

import json
import shlex
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from .discovery import TrialScoutRunError, default_trialscout_directory
from .export import export_trialscout_payload
from .models import make_storage_key

ProcessRunner = Callable[..., subprocess.CompletedProcess[str]]


@dataclass(frozen=True)
class DetectionRetryResult:
    batch_directory: Path
    report_path: Path
    log_path: Path
    backup_directory: Path | None
    failed_before: int
    retried: int
    recovered: int
    failed_after: int
    imported_workspaces: int


def _render_log(
    command: Sequence[str], completed: subprocess.CompletedProcess[str]
) -> str:
    rendered = " ".join(shlex.quote(part) for part in command)
    return (
        f"COMMAND\n{rendered}\n\n"
        f"EXIT CODE\n{completed.returncode}\n\n"
        f"STDOUT\n{completed.stdout or ''}\n\n"
        f"STDERR\n{completed.stderr or ''}\n"
    )


def _workspace_root_for_batch(batch_directory: Path) -> Path:
    if batch_directory.parent.name != "_batch":
        raise ValueError(
            "cannot infer workspace root; batch directory must be inside _batch/"
        )
    return batch_directory.parent.parent


def retry_trialscout_detections(
    batch_directory: Path,
    *,
    trialscout_directory: Path | None = None,
    workspace_root: Path | None = None,
    node_executable: str = "node",
    attempts: int = 3,
    timeout_seconds: int = 180,
    concurrency: int = 3,
    run_process: ProcessRunner = subprocess.run,
) -> DetectionRetryResult:
    """Retry only failed publication-result classifications in a batch."""

    if attempts < 1:
        raise ValueError("attempts must be at least 1")
    if timeout_seconds < 1:
        raise ValueError("timeout_seconds must be at least 1")
    if concurrency < 1:
        raise ValueError("concurrency must be at least 1")
    node_executable = node_executable.strip()
    if not node_executable:
        raise ValueError("node executable cannot be blank")

    batch = batch_directory.resolve()
    if not batch.is_dir():
        raise ValueError(f"batch directory does not exist: {batch}")
    tool_directory = (trialscout_directory or default_trialscout_directory()).resolve()
    runner = tool_directory / "src" / "runner" / "retry-detections.js"
    if not runner.is_file():
        raise ValueError(f"TrialScout retry runner does not exist: {runner}")

    command = [
        node_executable,
        str(runner),
        "--batch",
        str(batch),
        "--attempts",
        str(attempts),
        "--timeout",
        str(timeout_seconds),
        "--concurrency",
        str(concurrency),
    ]
    completed = run_process(
        command,
        cwd=tool_directory,
        capture_output=True,
        text=True,
        check=False,
    )
    log_path = batch / "retry-detections.log"
    log_path.write_text(_render_log(command, completed), encoding="utf-8")
    if completed.returncode != 0:
        raise TrialScoutRunError(
            f"TrialScout detection retry failed with exit code "
            f"{completed.returncode}; see {log_path}"
        )

    report_path = batch / "retry_report.json"
    if not report_path.is_file():
        raise TrialScoutRunError(
            f"TrialScout retry did not produce a report; see {log_path}"
        )
    report = json.loads(report_path.read_text(encoding="utf-8"))

    root = (
        workspace_root.resolve()
        if workspace_root is not None
        else _workspace_root_for_batch(batch)
    )
    imported = 0
    for payload_path in sorted((batch / "json").glob("*.json")):
        if payload_path.name.endswith("_error.json"):
            continue
        payload = json.loads(payload_path.read_text(encoding="utf-8"))
        trial_id = str(payload.get("trial_id") or "").strip()
        if not trial_id or not isinstance(payload.get("detectionResults"), list):
            continue
        export_trialscout_payload(payload_path, root / make_storage_key(trial_id))
        imported += 1

    backup_value = report.get("backupDir")
    return DetectionRetryResult(
        batch_directory=batch,
        report_path=report_path,
        log_path=log_path,
        backup_directory=Path(backup_value) if backup_value else None,
        failed_before=int(report.get("failedBefore", 0)),
        retried=int(report.get("retried", 0)),
        recovered=int(report.get("recovered", 0)),
        failed_after=int(report.get("failedAfter", 0)),
        imported_workspaces=imported,
    )
