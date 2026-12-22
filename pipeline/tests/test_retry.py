import json
import subprocess
from collections.abc import Sequence
from pathlib import Path

import pytest

from trial_pipeline.retry import retry_trialscout_detections

FIXTURE = Path(__file__).parent / "fixtures" / "trialscout_live_payload.json"


def test_retry_runs_candidate_runner_and_reimports_workspaces(tmp_path: Path) -> None:
    workspace_root = tmp_path / "workspaces"
    batch = workspace_root / "_batch" / "formal-run"
    json_dir = batch / "json"
    json_dir.mkdir(parents=True)
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    payload["rowIndex"] = 0
    payload["trial_id"] = "ChiCTR-ONC-99000001"
    payload["detectionResults"] = [
        {
            "publicationId": "pmid:99000001",
            "pmid": "99000001",
            "publicationDate": "2017-08-03",
            "sources": ["pubmed_gpt_v2_live_cached"],
            "publication": {
                "title": payload["publications"][0]["title"],
                "doi": payload["publications"][0]["doi"],
            },
            "result": None,
            "hasResults": False,
            "success": False,
            "error": "timeout",
        }
    ]
    (json_dir / "ChiCTR-ONC-99000001.json").write_text(
        json.dumps(payload), encoding="utf-8"
    )

    tool = tmp_path / "tool"
    runner = tool / "src" / "runner" / "retry-detections.js"
    runner.parent.mkdir(parents=True)
    runner.write_text("// fake retry runner\n", encoding="utf-8")
    calls: list[Sequence[str]] = []

    def fake_run(args: Sequence[str], **_: object) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        (batch / "retry_report.json").write_text(
            json.dumps(
                {
                    "failedBefore": 1,
                    "retried": 1,
                    "recovered": 1,
                    "failedAfter": 0,
                    "backupDir": str(batch / "retry-backups" / "one"),
                }
            ),
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(
            args, 0, stdout="fake private data", stderr="fake provider key"
        )

    result = retry_trialscout_detections(
        batch,
        trialscout_directory=tool,
        attempts=4,
        timeout_seconds=240,
        concurrency=2,
        run_process=fake_run,
    )

    assert result.log_path.read_text() == "EXIT CODE\n0\n"
    command = calls[0]
    assert command[command.index("--attempts") + 1] == "4"
    assert command[command.index("--timeout") + 1] == "240"
    assert command[command.index("--concurrency") + 1] == "2"
    assert result.recovered == 1
    assert result.failed_after == 0
    assert result.imported_workspaces == 1
    assert (
        workspace_root
        / "chictr-onc-99000001"
        / "trials"
        / "chictr-onc-99000001"
        / "registration.json"
    ).is_file()


def test_retry_rejects_invalid_limits(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="attempts"):
        retry_trialscout_detections(tmp_path, attempts=0)
