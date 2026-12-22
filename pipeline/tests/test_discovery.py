import json
import subprocess
from collections.abc import Sequence
from pathlib import Path

import pytest

from trial_pipeline import cli
from trial_pipeline.discovery import (
    BatchTrialResult,
    TrialScoutBatchRunResult,
    TrialScoutRunError,
    TrialScoutRunResult,
    run_trialscout_batch_discovery,
    run_trialscout_discovery,
)
from trial_pipeline.export import ExportResult
from trial_pipeline.models import TrialPublicationReview

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "trialscout_live_payload.json"
TRIAL_ID = "ChiCTR-ONC-99000001"
SECOND_TRIAL_ID = "NCT00000001"


def _make_trialscout_directory(tmp_path: Path) -> Path:
    directory = tmp_path / "tool"
    runner = directory / "src" / "runner" / "live.js"
    runner.parent.mkdir(parents=True)
    runner.write_text("// fake runner\n", encoding="utf-8")
    return directory


def _payload_for(trial_id: str, pmid: str) -> str:
    payload = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    payload["trial"]["trialId"] = trial_id
    payload["trial"]["nctId"] = trial_id
    payload["trial"]["registryType"] = (
        "ctgov" if trial_id.startswith("NCT") else "chictr"
    )
    payload["trial"]["registryName"] = (
        "ClinicalTrials.gov" if trial_id.startswith("NCT") else "ChiCTR"
    )
    payload["publications"][0]["pmid"] = pmid
    return json.dumps(payload)


def test_discovery_runs_trialscout_and_imports_payload(tmp_path: Path) -> None:
    trialscout_directory = _make_trialscout_directory(tmp_path)
    calls: list[tuple[Sequence[str], Path]] = []

    def fake_run(
        args: Sequence[str],
        *,
        cwd: Path,
        capture_output: bool,
        text: bool,
        check: bool,
    ) -> subprocess.CompletedProcess[str]:
        assert capture_output is True
        assert text is True
        assert check is False
        calls.append((args, cwd))
        json_directory = Path(args[args.index("--json-dir") + 1])
        json_directory.mkdir(parents=True)
        (json_directory / f"{TRIAL_ID}.json").write_text(
            FIXTURE_PATH.read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(args, 0, stdout="completed", stderr="")

    workspace = tmp_path / "workspace"
    user_corpus = tmp_path / "user-corpus"
    user_corpus.mkdir()
    result = run_trialscout_discovery(
        TRIAL_ID,
        workspace,
        trialscout_directory=trialscout_directory,
        user_corpus=user_corpus,
        user_corpus_top_k=7,
        run_process=fake_run,
    )

    assert len(calls) == 1
    command, cwd = calls[0]
    assert cwd == trialscout_directory.resolve()
    assert command[0] == "node"
    assert command[command.index("--trial-id") + 1] == TRIAL_ID
    assert command[command.index("--registration-source") + 1] == "registry"
    assert command[command.index("--user-corpus") + 1] == str(user_corpus.resolve())
    assert command[command.index("--user-corpus-top-k") + 1] == "7"
    assert result.source_path.is_file()
    assert result.export.registration_path.is_file()
    assert len(result.export.publication_paths) == 1
    review = TrialPublicationReview.model_validate_json(
        result.export.review_paths[0].read_text(encoding="utf-8")
    )
    assert review.trial_id == TRIAL_ID
    assert "EXIT CODE\n0" in result.log_path.read_text(encoding="utf-8")


def test_discovery_preserves_failure_log(tmp_path: Path) -> None:
    trialscout_directory = _make_trialscout_directory(tmp_path)

    def fake_run(
        args: Sequence[str],
        **_: object,
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            args,
            2,
            stdout="X-API-KEY: fictional-test-key",
            stderr="Authorization: Bearer fictional-test-key",
        )

    workspace = tmp_path / "workspace"
    with pytest.raises(TrialScoutRunError, match="exit code 2"):
        run_trialscout_discovery(
            TRIAL_ID,
            workspace,
            trialscout_directory=trialscout_directory,
            run_process=fake_run,
        )

    run_directory = workspace / "imports" / "trialscout" / "chictr-onc-99000001"
    log = (run_directory / "trialscout.log").read_text(encoding="utf-8")
    assert log == "EXIT CODE\n2\n"
    assert not (workspace / "trials").exists()


def test_discover_cli_prints_created_artifacts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    workspace = tmp_path / "workspace"
    source = workspace / "imports" / "source.json"
    log = workspace / "imports" / "trialscout.log"
    registration = workspace / "trials" / "trial" / "registration.json"
    publication = workspace / "publications" / "paper" / "publication.json"
    review = workspace / "reviews" / "trial__paper" / "review.json"
    trial_publications = workspace / "imports" / "trial_publications.csv"

    def fake_discovery(
        trial_id: str,
        selected_workspace: Path,
        **options: object,
    ) -> TrialScoutRunResult:
        assert trial_id == "NCT99000003"
        assert selected_workspace == workspace
        assert options["node_executable"] == "custom-node"
        assert options["retry_errors"] is True
        return TrialScoutRunResult(
            source_path=source,
            log_path=log,
            export=ExportResult(
                registration_path=registration,
                publication_paths=(publication,),
                review_paths=(review,),
            ),
            publications_csv_path=trial_publications,
        )

    monkeypatch.setattr(cli, "run_trialscout_discovery", fake_discovery)

    exit_code = cli.main(
        [
            "discover",
            "NCT99000003",
            "--workspace",
            str(workspace),
            "--node",
            "custom-node",
            "--retry-errors",
        ]
    )

    assert exit_code == 0
    output = json.loads(capsys.readouterr().out)
    assert output == {
        "source": str(source),
        "log": str(log),
        "trial_publications_csv": str(trial_publications),
        "registration": str(registration),
        "publications": [str(publication)],
        "reviews": [str(review)],
    }


def test_batch_discovery_runs_once_and_creates_separate_workspaces(
    tmp_path: Path,
) -> None:
    trialscout_directory = _make_trialscout_directory(tmp_path)
    input_csv = tmp_path / "trials.csv"
    input_csv.write_text(
        f"trial_id\n{TRIAL_ID}\n{SECOND_TRIAL_ID}\n",
        encoding="utf-8",
    )
    calls: list[Sequence[str]] = []

    def fake_run(
        args: Sequence[str],
        **_: object,
    ) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        json_directory = Path(args[args.index("--json-dir") + 1])
        json_directory.mkdir(parents=True)
        (json_directory / f"{TRIAL_ID}.json").write_text(
            _payload_for(TRIAL_ID, "99000001"),
            encoding="utf-8",
        )
        (json_directory / f"{SECOND_TRIAL_ID}.json").write_text(
            _payload_for(SECOND_TRIAL_ID, "99000002"),
            encoding="utf-8",
        )
        progress_path = Path(args[args.index("--progress") + 1])
        progress_path.write_text('{"rows": {}}', encoding="utf-8")
        return subprocess.CompletedProcess(args, 0, stdout="completed", stderr="")

    workspace_root = tmp_path / "batch-workspaces"
    result = run_trialscout_batch_discovery(
        input_csv,
        workspace_root,
        trialscout_directory=trialscout_directory,
        registration_source="csv",
        run_process=fake_run,
    )

    assert len(calls) == 1
    assert "--trial-id" not in calls[0]
    assert "--limit" not in calls[0]
    assert calls[0][calls[0].index("--registration-source") + 1] == "csv"
    assert result.imported_count == 2
    assert result.failed_count == 0
    assert [trial.trial_id for trial in result.trials] == [
        TRIAL_ID,
        SECOND_TRIAL_ID,
    ]
    assert result.trials[0].workspace.name == "chictr-onc-99000001"
    assert result.trials[1].workspace.name == "nct00000001"
    assert all(trial.export is not None for trial in result.trials)
    assert result.input_path.read_text(encoding="utf-8") == (
        f"trial_id\n{TRIAL_ID}\n{SECOND_TRIAL_ID}\n"
    )


def test_batch_discovery_accepts_registry_id_column(tmp_path: Path) -> None:
    trialscout_directory = _make_trialscout_directory(tmp_path)
    input_csv = tmp_path / "trials.csv"
    input_csv.write_text(
        f"Trial ID,Registry ID(s),Title\ninternal-1,{TRIAL_ID},Example\n",
        encoding="utf-8",
    )

    def fake_run(args: Sequence[str], **_: object) -> subprocess.CompletedProcess[str]:
        json_directory = Path(args[args.index("--json-dir") + 1])
        json_directory.mkdir(parents=True)
        (json_directory / f"{TRIAL_ID}.json").write_text(
            _payload_for(TRIAL_ID, "99000001"), encoding="utf-8"
        )
        return subprocess.CompletedProcess(args, 0, stdout="completed", stderr="")

    result = run_trialscout_batch_discovery(
        input_csv,
        tmp_path / "workspaces",
        trialscout_directory=trialscout_directory,
        registration_source="csv",
        run_process=fake_run,
    )

    assert [trial.trial_id for trial in result.trials] == [TRIAL_ID]


def test_batch_discovery_reports_row_failure_and_can_request_retry(
    tmp_path: Path,
) -> None:
    trialscout_directory = _make_trialscout_directory(tmp_path)
    input_csv = tmp_path / "trials.csv"
    input_csv.write_text(
        f"trial_id\n{TRIAL_ID}\n{SECOND_TRIAL_ID}\n",
        encoding="utf-8",
    )

    def fake_run(
        args: Sequence[str],
        **_: object,
    ) -> subprocess.CompletedProcess[str]:
        assert "--retry-errors" in args
        json_directory = Path(args[args.index("--json-dir") + 1])
        json_directory.mkdir(parents=True)
        (json_directory / f"{TRIAL_ID}.json").write_text(
            _payload_for(TRIAL_ID, "99000001"),
            encoding="utf-8",
        )
        (json_directory / f"{SECOND_TRIAL_ID}_error.json").write_text(
            json.dumps({"trial_id": SECOND_TRIAL_ID, "error": "registry unavailable"}),
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(args, 0, stdout="partial", stderr="")

    result = run_trialscout_batch_discovery(
        input_csv,
        tmp_path / "batch-workspaces",
        trialscout_directory=trialscout_directory,
        retry_errors=True,
        run_process=fake_run,
    )

    assert result.imported_count == 1
    assert result.failed_count == 1
    assert result.trials[1].imported is False
    assert result.trials[1].error == "registry unavailable"


def test_batch_discovery_rejects_duplicate_trial_ids(tmp_path: Path) -> None:
    input_csv = tmp_path / "duplicates.csv"
    input_csv.write_text(
        f"trial_id\n{TRIAL_ID}\n{TRIAL_ID.lower()}\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="duplicate trial_id"):
        run_trialscout_batch_discovery(input_csv, tmp_path / "workspaces")


def test_batch_discovery_refuses_changed_input_for_existing_batch(
    tmp_path: Path,
) -> None:
    trialscout_directory = _make_trialscout_directory(tmp_path)
    input_csv = tmp_path / "trials.csv"
    input_csv.write_text(f"trial_id\n{TRIAL_ID}\n", encoding="utf-8")

    def fake_run(
        args: Sequence[str],
        **_: object,
    ) -> subprocess.CompletedProcess[str]:
        json_directory = Path(args[args.index("--json-dir") + 1])
        json_directory.mkdir(parents=True, exist_ok=True)
        (json_directory / f"{TRIAL_ID}.json").write_text(
            _payload_for(TRIAL_ID, "99000001"),
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(args, 0, stdout="completed", stderr="")

    workspace_root = tmp_path / "workspaces"
    run_trialscout_batch_discovery(
        input_csv,
        workspace_root,
        batch_name="pilot",
        trialscout_directory=trialscout_directory,
        run_process=fake_run,
    )
    input_csv.write_text(f"trial_id\n{SECOND_TRIAL_ID}\n", encoding="utf-8")

    with pytest.raises(FileExistsError, match="different input"):
        run_trialscout_batch_discovery(
            input_csv,
            workspace_root,
            batch_name="pilot",
            trialscout_directory=trialscout_directory,
            run_process=fake_run,
        )


def test_discover_batch_cli_reports_partial_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    workspace_root = tmp_path / "workspaces"
    imported_workspace = workspace_root / "chictr-onc-99000001"
    registration = imported_workspace / "trials" / "trial" / "registration.json"
    imported = BatchTrialResult(
        trial_id=TRIAL_ID,
        workspace=imported_workspace,
        source_path=tmp_path / f"{TRIAL_ID}.json",
        export=ExportResult(
            registration_path=registration,
            publication_paths=(),
            review_paths=(),
        ),
    )
    failed = BatchTrialResult(
        trial_id=SECOND_TRIAL_ID,
        workspace=workspace_root / "nct00000001",
        source_path=None,
        export=None,
        error="registry unavailable",
    )
    batch_result = TrialScoutBatchRunResult(
        run_directory=workspace_root / "_batch" / "pilot",
        input_path=workspace_root / "_batch" / "pilot" / "input.csv",
        log_path=workspace_root / "_batch" / "pilot" / "trialscout.log",
        progress_path=workspace_root / "_batch" / "pilot" / "progress.json",
        trials=(imported, failed),
    )
    monkeypatch.setattr(
        cli,
        "run_trialscout_batch_discovery",
        lambda *_args, **_kwargs: batch_result,
    )

    exit_code = cli.main(
        [
            "discover-batch",
            "--input",
            str(tmp_path / "trials.csv"),
            "--workspace-root",
            str(workspace_root),
        ]
    )

    assert exit_code == 1
    output = json.loads(capsys.readouterr().out)
    assert output["summary"] == {"trials": 2, "imported": 1, "failed": 1}
    assert output["trials"][0]["status"] == "IMPORTED"
    assert output["trials"][1]["status"] == "FAILED"
    assert output["trials"][1]["error"] == "registry unavailable"
