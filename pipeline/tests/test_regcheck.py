import io
import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Self
from urllib.error import HTTPError

from reportlab.pdfgen.canvas import Canvas
import pytest

from trial_pipeline.export import export_trialscout_payload
from trial_pipeline.fulltext import import_publication_pdf
from trial_pipeline.models import (
    COMPARISON_DIMENSIONS,
    LinkDecision,
    PublicationRelationship,
    TrialPublicationComparison,
)
from trial_pipeline.providers.regcheck import (
    RegCheckClient,
    RegCheckConfig,
    RegCheckError,
)
from trial_pipeline.regcheck import (
    REGCHECK_DIMENSIONS,
    ReconciliationState,
    collect_regcheck_comparison,
    prepare_regcheck_comparison,
    reconcile_regcheck_submissions,
    submit_regcheck_comparison,
)
from trial_pipeline.review import record_review_decision

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "trialscout_live_payload.json"
RUBRIC_PATH = Path(__file__).parents[1] / "src/trial_pipeline/data/rubric-example.csv"
REVIEW_KEY = "chictr-onc-99000001__pmid-99000001"
TASK_ID = "00000000-0000-0000-0000-000000000001"


class FakeResponse:
    def __init__(self, payload: object) -> None:
        self.payload = json.dumps(payload).encode()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def read(self) -> bytes:
        return self.payload


def make_workspace(path: Path) -> Path:
    export_trialscout_payload(FIXTURE_PATH, path)
    record_review_decision(
        path,
        REVIEW_KEY,
        decision=LinkDecision.CONFIRMED,
        relationship=PublicationRelationship.PRIMARY_RESULTS,
        reviewer="Reviewer",
        reviewed_at=datetime(2026, 10, 3, tzinfo=UTC),
        evidence_summary="Trial ID and study characteristics agree.",
    )
    source = path / "paper.pdf"
    document = Canvas(str(source))
    for text in ("Methods, outcomes, results, and adverse events",):
        for index, line in enumerate(text.splitlines()):
            document.drawString(72, 720 - 14 * index, line)
        document.showPage()
    document.save()
    import_publication_pdf(path, "pmid-99000001", source)
    return path


class FakeRegCheck:
    def __init__(
        self,
        *,
        fail_submission: bool = False,
        fail_preflight: bool = False,
        config: RegCheckConfig | None = None,
    ) -> None:
        self.config = config or RegCheckConfig(base_url="http://localhost")
        self.fail_submission = fail_submission
        self.fail_preflight = fail_preflight
        self.submissions = 0

    def submit_comparison(
        self,
        *,
        preregistration: Path,
        paper: Path,
        dimensions: list[dict[str, str]],
        preregistration_filename: str | None = None,
        paper_filename: str | None = None,
    ) -> dict[str, Any]:
        assert preregistration.is_file()
        assert paper.is_file()
        assert len(dimensions) == 6
        assert preregistration_filename == f"{REVIEW_KEY}.txt"
        assert paper_filename == f"{REVIEW_KEY}.pdf"
        self.submissions += 1
        if self.fail_submission:
            raise RegCheckError("connection failed")
        return {"task_id": TASK_ID}

    def validate_submission(self, *, preregistration: Path, paper: Path) -> None:
        assert preregistration.is_file()
        assert paper.is_file()
        if self.fail_preflight:
            raise ValueError("paper failed local preflight")

    def get_status(self, task_id: str) -> dict[str, Any]:
        assert task_id == TASK_ID
        return {"task_id": task_id, "state": "SUCCESS"}

    def get_report(self, task_id: str) -> dict[str, Any]:
        return {
            "task_id": task_id,
            "state": "SUCCESS",
            "result": {
                "cost": {"total_usd": 0.01},
                "items": [
                    {
                        "dimension": name,
                        "registration_content_quotes": (
                            "[PREREG_0001, relevance_score=0.9] Task completion"
                        ),
                        "paper_content_quotes": (
                            "[PAPER_0001, relevance_score=0.9] "
                            "outcomes, results, and adverse events"
                        ),
                        "deviation_judgement": "no",
                        "deviation_information": "The sources are consistent.",
                    }
                    for name in REGCHECK_DIMENSIONS
                ],
            },
        }


def test_prepare_writes_registration_rubric_and_hash_manifest(tmp_path: Path) -> None:
    make_workspace(tmp_path)

    prepared = prepare_regcheck_comparison(tmp_path, REVIEW_KEY, RUBRIC_PATH)

    registration = prepared.registration_path.read_text(encoding="utf-8")
    manifest = json.loads(prepared.manifest_path.read_text(encoding="utf-8"))
    assert "Task completion" in registration
    assert "no missing registration details were inferred" in registration
    assert len(manifest["dimensions"]) == 6
    assert len(manifest["registration_sha256"]) == 64
    assert len(manifest["paper_sha256"]) == 64


def test_submit_is_idempotent_after_task_id_is_saved(tmp_path: Path) -> None:
    make_workspace(tmp_path)
    prepare_regcheck_comparison(tmp_path, REVIEW_KEY, RUBRIC_PATH)
    client = FakeRegCheck()

    first = submit_regcheck_comparison(tmp_path, REVIEW_KEY, client)
    second = submit_regcheck_comparison(tmp_path, REVIEW_KEY, client)

    assert first.task_id == TASK_ID
    assert first.reused is False
    assert second.reused is True
    assert client.submissions == 1
    assert (first.submission_path.parent / "submission-intent.json").is_file()


def test_uncertain_submission_blocks_automatic_retry(tmp_path: Path) -> None:
    make_workspace(tmp_path)
    prepared = prepare_regcheck_comparison(tmp_path, REVIEW_KEY, RUBRIC_PATH)
    client = FakeRegCheck(fail_submission=True)

    with pytest.raises(RegCheckError, match="connection failed"):
        submit_regcheck_comparison(tmp_path, REVIEW_KEY, client)
    assert (prepared.directory / "submission-uncertain.json").is_file()

    with pytest.raises(ValueError, match="outcome is uncertain"):
        submit_regcheck_comparison(tmp_path, REVIEW_KEY, client)
    assert client.submissions == 1


def test_prepare_does_not_replace_inputs_after_submission(tmp_path: Path) -> None:
    make_workspace(tmp_path)
    prepared = prepare_regcheck_comparison(tmp_path, REVIEW_KEY, RUBRIC_PATH)
    submit_regcheck_comparison(tmp_path, REVIEW_KEY, FakeRegCheck())
    original = prepared.registration_path.read_text(encoding="utf-8")
    changed_rubric = tmp_path / "changed.csv"
    changed_rubric.write_text(
        RUBRIC_PATH.read_text(encoding="utf-8").replace(
            "stated primary endpoints",
            "changed primary outcome constructs",
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="refusing to replace prepared"):
        prepare_regcheck_comparison(tmp_path, REVIEW_KEY, changed_rubric)
    assert prepared.registration_path.read_text(encoding="utf-8") == original


def test_local_preflight_failure_does_not_create_uncertain_submission(
    tmp_path: Path,
) -> None:
    make_workspace(tmp_path)
    prepared = prepare_regcheck_comparison(tmp_path, REVIEW_KEY, RUBRIC_PATH)

    with pytest.raises(ValueError, match="local preflight"):
        submit_regcheck_comparison(
            tmp_path,
            REVIEW_KEY,
            FakeRegCheck(fail_preflight=True),
        )

    assert not (prepared.directory / "submission-intent.json").exists()
    assert not (prepared.directory / "submission-uncertain.json").exists()


def test_reconcile_absent_remote_task_authorizes_explicit_retry(
    tmp_path: Path,
) -> None:
    workspace_root = tmp_path / "batch"
    workspace = make_workspace(workspace_root / "case")
    prepared = prepare_regcheck_comparison(workspace, REVIEW_KEY, RUBRIC_PATH)
    with pytest.raises(RegCheckError):
        submit_regcheck_comparison(
            workspace,
            REVIEW_KEY,
            FakeRegCheck(fail_submission=True),
        )
    uncertain = json.loads(
        (prepared.directory / "submission-uncertain.json").read_text(encoding="utf-8")
    )
    snapshot_at = datetime.fromisoformat(uncertain["recorded_at"]) + timedelta(
        minutes=6
    )
    snapshot = tmp_path / "account.json"
    snapshot.write_text('{"reports": []}\n', encoding="utf-8")

    preview = reconcile_regcheck_submissions(
        workspace_root,
        snapshot,
        snapshot_at=snapshot_at,
        write=False,
    )
    preview_item = next(item for item in preview.items if item.review_key == REVIEW_KEY)
    assert preview_item.state is ReconciliationState.SAFE_TO_RETRY
    assert not (prepared.directory / "reconciliation.json").exists()

    result = reconcile_regcheck_submissions(
        workspace_root,
        snapshot,
        snapshot_at=snapshot_at,
    )

    item = next(item for item in result.items if item.review_key == REVIEW_KEY)
    assert item.state is ReconciliationState.SAFE_TO_RETRY
    reconciliation = json.loads(
        item.reconciliation_path.read_text(encoding="utf-8")  # type: ignore[union-attr]
    )
    assert reconciliation["attempt_number"] == 1
    retry_config = RegCheckConfig(
        base_url="http://localhost",
        timeout_seconds=300,
        upload_transport="curl",
    )
    retried = submit_regcheck_comparison(
        workspace,
        REVIEW_KEY,
        FakeRegCheck(config=retry_config),
        allow_reconciled_retry=True,
    )
    assert retried.task_id == TASK_ID
    attempts = json.loads(
        (prepared.directory / "submission-attempts.json").read_text(encoding="utf-8")
    )
    assert attempts[-1]["attempt_number"] == 2
    assert attempts[-1]["state"] == "SUBMITTED"
    assert (prepared.directory / "submission-uncertain.json").is_file()


def test_reconcile_unknown_remote_task_requires_manual_match(tmp_path: Path) -> None:
    workspace_root = tmp_path / "batch"
    workspace = make_workspace(workspace_root / "case")
    prepare_regcheck_comparison(workspace, REVIEW_KEY, RUBRIC_PATH)
    with pytest.raises(RegCheckError):
        submit_regcheck_comparison(
            workspace,
            REVIEW_KEY,
            FakeRegCheck(fail_submission=True),
        )
    snapshot = tmp_path / "account.json"
    snapshot.write_text(
        json.dumps(
            {
                "reports": [
                    {
                        "task_id": "00000000-0000-0000-0000-000000000002",
                        "title": "fulltext",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    result = reconcile_regcheck_submissions(
        workspace_root,
        snapshot,
        snapshot_at=datetime.now(UTC) + timedelta(minutes=6),
    )

    item = next(item for item in result.items if item.review_key == REVIEW_KEY)
    assert item.state is ReconciliationState.NEEDS_MANUAL_MATCH
    with pytest.raises(ValueError, match="does not authorize"):
        submit_regcheck_comparison(
            workspace,
            REVIEW_KEY,
            FakeRegCheck(),
            allow_reconciled_retry=True,
        )


def test_reconcile_unique_remote_title_recovers_task_id(tmp_path: Path) -> None:
    workspace_root = tmp_path / "batch"
    workspace = make_workspace(workspace_root / "case")
    prepare_regcheck_comparison(workspace, REVIEW_KEY, RUBRIC_PATH)
    with pytest.raises(RegCheckError):
        submit_regcheck_comparison(
            workspace,
            REVIEW_KEY,
            FakeRegCheck(fail_submission=True),
        )
    snapshot = tmp_path / "account.json"
    snapshot.write_text(
        json.dumps({"reports": [{"task_id": TASK_ID, "title": REVIEW_KEY}]}),
        encoding="utf-8",
    )

    result = reconcile_regcheck_submissions(
        workspace_root,
        snapshot,
        snapshot_at=datetime.now(UTC) + timedelta(minutes=6),
    )

    item = next(item for item in result.items if item.review_key == REVIEW_KEY)
    assert item.state is ReconciliationState.RECOVERED
    submission = json.loads(
        (
            workspace / "comparisons" / REVIEW_KEY / "regcheck" / "submission.json"
        ).read_text(encoding="utf-8")
    )
    assert submission["task_id"] == TASK_ID


def test_collect_maps_six_dimensions_and_preserves_provider_report(
    tmp_path: Path,
) -> None:
    make_workspace(tmp_path)
    prepare_regcheck_comparison(tmp_path, REVIEW_KEY, RUBRIC_PATH)
    client = FakeRegCheck()
    submit_regcheck_comparison(tmp_path, REVIEW_KEY, client)

    result = collect_regcheck_comparison(
        tmp_path,
        REVIEW_KEY,
        client,
        assessed_at=datetime(2026, 10, 6, tzinfo=UTC),
    )

    assert result.state == "SUCCESS"
    assert result.provider_report_path is not None
    assert result.provider_report_path.is_file()
    comparison = TrialPublicationComparison.model_validate_json(
        result.comparison_path.read_text(encoding="utf-8")  # type: ignore[union-attr]
    )
    assert tuple(item.dimension for item in comparison.dimensions) == (
        COMPARISON_DIMENSIONS
    )
    assert all(item.verdict.value == "CONSISTENT" for item in comparison.dimensions)
    assert all(item.confidence is None for item in comparison.dimensions)
    assert result.report_path is not None
    assert "Confidence: Not provided" in result.report_path.read_text(encoding="utf-8")


def test_http_error_does_not_leak_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_urlopen(_request: object, timeout: float) -> object:
        del timeout
        raise HTTPError(
            "https://regcheck.app/api/v1/reports",
            401,
            "Unauthorized",
            {},
            io.BytesIO(b'{"error":"invalid API key"}'),
        )

    monkeypatch.setattr("trial_pipeline.providers.regcheck.urlopen", fake_urlopen)
    client = RegCheckClient(
        api_key="rc_live_do-not-print",
        config=RegCheckConfig(),
    )

    with pytest.raises(RegCheckError) as captured:
        client.list_reports()
    assert "HTTP 401" in str(captured.value)
    assert "rc_live_do-not-print" not in str(captured.value)


def test_submit_uses_expected_multipart_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    registration = tmp_path / "registration.txt"
    paper = tmp_path / "paper.pdf"
    registration.write_text("registered outcomes", encoding="utf-8")
    paper.write_bytes(b"%PDF-publication")
    seen: dict[str, object] = {}

    def fake_urlopen(request: object, timeout: float) -> FakeResponse:
        seen["request"] = request
        seen["timeout"] = timeout
        return FakeResponse({"task_id": TASK_ID})

    monkeypatch.setattr("trial_pipeline.providers.regcheck.urlopen", fake_urlopen)
    client = RegCheckClient("rc_live_secret", RegCheckConfig())
    result = client.submit_comparison(
        preregistration=registration,
        paper=paper,
        dimensions=[{"dimension": "A", "definition": "Definition"}],
    )

    assert result["task_id"] == TASK_ID
    request = seen["request"]
    body = request.data  # type: ignore[attr-defined]
    assert b'name="preregistration"; filename="registration.txt"' in body
    assert b'name="paper"; filename="paper.pdf"' in body
    assert b'name="dimensions_data"' in body
    assert b'name="clinical_registration"\r\n\r\nno' in body


def test_delete_report_uses_owned_report_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, object] = {}

    def fake_urlopen(request: object, timeout: float) -> FakeResponse:
        seen["request"] = request
        seen["timeout"] = timeout
        return FakeResponse({"deleted": True})

    monkeypatch.setattr("trial_pipeline.providers.regcheck.urlopen", fake_urlopen)
    client = RegCheckClient("rc_live_secret", RegCheckConfig(timeout_seconds=7))

    assert client.delete_report(TASK_ID) == {"deleted": True}
    request = seen["request"]
    assert request.method == "DELETE"  # type: ignore[attr-defined]
    assert request.full_url.endswith(f"/api/v1/reports/{TASK_ID}")  # type: ignore[attr-defined]
    assert seen["timeout"] == 7


def test_rejects_upload_above_configured_limit(tmp_path: Path) -> None:
    registration = tmp_path / "registration.txt"
    paper = tmp_path / "paper.pdf"
    registration.write_text("registration", encoding="utf-8")
    paper.write_bytes(b"x" * (1024 * 1024 + 1))
    client = RegCheckClient(
        "rc_live_secret",
        RegCheckConfig(max_upload_mib=1),
    )
    with pytest.raises(ValueError, match="above RegCheck"):
        client.submit_comparison(
            preregistration=registration,
            paper=paper,
            dimensions=[{"dimension": "A", "definition": "Definition"}],
        )


def test_curl_transport_keeps_key_out_of_arguments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def run(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        assert "rc_live_secret" not in " ".join(args)
        assert "Authorization: Bearer rc_live_secret" in kwargs["input"]
        upload_path = Path(args[args.index("--data-binary") + 1].removeprefix("@"))
        assert upload_path.read_bytes() == b"payload"
        return subprocess.CompletedProcess(
            args, 0, f'{{"task_id":"{TASK_ID}"}}\n202', ""
        )

    monkeypatch.setattr("trial_pipeline.providers.regcheck.subprocess.run", run)
    client = RegCheckClient(
        "rc_live_secret",
        RegCheckConfig(upload_transport="curl"),
    )
    assert client._upload_with_curl(
        "/api/v1/compare", "multipart/form-data", b"payload"
    ) == {"task_id": TASK_ID}
