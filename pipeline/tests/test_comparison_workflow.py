import json
from datetime import UTC, datetime
from pathlib import Path

from reportlab.pdfgen.canvas import Canvas
import pytest

from trial_pipeline.cli import main
from trial_pipeline.comparison import (
    generate_comparison_report,
    import_comparison_response,
    load_comparison_inputs,
    prepare_comparison,
    run_ai_comparison,
)
from trial_pipeline.export import export_trialscout_payload
from trial_pipeline.fulltext import import_publication_pdf
from trial_pipeline.models import (
    COMPARISON_DIMENSIONS,
    ComparisonMethod,
    LinkDecision,
    PublicationRelationship,
    TrialPublicationComparison,
)
from trial_pipeline.review import record_review_decision

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "trialscout_live_payload.json"
REVIEW_KEY = "chictr-onc-99000001__pmid-99000001"


def make_pdf(path: Path) -> Path:
    document = Canvas(str(path))
    for text in ("Methods, outcomes, results, and adverse events",):
        for index, line in enumerate(text.splitlines()):
            document.drawString(72, 720 - 14 * index, line)
        document.showPage()
    document.save()
    return path


def make_eligible_workspace(path: Path) -> Path:
    export_trialscout_payload(FIXTURE_PATH, path)
    record_review_decision(
        path,
        REVIEW_KEY,
        decision=LinkDecision.CONFIRMED,
        relationship=PublicationRelationship.PRIMARY_RESULTS,
        reviewer="Reviewer A",
        reviewed_at=datetime(2026, 10, 3, 12, 30, tzinfo=UTC),
        evidence_summary="Registry ID and study characteristics agree.",
    )
    source_pdf = make_pdf(path / "paper.pdf")
    import_publication_pdf(path, "pmid-99000001", source_pdf)
    return path


def write_response(path: Path, *, publication_quote: str) -> Path:
    payload = {
        "dimensions": [
            {
                "dimension": dimension.value,
                "verdict": "CONSISTENT",
                "rationale": f"The evidence supports {dimension.value}.",
                "registration_evidence": [
                    {
                        "quote": "Task completion",
                        "location": "outcomes[0].measure",
                    }
                ],
                "publication_evidence": [
                    {"quote": publication_quote, "location": "page 1"}
                ],
                "confidence": 0.8,
            }
            for dimension in COMPARISON_DIMENSIONS
        ]
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_pending_review_cannot_enter_comparison(tmp_path: Path) -> None:
    export_trialscout_payload(FIXTURE_PATH, tmp_path)

    with pytest.raises(
        ValueError,
        match="comparison requires a confirmed results-publication review",
    ):
        load_comparison_inputs(tmp_path, REVIEW_KEY)


def test_confirmed_protocol_cannot_enter_results_comparison(tmp_path: Path) -> None:
    export_trialscout_payload(FIXTURE_PATH, tmp_path)
    record_review_decision(
        tmp_path,
        REVIEW_KEY,
        decision=LinkDecision.CONFIRMED,
        relationship=PublicationRelationship.PROTOCOL,
        reviewer="Reviewer A",
        reviewed_at=datetime(2026, 10, 3, 12, 30, tzinfo=UTC),
        evidence_summary="This is the protocol for the registered trial.",
    )

    with pytest.raises(
        ValueError,
        match="comparison requires a confirmed results-publication review",
    ):
        load_comparison_inputs(tmp_path, REVIEW_KEY)


def test_confirmed_results_publication_requires_fulltext(tmp_path: Path) -> None:
    export_trialscout_payload(FIXTURE_PATH, tmp_path)
    record_review_decision(
        tmp_path,
        REVIEW_KEY,
        decision=LinkDecision.CONFIRMED,
        relationship=PublicationRelationship.PRIMARY_RESULTS,
        reviewer="Reviewer A",
        reviewed_at=datetime(2026, 10, 3, 12, 30, tzinfo=UTC),
        evidence_summary="Registry ID and study characteristics agree.",
    )

    with pytest.raises(
        ValueError,
        match="could not read publication full text",
    ):
        load_comparison_inputs(tmp_path, REVIEW_KEY)


def test_confirmed_results_publication_can_enter_comparison(tmp_path: Path) -> None:
    make_eligible_workspace(tmp_path)

    context = load_comparison_inputs(tmp_path, REVIEW_KEY)

    assert context.review.comparison_eligible is True
    assert context.registration.trial_id == "ChiCTR-ONC-99000001"
    assert context.publication.publication_id == "PMID:99000001"
    assert "adverse events" in context.fulltext.text


def test_prepare_comparison_writes_portable_input_and_prompt(tmp_path: Path) -> None:
    make_eligible_workspace(tmp_path)

    prepared = prepare_comparison(tmp_path, REVIEW_KEY)

    payload = json.loads(prepared.input_path.read_text(encoding="utf-8"))
    assert payload["review_key"] == REVIEW_KEY
    assert [item["dimension"] for item in payload["rubric"]] == [
        dimension.value for dimension in COMPARISON_DIMENSIONS
    ]
    assert "source" not in payload["registration"]
    assert "source" not in payload["publication"]
    assert payload["publication_pages"][0]["page_number"] == 1

    prompt = prepared.prompt_path.read_text(encoding="utf-8")
    assert "PRIMARY_OUTCOMES" in prompt
    assert "Do not invent missing registration details" in prompt
    assert "one continuous verbatim substring" in prompt

    response_schema = json.loads(
        prepared.response_schema_path.read_text(encoding="utf-8")
    )
    assert "dimensions" in response_schema["properties"]


def test_import_comparison_response_validates_and_writes_result(
    tmp_path: Path,
) -> None:
    make_eligible_workspace(tmp_path)
    response_path = write_response(
        tmp_path / "response.json",
        publication_quote="outcomes, results, and adverse events",
    )

    result_path, comparison = import_comparison_response(
        tmp_path,
        REVIEW_KEY,
        response_path,
        method=ComparisonMethod.AI_ASSISTED,
        assessor="test-provider",
        assessed_at=datetime(2026, 10, 3, 13, 0, tzinfo=UTC),
    )

    reloaded = TrialPublicationComparison.model_validate_json(
        result_path.read_text(encoding="utf-8")
    )
    assert reloaded == comparison
    assert len(reloaded.dimensions) == 6


def test_import_comparison_response_rejects_unverifiable_quote(
    tmp_path: Path,
) -> None:
    make_eligible_workspace(tmp_path)
    response_path = write_response(
        tmp_path / "response.json",
        publication_quote="This quotation does not occur in the paper.",
    )

    with pytest.raises(
        ValueError,
        match="publication evidence was not found in the comparison input",
    ):
        import_comparison_response(
            tmp_path,
            REVIEW_KEY,
            response_path,
            method=ComparisonMethod.AUTOMATED,
            assessor="test-provider",
            assessed_at=datetime(2026, 10, 3, 13, 0, tzinfo=UTC),
        )


def test_comparison_prepare_command_reports_paths(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    make_eligible_workspace(tmp_path)

    exit_code = main(
        ["comparison", "prepare", REVIEW_KEY, "--workspace", str(tmp_path)]
    )

    assert exit_code == 0
    output = json.loads(capsys.readouterr().out)
    assert Path(output["input"]).is_file()
    assert Path(output["prompt"]).is_file()
    assert Path(output["response_schema"]).is_file()


def test_comparison_import_command_reports_saved_result(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    make_eligible_workspace(tmp_path)
    response_path = write_response(
        tmp_path / "response.json",
        publication_quote="outcomes, results, and adverse events",
    )

    exit_code = main(
        [
            "comparison",
            "import-result",
            REVIEW_KEY,
            "--workspace",
            str(tmp_path),
            "--result",
            str(response_path),
            "--method",
            "ai-assisted",
            "--assessor",
            "test-provider",
        ]
    )

    assert exit_code == 0
    output = json.loads(capsys.readouterr().out)
    assert Path(output["comparison"]).is_file()
    assert output["comparison_key"] == REVIEW_KEY
    assert output["dimensions"] == 6


def test_generate_comparison_report_renders_identity_summary_and_evidence(
    tmp_path: Path,
) -> None:
    make_eligible_workspace(tmp_path)
    response_path = write_response(
        tmp_path / "response.json",
        publication_quote="outcomes, results, and adverse events",
    )
    import_comparison_response(
        tmp_path,
        REVIEW_KEY,
        response_path,
        method=ComparisonMethod.AI_ASSISTED,
        assessor="test-provider",
        assessed_at=datetime(2026, 10, 3, 13, 0, tzinfo=UTC),
    )

    report = generate_comparison_report(tmp_path, REVIEW_KEY)

    content = report.path.read_text(encoding="utf-8")
    assert "ChiCTR-ONC-99000001" in content
    assert "PMID:99000001" in content
    assert "All six comparison dimensions were judged consistent." in content
    assert "## 1. Primary outcomes" in content
    assert "Task completion" in content
    assert "outcomes, results, and adverse events" in content


def test_comparison_report_command_reports_markdown_path(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    make_eligible_workspace(tmp_path)
    response_path = write_response(
        tmp_path / "response.json",
        publication_quote="outcomes, results, and adverse events",
    )
    import_comparison_response(
        tmp_path,
        REVIEW_KEY,
        response_path,
        method=ComparisonMethod.HUMAN,
        assessor="Reviewer A",
        assessed_at=datetime(2026, 10, 3, 13, 0, tzinfo=UTC),
    )

    exit_code = main(["comparison", "report", REVIEW_KEY, "--workspace", str(tmp_path)])

    assert exit_code == 0
    output = json.loads(capsys.readouterr().out)
    assert Path(output["report"]).is_file()
    assert output["comparison_key"] == REVIEW_KEY


def test_ai_comparison_uses_provider_and_records_usage(tmp_path: Path) -> None:
    make_eligible_workspace(tmp_path)
    response_path = write_response(
        tmp_path / "response.json",
        publication_quote="outcomes, results, and adverse events",
    )
    response_payload = json.loads(response_path.read_text(encoding="utf-8"))

    class FakeProvider:
        identity = "fake-provider:test-model"

        def complete_json(self, *, prompt: str, response_schema: dict) -> tuple:
            assert "PRIMARY_OUTCOMES" in prompt
            assert "dimensions" in response_schema["properties"]
            return response_payload, {"prompt_tokens": 100, "completion_tokens": 50}

    result = run_ai_comparison(
        tmp_path,
        REVIEW_KEY,
        FakeProvider(),
        assessed_at=datetime(2026, 10, 3, 14, 0, tzinfo=UTC),
    )

    assert result.comparison.method is ComparisonMethod.AUTOMATED
    assert result.comparison.assessor == "fake-provider:test-model"
    assert result.comparison_path.is_file()
    assert result.report_path.is_file()
    assert "All six comparison dimensions were judged consistent." in (
        result.report_path.read_text(encoding="utf-8")
    )
    assert result.response_path.is_file()
    usage = json.loads(result.usage_path.read_text(encoding="utf-8"))
    assert usage["usage"]["prompt_tokens"] == 100


def test_ai_comparison_preserves_provider_output_before_evidence_validation(
    tmp_path: Path,
) -> None:
    make_eligible_workspace(tmp_path)
    response_path = write_response(
        tmp_path / "response.json",
        publication_quote="outcomes, results, and adverse events",
    )
    response_payload = json.loads(response_path.read_text(encoding="utf-8"))
    response_payload["dimensions"][1]["registration_evidence"][0]["quote"] = (
        "A paraphrased secondary outcome"
    )

    class FakeProvider:
        identity = "fake-provider:test-model"

        def complete_json(self, *, prompt: str, response_schema: dict) -> tuple:
            return response_payload, {"total_tokens": 150}

    with pytest.raises(ValueError, match="A paraphrased secondary outcome"):
        run_ai_comparison(
            tmp_path,
            REVIEW_KEY,
            FakeProvider(),
            assessed_at=datetime(2026, 10, 3, 14, 0, tzinfo=UTC),
        )

    comparison_directory = tmp_path / "comparisons" / REVIEW_KEY
    preserved = json.loads(
        (comparison_directory / "provider-response.json").read_text(encoding="utf-8")
    )
    assert preserved == response_payload
    usage = json.loads(
        (comparison_directory / "provider-usage.json").read_text(encoding="utf-8")
    )
    assert usage["usage"]["total_tokens"] == 150
    assert not (comparison_directory / "comparison.json").exists()


def test_comparison_run_ai_command_uses_configured_provider(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    make_eligible_workspace(tmp_path)
    response_path = write_response(
        tmp_path / "response.json",
        publication_quote="outcomes, results, and adverse events",
    )
    response_payload = json.loads(response_path.read_text(encoding="utf-8"))
    config_path = tmp_path / "provider.toml"
    config_path.write_text(
        """[provider]
base_url = "http://127.0.0.1:11434"
model = "test-model"
""",
        encoding="utf-8",
    )

    class FakeProvider:
        identity = "fake-provider:test-model"

        def complete_json(self, *, prompt: str, response_schema: dict) -> tuple:
            return response_payload, {"total_tokens": 150}

    monkeypatch.setattr(
        "trial_pipeline.cli.OpenAICompatibleProvider",
        lambda _config: FakeProvider(),
    )

    exit_code = main(
        [
            "comparison",
            "run-ai",
            REVIEW_KEY,
            "--workspace",
            str(tmp_path),
            "--config",
            str(config_path),
        ]
    )

    assert exit_code == 0
    output = json.loads(capsys.readouterr().out)
    assert Path(output["comparison"]).is_file()
    assert Path(output["report"]).is_file()
    assert output["assessor"] == "fake-provider:test-model"
