"""Run the Node.js TrialScout CLI and import its durable output."""

from __future__ import annotations

import csv
import io
import json
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from urllib.parse import quote

from .export import ExportResult, export_trialscout_payload
from .models import make_storage_key


class ProcessRunner(Protocol):
    def __call__(
        self,
        args: Sequence[str],
        *,
        cwd: Path,
        capture_output: bool,
        text: bool,
        check: bool,
    ) -> subprocess.CompletedProcess[str]: ...


class TrialScoutRunError(RuntimeError):
    pass


@dataclass(frozen=True)
class TrialScoutRunResult:
    source_path: Path
    log_path: Path
    export: ExportResult
    publications_csv_path: Path | None = None


@dataclass(frozen=True)
class BatchTrialResult:
    trial_id: str
    workspace: Path
    source_path: Path | None
    export: ExportResult | None
    error: str | None = None

    @property
    def imported(self) -> bool:
        return self.export is not None


@dataclass(frozen=True)
class TrialScoutBatchRunResult:
    run_directory: Path
    input_path: Path
    log_path: Path
    progress_path: Path
    trials: tuple[BatchTrialResult, ...]
    publications_csv_path: Path | None = None

    @property
    def imported_count(self) -> int:
        return sum(trial.imported for trial in self.trials)

    @property
    def failed_count(self) -> int:
        return len(self.trials) - self.imported_count


def default_trialscout_directory() -> Path:
    return Path(__file__).resolve().parents[3] / "tool"


def _write_text_atomic(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(content, encoding="utf-8")
    temporary.replace(path)


def _render_input_csv(trial_id: str) -> str:
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(["trial_id"])
    writer.writerow([trial_id])
    return stream.getvalue()


def _read_batch_trial_ids(path: Path) -> tuple[str, ...]:
    try:
        with path.resolve().open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            normalized_fields = {
                field.strip().casefold(): field for field in (reader.fieldnames or ())
            }
            accepted = (
                "registry id(s)",
                "registry id",
                "nct_id",
                "nctid",
                "trial_id",
                "trialid",
            )
            identifier_field = next(
                (
                    normalized_fields[name]
                    for name in accepted
                    if name in normalized_fields
                ),
                None,
            )
            if identifier_field is None:
                raise ValueError(
                    "batch CSV requires Registry ID(s), registry ID, nct_id, or trial_id"
                )
            trial_ids = tuple(
                str(row.get(identifier_field) or "").strip() for row in reader
            )
    except OSError as exc:
        raise ValueError(f"could not read batch CSV: {path}") from exc

    if not trial_ids:
        raise ValueError("batch CSV must contain at least one trial")
    if any(not trial_id for trial_id in trial_ids):
        raise ValueError("batch CSV contains a blank trial_id")
    if any("\n" in trial_id or "\r" in trial_id for trial_id in trial_ids):
        raise ValueError("batch trial_id values must be single-line identifiers")

    normalized = tuple(trial_id.casefold() for trial_id in trial_ids)
    if len(normalized) != len(set(normalized)):
        raise ValueError("batch CSV contains duplicate trial_id values")

    workspace_keys = tuple(make_storage_key(trial_id) for trial_id in trial_ids)
    if len(workspace_keys) != len(set(workspace_keys)):
        raise ValueError("batch trial IDs produce duplicate workspace keys")
    return trial_ids


def _payload_filename(trial_id: str) -> str:
    # Match JavaScript encodeURIComponent, which TrialScout uses for its files.
    encoded = quote(trial_id, safe="-_.!~*'()")
    return f"{encoded}.json"


def _stage_batch_input(source: Path, destination: Path) -> None:
    try:
        content = source.resolve().read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ValueError(f"could not read batch CSV: {source}") from exc
    if destination.exists():
        if destination.read_text(encoding="utf-8") != content:
            raise FileExistsError(
                f"batch name already has different input: {destination}"
            )
        return
    _write_text_atomic(destination, content)


def _error_from_payload(path: Path) -> str:
    if not path.is_file():
        return "TrialScout produced neither a success nor an error payload"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return f"TrialScout failed; see {path}"
    error = payload.get("error") if isinstance(payload, dict) else None
    return str(error).strip() if error else f"TrialScout failed; see {path}"


def _render_log(
    command: Sequence[str],
    completed: subprocess.CompletedProcess[str],
) -> str:
    rendered_command = " ".join(command)
    return (
        f"COMMAND\n{rendered_command}\n\n"
        f"EXIT CODE\n{completed.returncode}\n\n"
        f"STDOUT\n{completed.stdout or ''}\n\n"
        f"STDERR\n{completed.stderr or ''}\n"
    )


def run_trialscout_discovery(
    trial_id: str,
    workspace: Path,
    *,
    trialscout_directory: Path | None = None,
    node_executable: str = "node",
    retry_errors: bool = False,
    user_corpus: Path | None = None,
    user_corpus_top_k: int = 5,
    run_process: ProcessRunner = subprocess.run,
) -> TrialScoutRunResult:
    """Run one TrialScout live lookup and normalize the resulting payload."""

    trial_id = trial_id.strip()
    if not trial_id or "\n" in trial_id or "\r" in trial_id:
        raise ValueError("trial_id must be a non-empty single-line identifier")
    node_executable = node_executable.strip()
    if not node_executable:
        raise ValueError("node executable cannot be blank")
    if user_corpus_top_k < 1:
        raise ValueError("user_corpus_top_k must be at least 1")

    tool_directory = (trialscout_directory or default_trialscout_directory()).resolve()
    runner_path = tool_directory / "src" / "runner" / "live.js"
    if not runner_path.is_file():
        raise ValueError(f"TrialScout live runner does not exist: {runner_path}")

    resolved_workspace = workspace.resolve()
    run_directory = (
        resolved_workspace / "imports" / "trialscout" / make_storage_key(trial_id)
    )
    input_path = run_directory / "input.csv"
    output_csv = run_directory / "results.csv"
    publications_csv = run_directory / "trial_publications.csv"
    progress_path = run_directory / "progress.json"
    json_directory = run_directory / "json"
    log_path = run_directory / "trialscout.log"
    source_path = json_directory / _payload_filename(trial_id)

    _write_text_atomic(input_path, _render_input_csv(trial_id))
    command = [
        node_executable,
        str(runner_path),
        "--input",
        str(input_path),
        "--registration-source",
        "registry",
        "--trial-id",
        trial_id,
        "--limit",
        "1",
        "--output-csv",
        str(output_csv),
        "--publications-csv",
        str(publications_csv),
        "--json-dir",
        str(json_directory),
        "--progress",
        str(progress_path),
    ]
    if retry_errors:
        command.append("--retry-errors")
    if user_corpus is not None:
        resolved_corpus = user_corpus.resolve()
        if not resolved_corpus.exists():
            raise ValueError(f"user corpus does not exist: {resolved_corpus}")
        command.extend(
            [
                "--user-corpus",
                str(resolved_corpus),
                "--user-corpus-top-k",
                str(user_corpus_top_k),
            ]
        )

    completed = run_process(
        command,
        cwd=tool_directory,
        capture_output=True,
        text=True,
        check=False,
    )
    _write_text_atomic(log_path, _render_log(command, completed))
    if completed.returncode != 0:
        raise TrialScoutRunError(
            f"TrialScout failed with exit code {completed.returncode}; see {log_path}"
        )
    if not source_path.is_file():
        raise TrialScoutRunError(
            f"TrialScout completed without producing the expected payload; see {log_path}"
        )

    exported = export_trialscout_payload(source_path, resolved_workspace)
    return TrialScoutRunResult(
        source_path=source_path,
        log_path=log_path,
        export=exported,
        publications_csv_path=publications_csv,
    )


def run_trialscout_batch_discovery(
    input_csv: Path,
    workspace_root: Path,
    *,
    batch_name: str | None = None,
    trialscout_directory: Path | None = None,
    node_executable: str = "node",
    retry_errors: bool = False,
    user_corpus: Path | None = None,
    user_corpus_top_k: int = 5,
    registration_source: str = "registry",
    run_process: ProcessRunner = subprocess.run,
) -> TrialScoutBatchRunResult:
    """Run TrialScout once for a CSV and import each trial separately."""

    trial_ids = _read_batch_trial_ids(input_csv)
    node_executable = node_executable.strip()
    if not node_executable:
        raise ValueError("node executable cannot be blank")
    if user_corpus_top_k < 1:
        raise ValueError("user_corpus_top_k must be at least 1")
    if registration_source not in {"csv", "registry"}:
        raise ValueError("registration_source must be csv or registry")

    tool_directory = (trialscout_directory or default_trialscout_directory()).resolve()
    runner_path = tool_directory / "src" / "runner" / "live.js"
    if not runner_path.is_file():
        raise ValueError(f"TrialScout live runner does not exist: {runner_path}")

    name = batch_name.strip() if batch_name is not None else input_csv.stem
    if not name:
        raise ValueError("batch name cannot be blank")
    batch_key = make_storage_key(name)
    resolved_root = workspace_root.resolve()
    run_directory = resolved_root / "_batch" / batch_key
    staged_input = run_directory / "input.csv"
    output_csv = run_directory / "results.csv"
    publications_csv = run_directory / "trial_publications.csv"
    progress_path = run_directory / "progress.json"
    json_directory = run_directory / "json"
    log_path = run_directory / "trialscout.log"
    _stage_batch_input(input_csv, staged_input)

    command = [
        node_executable,
        str(runner_path),
        "--input",
        str(staged_input),
        "--registration-source",
        registration_source,
        "--output-csv",
        str(output_csv),
        "--publications-csv",
        str(publications_csv),
        "--json-dir",
        str(json_directory),
        "--progress",
        str(progress_path),
    ]
    if retry_errors:
        command.append("--retry-errors")
    if user_corpus is not None:
        resolved_corpus = user_corpus.resolve()
        if not resolved_corpus.exists():
            raise ValueError(f"user corpus does not exist: {resolved_corpus}")
        command.extend(
            [
                "--user-corpus",
                str(resolved_corpus),
                "--user-corpus-top-k",
                str(user_corpus_top_k),
            ]
        )

    completed = run_process(
        command,
        cwd=tool_directory,
        capture_output=True,
        text=True,
        check=False,
    )
    _write_text_atomic(log_path, _render_log(command, completed))
    if completed.returncode != 0:
        raise TrialScoutRunError(
            f"TrialScout batch failed with exit code {completed.returncode}; "
            f"see {log_path}"
        )

    trials: list[BatchTrialResult] = []
    for trial_id in trial_ids:
        workspace = resolved_root / make_storage_key(trial_id)
        source_path = json_directory / _payload_filename(trial_id)
        if not source_path.is_file():
            error_path = source_path.with_name(f"{source_path.stem}_error.json")
            trials.append(
                BatchTrialResult(
                    trial_id=trial_id,
                    workspace=workspace,
                    source_path=None,
                    export=None,
                    error=_error_from_payload(error_path),
                )
            )
            continue
        try:
            exported = export_trialscout_payload(source_path, workspace)
        except (OSError, TypeError, ValueError) as exc:
            trials.append(
                BatchTrialResult(
                    trial_id=trial_id,
                    workspace=workspace,
                    source_path=source_path,
                    export=None,
                    error=f"import failed: {exc}",
                )
            )
            continue
        trials.append(
            BatchTrialResult(
                trial_id=trial_id,
                workspace=workspace,
                source_path=source_path,
                export=exported,
            )
        )

    return TrialScoutBatchRunResult(
        run_directory=run_directory,
        input_path=staged_input,
        log_path=log_path,
        progress_path=progress_path,
        trials=tuple(trials),
        publications_csv_path=publications_csv,
    )
