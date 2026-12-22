import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from trial_pipeline.cli import main
from trial_pipeline.export import export_trialscout_payload
from trial_pipeline.models import (
    PublicationIdentifierType,
    SearchDatabase,
    SearchExecutionStatus,
)
from trial_pipeline.review import load_review_context
from trial_pipeline.search import (
    add_manual_publication_candidate,
    inspect_search_progress,
    load_search_executions,
    load_search_plan,
    prepare_search_plan,
    record_search_execution,
)

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "trialscout_live_payload.json"
NOW = datetime(2026, 10, 18, 12, 0, tzinfo=UTC)


def make_workspace(path: Path) -> Path:
    export_trialscout_payload(FIXTURE_PATH, path)
    return path


def test_prepare_search_plan_generates_database_specific_audit_artifacts(
    tmp_path: Path,
) -> None:
    workspace = make_workspace(tmp_path)

    plan_path, markdown_path, plan = prepare_search_plan(
        workspace,
        generated_at=NOW,
    )

    assert plan_path.exists()
    assert markdown_path.exists()
    assert {item.database for item in plan.suggestions} == set(SearchDatabase)
    assert any(
        item.database is SearchDatabase.PUBMED and "[All Fields]" in item.query
        for item in plan.suggestions
    )
    assert any(
        item.database is SearchDatabase.WEB_OF_SCIENCE and "TS=(" in item.query
        for item in plan.suggestions
    )
    assert "Record the exact query actually executed" in markdown_path.read_text(
        encoding="utf-8"
    )


def test_prepare_search_plan_is_idempotent(tmp_path: Path) -> None:
    workspace = make_workspace(tmp_path)
    first = prepare_search_plan(workspace, generated_at=NOW)[2]
    second = prepare_search_plan(
        workspace,
        generated_at=datetime(2026, 10, 19, tzinfo=UTC),
    )[2]

    assert second == first


def test_record_execution_updates_manual_search_progress(tmp_path: Path) -> None:
    workspace = make_workspace(tmp_path)
    plan = prepare_search_plan(
        workspace,
        generated_at=NOW,
        databases=(SearchDatabase.CNKI,),
    )[2]
    suggestion = plan.suggestions[0]

    execution = record_search_execution(
        workspace,
        suggestion.suggestion_id,
        status=SearchExecutionStatus.EXECUTED,
        searched_at=NOW,
        searched_by="Reviewer A",
        result_count=12,
    )

    assert execution.executed_query == suggestion.query
    assert load_search_executions(workspace) == (execution,)
    progress = inspect_search_progress(workspace)
    assert progress.stage == "SEARCH_IN_PROGRESS"
    assert progress.completed_suggestions == 1
    assert progress.pending_suggestions == len(plan.suggestions) - 1


def test_skipped_execution_requires_reason(tmp_path: Path) -> None:
    workspace = make_workspace(tmp_path)
    suggestion = prepare_search_plan(
        workspace,
        generated_at=NOW,
        databases=(SearchDatabase.EMBASE,),
    )[2].suggestions[0]

    with pytest.raises(ValueError, match="skipped search requires skip_reason"):
        record_search_execution(
            workspace,
            suggestion.suggestion_id,
            status=SearchExecutionStatus.SKIPPED,
            searched_at=NOW,
            searched_by="Reviewer A",
        )


def test_manual_publication_enters_existing_review_queue(tmp_path: Path) -> None:
    workspace = make_workspace(tmp_path)
    suggestion = prepare_search_plan(
        workspace,
        generated_at=NOW,
        databases=(SearchDatabase.WANFANG,),
    )[2].suggestions[0]

    result = add_manual_publication_candidate(
        workspace,
        suggestion.suggestion_id,
        title="A manually discovered trial report",
        publication_year=2020,
        added_at=NOW,
        added_by="Reviewer A",
        doi="10.1000/manual-report",
        authors=("Author One",),
        source_url="https://example.org/report",
    )

    context = load_review_context(workspace, result.review.review_key)
    assert context.publication.publication_id == "DOI:10.1000/manual-report"
    assert context.publication.source_url == "https://example.org/report"
    assert context.review.decision.value == "PENDING_REVIEW"
    assert context.review.discovery_methods == (
        f"manual search:WANFANG:{suggestion.suggestion_id}",
    )
    assert result.provenance_path.exists()


def test_title_only_manual_publication_gets_stable_local_identifier(
    tmp_path: Path,
) -> None:
    workspace = make_workspace(tmp_path)
    suggestion = prepare_search_plan(
        workspace,
        generated_at=NOW,
        databases=(SearchDatabase.CNKI,),
    )[2].suggestions[0]
    arguments = {
        "title": "Local-language report without a persistent identifier",
        "publication_year": 2019,
        "added_at": NOW,
        "added_by": "Reviewer A",
        "source_url": "https://example.org/local-report",
    }

    first = add_manual_publication_candidate(
        workspace, suggestion.suggestion_id, **arguments
    )
    second = add_manual_publication_candidate(
        workspace, suggestion.suggestion_id, **arguments
    )

    identifier = first.publication.identifiers[0]
    assert identifier.identifier_type is PublicationIdentifierType.MANUAL
    assert second.publication.publication_id == first.publication.publication_id


def test_manual_search_merges_with_an_automatically_discovered_publication(
    tmp_path: Path,
) -> None:
    workspace = make_workspace(tmp_path)
    suggestion = prepare_search_plan(
        workspace,
        generated_at=NOW,
        databases=(SearchDatabase.CNKI,),
    )[2].suggestions[0]

    result = add_manual_publication_candidate(
        workspace,
        suggestion.suggestion_id,
        title="This must not replace the existing publication title",
        publication_year=2017,
        added_at=NOW,
        added_by="Reviewer A",
        pmid="99000001",
    )

    context = load_review_context(workspace, result.review.review_key)
    assert (
        context.publication.title
        != "This must not replace the existing publication title"
    )
    assert context.review.discovery_methods[-1] == (
        f"manual search:CNKI:{suggestion.suggestion_id}"
    )


def test_search_cli_prepares_shows_records_and_adds_candidate(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    workspace = make_workspace(tmp_path)
    assert (
        main(
            [
                "search",
                "prepare",
                "--workspace",
                str(workspace),
                "--database",
                "cnki",
            ]
        )
        == 0
    )
    prepared = json.loads(capsys.readouterr().out)
    assert prepared["databases"] == ["CNKI"]

    plan = load_search_plan(workspace)
    suggestion_id = plan.suggestions[0].suggestion_id
    assert (
        main(
            [
                "search",
                "record",
                suggestion_id,
                "--workspace",
                str(workspace),
                "--searched-by",
                "Reviewer A",
                "--result-count",
                "3",
            ]
        )
        == 0
    )
    recorded = json.loads(capsys.readouterr().out)
    assert recorded["status"] == "EXECUTED"

    assert (
        main(
            [
                "search",
                "add-publication",
                suggestion_id,
                "--workspace",
                str(workspace),
                "--title",
                "Manual result",
                "--year",
                "2021",
                "--added-by",
                "Reviewer A",
                "--pmid",
                "12345678",
            ]
        )
        == 0
    )
    added = json.loads(capsys.readouterr().out)
    assert added["publication_id"] == "PMID:12345678"
