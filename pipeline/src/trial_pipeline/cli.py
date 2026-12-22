"""Command-line interface for the trial-publication pipeline."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections.abc import Sequence
from datetime import datetime
from enum import StrEnum
from importlib.resources import files
from pathlib import Path
from urllib.parse import quote

from .comparison import (
    generate_comparison_report,
    import_comparison_response,
    prepare_comparison,
    run_ai_comparison,
)
from .corpus import import_user_corpus, match_user_corpus, write_corpus_catalog
from .discovery import (
    TrialScoutRunError,
    default_trialscout_directory,
    run_trialscout_batch_discovery,
    run_trialscout_discovery,
)
from .export import export_trialscout_payload
from .fulltext import import_publication_pdf
from .handoff import create_handoff_package
from .models import (
    ComparisonMethod,
    LinkDecision,
    PublicationIdentifierType,
    PublicationRelationship,
    ReviewPriority,
    SearchDatabase,
    SearchExecutionStatus,
)
from .primary_fidelity import import_primary_fidelity_corpus
from .providers import (
    OpenAICompatibleProvider,
    ProviderError,
    RegCheckClient,
    RegCheckError,
    load_provider_config,
    load_regcheck_config,
)
from .regcheck import (
    ReconciliationState,
    collect_regcheck_comparison,
    discover_regcheck_pairs,
    load_reconciliation_state,
    prepare_regcheck_comparison,
    reconcile_regcheck_submissions,
    submit_regcheck_comparison,
)
from .retry import retry_trialscout_detections
from .review import list_reviews, load_review_context, record_review_decision
from .search import (
    add_manual_publication_candidate,
    inspect_search_progress,
    load_search_executions,
    load_search_plan,
    prepare_search_plan,
    record_search_execution,
)
from .workflow import inspect_workspace, suggested_commands


def _add_workspace_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--workspace",
        type=Path,
        required=True,
        help="Workspace containing trials, publications, and reviews.",
    )


def _enum_value[EnumType: StrEnum](value: str, enum_type: type[EnumType]) -> EnumType:
    normalized = value.strip().replace("-", "_").upper()
    try:
        return enum_type(normalized)
    except ValueError as exc:
        choices = ", ".join(item.value for item in enum_type)
        raise ValueError(f"expected one of: {choices}") from exc


def _prompt_required(label: str, current: str | None) -> str:
    if current is not None:
        return current
    while True:
        value = input(f"{label}: ").strip()
        if value:
            return value
        print(f"{label} cannot be blank.")


def _prompt_enum[EnumType: StrEnum](
    label: str,
    current: str | None,
    enum_type: type[EnumType],
    *,
    excluded: frozenset[EnumType] = frozenset(),
) -> EnumType:
    allowed = tuple(item for item in enum_type if item not in excluded)
    choices = ", ".join(item.value for item in allowed)

    if current is not None:
        result = _enum_value(current, enum_type)
        if result in excluded:
            raise ValueError(f"{label} must be one of: {choices}")
        return result

    while True:
        value = input(f"{label} [{choices}]: ")
        try:
            result = _enum_value(value, enum_type)
        except ValueError:
            print(f"Please choose one of: {choices}")
            continue
        if result in excluded:
            print(f"Please choose one of: {choices}")
            continue
        return result


def _print_review_context(workspace: Path, review_key: str) -> None:
    context = load_review_context(workspace, review_key)
    review = context.review
    trial = context.registration
    publication = context.publication

    print(f"Review: {review.review_key}")
    print(f"Decision: {review.decision.value}")
    print(f"Relationship: {review.relationship.value}")
    print(f"Candidate priority: {review.review_priority.value}")
    print(f"Result detection: {review.result_detection_status.value}")
    print(
        "Discovery methods: " + ("; ".join(review.discovery_methods) or "Not recorded")
    )
    print(f"Detection reason: {review.result_detection_reason or '-'}")
    print(f"Detection error: {review.result_detection_error or '-'}")
    print()
    print("TRIAL")
    print(f"  ID: {trial.trial_id}")
    print(f"  Title: {trial.brief_title}")
    print(f"  Conditions: {'; '.join(trial.conditions) or '-'}")
    print(f"  Study type: {trial.design.study_type or '-'}")
    print(
        "  Interventions: "
        + ("; ".join(item.name for item in trial.interventions) or "-")
    )
    print("  Arms: " + ("; ".join(item.label for item in trial.arms) or "-"))
    print(f"  Enrollment: {trial.enrollment.count if trial.enrollment else '-'}")
    print(f"  Start date: {trial.dates.start or '-'}")
    print(
        "  Investigators: "
        + ("; ".join(item.name for item in trial.investigators) or "-")
    )
    print("  Outcomes: " + ("; ".join(item.measure for item in trial.outcomes) or "-"))
    print()
    print("PUBLICATION")
    print(f"  ID: {publication.publication_id}")
    print(
        "  Identifiers: "
        + "; ".join(identifier.canonical_id for identifier in publication.identifiers)
    )
    for identifier in publication.identifiers:
        if identifier.identifier_type is PublicationIdentifierType.PMID:
            print(f"  PubMed: https://pubmed.ncbi.nlm.nih.gov/{identifier.value}/")
        elif identifier.identifier_type is PublicationIdentifierType.PMCID:
            print(
                "  PMC: "
                f"https://pmc.ncbi.nlm.nih.gov/articles/{identifier.value.upper()}/"
            )
        elif identifier.identifier_type is PublicationIdentifierType.DOI:
            encoded_doi = quote(identifier.value, safe="/")
            print(f"  DOI: https://doi.org/{encoded_doi}")
    if publication.source_url:
        print(f"  Source URL: {publication.source_url}")
    print(f"  Title: {publication.title}")
    print(f"  Date: {publication.publication_date or publication.publication_year}")
    print(f"  Authors: {'; '.join(publication.authors) or '-'}")
    print(f"  Abstract: {publication.abstract or '-'}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="trial-pipeline",
        description="Trial-publication discovery and comparison pipeline.",
    )
    subparsers = parser.add_subparsers(
        dest="command",
        required=True,
    )

    convert = subparsers.add_parser(
        "convert-trialscout",
        help="Convert one TrialScout live-run JSON file.",
    )
    convert.add_argument(
        "--input",
        type=Path,
        required=True,
        help="TrialScout live-run JSON file.",
    )
    convert.add_argument(
        "--output-dir",
        type=Path,
        required=True,
        help="Workspace directory for normalized output.",
    )

    discover = subparsers.add_parser(
        "discover",
        help="Run TrialScout for one trial and import the candidate publications.",
    )
    discover.add_argument("trial_id", help="Complete registry trial identifier.")
    _add_workspace_argument(discover)
    discover.add_argument(
        "--trialscout-dir",
        type=Path,
        default=default_trialscout_directory(),
        help="Directory containing the TrialScout Node.js project.",
    )
    discover.add_argument(
        "--node",
        default="node",
        help="Node.js executable to use (default: node).",
    )
    discover.add_argument(
        "--retry-errors",
        action="store_true",
        help="Retry a row that TrialScout previously recorded as failed.",
    )
    discover.add_argument(
        "--user-corpus",
        type=Path,
        help="Deduplicated local corpus to add to publication discovery.",
    )
    discover.add_argument(
        "--user-corpus-top-k",
        type=int,
        default=5,
        help="Maximum local-paper candidates per trial (default: 5).",
    )

    discover_batch = subparsers.add_parser(
        "discover-batch",
        help="Run TrialScout for a trial_id CSV and create one workspace per trial.",
    )
    discover_batch.add_argument(
        "--input",
        type=Path,
        required=True,
        help="CSV containing one trial_id column and one trial per row.",
    )
    discover_batch.add_argument(
        "--workspace-root",
        type=Path,
        required=True,
        help="Root directory under which per-trial workspaces are created.",
    )
    discover_batch.add_argument(
        "--batch-name",
        help="Stable batch name used for resumable artifacts (default: input stem).",
    )
    discover_batch.add_argument(
        "--registration-source",
        choices=("csv", "registry"),
        default="registry",
        help="Use metadata from the CSV or fetch each registry (default: registry).",
    )
    discover_batch.add_argument(
        "--trialscout-dir",
        type=Path,
        default=default_trialscout_directory(),
        help="Directory containing the TrialScout Node.js project.",
    )
    discover_batch.add_argument(
        "--node",
        default="node",
        help="Node.js executable to use (default: node).",
    )
    discover_batch.add_argument(
        "--retry-errors",
        action="store_true",
        help="Retry rows that TrialScout previously recorded as failed.",
    )
    discover_batch.add_argument(
        "--user-corpus",
        type=Path,
        help="Deduplicated local corpus to add to every trial's discovery strategies.",
    )
    discover_batch.add_argument(
        "--user-corpus-top-k",
        type=int,
        default=5,
        help="Maximum local-paper candidates per trial (default: 5).",
    )

    handoff = subparsers.add_parser(
        "handoff",
        help="Package result CSVs and the local-paper corpus for transfer.",
    )
    handoff.add_argument("--results", type=Path, required=True)
    handoff.add_argument("--trial-publications", type=Path, required=True)
    handoff.add_argument("--corpus", type=Path, required=True)
    handoff.add_argument("--output", type=Path, required=True)

    retry_detections = subparsers.add_parser(
        "retry-detections",
        help="Retry failed candidate-level result classifications in a batch.",
    )
    retry_detections.add_argument("--batch", type=Path, required=True)
    retry_detections.add_argument(
        "--trialscout-dir",
        type=Path,
        default=default_trialscout_directory(),
    )
    retry_detections.add_argument("--workspace-root", type=Path)
    retry_detections.add_argument("--node", default="node")
    retry_detections.add_argument("--attempts", type=int, default=3)
    retry_detections.add_argument("--timeout", type=int, default=180)
    retry_detections.add_argument("--concurrency", type=int, default=3)

    import_primary_fidelity = subparsers.add_parser(
        "import-primary-fidelity",
        help="Import the curated PRIMARY_FIDELITY trial-publication corpus.",
    )
    import_primary_fidelity.add_argument(
        "--input",
        type=Path,
        required=True,
        help="Extracted PRIMARY_FIDELITY directory.",
    )
    import_primary_fidelity.add_argument(
        "--workspace-root",
        type=Path,
        required=True,
        help="Root directory for the normalized per-trial workspaces.",
    )

    corpus = subparsers.add_parser(
        "corpus",
        help="Manage user-supplied publication corpora.",
    )
    corpus_commands = corpus.add_subparsers(dest="corpus_command", required=True)
    corpus_import = corpus_commands.add_parser(
        "import",
        help="Deduplicate, copy, and extract all PDFs below a directory.",
    )
    corpus_import.add_argument(
        "--input",
        type=Path,
        required=True,
        help="Directory containing user-supplied PDFs.",
    )
    corpus_import.add_argument(
        "--output",
        type=Path,
        required=True,
        help="Destination for the deduplicated corpus and manifest.",
    )
    corpus_catalog = corpus_commands.add_parser(
        "catalog",
        help="Create a portable CSV index for an existing local corpus.",
    )
    corpus_catalog.add_argument(
        "--corpus",
        type=Path,
        required=True,
        help="Deduplicated corpus directory containing manifest.json.",
    )
    corpus_match = corpus_commands.add_parser(
        "match",
        help="Generate and verify trial candidates for every corpus paper.",
    )
    corpus_match.add_argument(
        "--corpus",
        type=Path,
        required=True,
        help="Deduplicated corpus directory containing manifest.json.",
    )
    corpus_match.add_argument(
        "--trials",
        type=Path,
        required=True,
        help="CSV containing Trial ID and Registry ID(s) columns.",
    )
    corpus_match.add_argument(
        "--output",
        type=Path,
        required=True,
        help="Destination for resumable per-paper and combined match results.",
    )
    corpus_match.add_argument(
        "--config",
        type=Path,
        required=True,
        help="OpenAI-compatible provider configuration.",
    )
    corpus_match.add_argument(
        "--top-k",
        type=int,
        default=5,
        help="Candidate trials sent for model verification (default: 5).",
    )

    publication = subparsers.add_parser(
        "publication",
        help="Manage publication source documents.",
    )
    publication_commands = publication.add_subparsers(
        dest="publication_command",
        required=True,
    )
    import_pdf = publication_commands.add_parser(
        "import-pdf",
        help="Copy and extract one publication PDF.",
    )
    import_pdf.add_argument("publication_key")
    import_pdf.add_argument("--pdf", type=Path, required=True)
    import_pdf.add_argument(
        "--replace",
        action="store_true",
        help="Explicitly replace a different previously imported PDF.",
    )
    _add_workspace_argument(import_pdf)

    review = subparsers.add_parser(
        "review",
        help="Review discovered trial-publication candidates.",
    )
    review_commands = review.add_subparsers(dest="review_command", required=True)

    review_list = review_commands.add_parser("list", help="List review candidates.")
    _add_workspace_argument(review_list)
    review_list.add_argument(
        "--queue",
        choices=("actionable", "high", "fallback", "low", "all"),
        default="actionable",
        help=(
            "Candidate queue to display (default: likely results plus candidates "
            "whose detection was missing or failed)."
        ),
    )

    review_show = review_commands.add_parser(
        "show",
        help="Show the trial and publication for one candidate.",
    )
    review_show.add_argument("review_key")
    _add_workspace_argument(review_show)

    review_decide = review_commands.add_parser(
        "decide",
        help="Record a human decision, prompting for omitted values.",
    )
    review_decide.add_argument("review_key")
    _add_workspace_argument(review_decide)
    review_decide.add_argument("--decision")
    review_decide.add_argument("--relationship")
    review_decide.add_argument("--reviewer")
    review_decide.add_argument("--evidence")
    review_decide.add_argument("--notes")

    search = subparsers.add_parser(
        "search",
        help="Prepare and record manual database searches.",
    )
    search_commands = search.add_subparsers(dest="search_command", required=True)

    search_prepare = search_commands.add_parser(
        "prepare",
        help="Generate deterministic cross-database search suggestions.",
    )
    _add_workspace_argument(search_prepare)
    search_prepare.add_argument(
        "--database",
        action="append",
        choices=tuple(item.value.casefold() for item in SearchDatabase),
        help="Database to include; repeat as needed (default: all).",
    )

    search_show = search_commands.add_parser(
        "show",
        help="Show generated search suggestions and their execution state.",
    )
    _add_workspace_argument(search_show)
    search_show.add_argument(
        "--database",
        choices=tuple(item.value.casefold() for item in SearchDatabase),
    )
    search_show.add_argument(
        "--pending",
        action="store_true",
        help="Show only suggestions without a recorded execution or skip.",
    )

    search_record = search_commands.add_parser(
        "record",
        help="Record one executed or deliberately skipped manual search.",
    )
    search_record.add_argument("suggestion_id")
    _add_workspace_argument(search_record)
    search_record.add_argument(
        "--status",
        choices=("executed", "skipped"),
        default="executed",
    )
    search_record.add_argument("--searched-by", required=True)
    search_record.add_argument("--result-count", type=int)
    search_record.add_argument("--executed-query")
    search_record.add_argument("--database-url")
    search_record.add_argument("--notes")
    search_record.add_argument("--skip-reason")

    search_add = search_commands.add_parser(
        "add-publication",
        help="Add a manually found publication to the existing review queue.",
    )
    search_add.add_argument("suggestion_id")
    _add_workspace_argument(search_add)
    search_add.add_argument("--title", required=True)
    search_add.add_argument("--year", type=int, required=True)
    search_add.add_argument("--added-by", required=True)
    search_add.add_argument("--pmid")
    search_add.add_argument("--doi")
    search_add.add_argument("--author", action="append", default=[])
    search_add.add_argument("--journal")
    search_add.add_argument("--url")

    comparison = subparsers.add_parser(
        "comparison",
        help="Prepare or import a six-dimension comparison.",
    )
    comparison_commands = comparison.add_subparsers(
        dest="comparison_command",
        required=True,
    )
    comparison_prepare = comparison_commands.add_parser(
        "prepare",
        help="Generate a provider-independent comparison input and prompt.",
    )
    comparison_prepare.add_argument("review_key")
    _add_workspace_argument(comparison_prepare)

    comparison_import = comparison_commands.add_parser(
        "import-result",
        help="Validate and store one six-dimension response JSON.",
    )
    comparison_import.add_argument("review_key")
    _add_workspace_argument(comparison_import)
    comparison_import.add_argument("--result", type=Path, required=True)
    comparison_import.add_argument("--method", required=True)
    comparison_import.add_argument("--assessor", required=True)

    comparison_run_ai = comparison_commands.add_parser(
        "run-ai",
        help="Run an OpenAI-compatible structured-output comparison.",
    )
    comparison_run_ai.add_argument("review_key")
    _add_workspace_argument(comparison_run_ai)
    comparison_run_ai.add_argument("--config", type=Path, required=True)

    comparison_report = comparison_commands.add_parser(
        "report",
        help="Render a stored six-dimension comparison as Markdown.",
    )
    comparison_report.add_argument("review_key")
    _add_workspace_argument(comparison_report)

    regcheck = comparison_commands.add_parser(
        "regcheck",
        help="Run a hosted RegCheck comparison without replacing local AI results.",
    )
    regcheck_commands = regcheck.add_subparsers(
        dest="regcheck_command",
        required=True,
    )
    default_rubric = Path(
        str(files("trial_pipeline").joinpath("data/rubric-example.csv"))
    )
    regcheck_prepare = regcheck_commands.add_parser(
        "prepare", help="Render and hash the files that will be uploaded."
    )
    regcheck_prepare.add_argument("review_key")
    _add_workspace_argument(regcheck_prepare)
    regcheck_prepare.add_argument("--rubric", type=Path, default=default_rubric)

    regcheck_submit = regcheck_commands.add_parser(
        "submit", help="Submit one prepared pair and persist its task ID."
    )
    regcheck_submit.add_argument("review_key")
    _add_workspace_argument(regcheck_submit)
    regcheck_submit.add_argument("--config", type=Path, required=True)

    regcheck_collect = regcheck_commands.add_parser(
        "collect", help="Poll once and import a successful RegCheck report."
    )
    regcheck_collect.add_argument("review_key")
    _add_workspace_argument(regcheck_collect)
    regcheck_collect.add_argument("--config", type=Path, required=True)
    regcheck_collect.add_argument(
        "--task-id",
        help="Recover a task after an uncertain submission; normally omitted.",
    )

    regcheck_check = regcheck_commands.add_parser(
        "check-account", help="List account reports to reconcile uncertain submissions."
    )
    regcheck_check.add_argument("--config", type=Path, required=True)

    regcheck_reconcile = regcheck_commands.add_parser(
        "reconcile",
        help="Reconcile uncertain submissions against a read-only account snapshot.",
    )
    regcheck_reconcile.add_argument("--workspace-root", type=Path, required=True)
    reconciliation_source = regcheck_reconcile.add_mutually_exclusive_group(
        required=True
    )
    reconciliation_source.add_argument("--account-snapshot", type=Path)
    reconciliation_source.add_argument("--config", type=Path)
    regcheck_reconcile.add_argument(
        "--grace-seconds",
        type=float,
        default=300,
        help="Minimum age of an uncertain attempt before absence proves retry safety.",
    )
    regcheck_reconcile.add_argument(
        "--dry-run",
        action="store_true",
        help="Report decisions without writing pair reconciliation artifacts.",
    )

    regcheck_delete_all = regcheck_commands.add_parser(
        "delete-all", help="Permanently delete every report owned by the account."
    )
    regcheck_delete_all.add_argument("--config", type=Path, required=True)
    regcheck_delete_all.add_argument(
        "--confirm-delete-all",
        action="store_true",
        help="Required acknowledgement that every remote RegCheck report is deleted.",
    )

    regcheck_batch = regcheck_commands.add_parser(
        "run-batch", help="Run one resumable RegCheck phase over workspace children."
    )
    regcheck_batch.add_argument("phase", choices=("prepare", "submit", "collect"))
    regcheck_batch.add_argument("--workspace-root", type=Path, required=True)
    regcheck_batch.add_argument("--rubric", type=Path, default=default_rubric)
    regcheck_batch.add_argument("--config", type=Path)
    regcheck_batch.add_argument(
        "--reconciled-only",
        action="store_true",
        help="Submit only pairs explicitly marked SAFE_TO_RETRY by reconcile.",
    )
    regcheck_batch.add_argument(
        "--delay-seconds",
        type=float,
        default=3,
        help="Delay between network submissions (default: 3 seconds).",
    )

    status = subparsers.add_parser(
        "status",
        help="Show manual-search progress and each candidate's next action.",
    )
    _add_workspace_argument(status)
    status.add_argument(
        "--all",
        action="store_true",
        help="Include pending candidates classified as low priority.",
    )

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.command == "convert-trialscout":
        result = export_trialscout_payload(
            args.input,
            args.output_dir,
        )
        print(
            json.dumps(
                {
                    "registration": str(result.registration_path),
                    "publications": [str(path) for path in result.publication_paths],
                    "reviews": [str(path) for path in result.review_paths],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if args.command == "discover":
        result = run_trialscout_discovery(
            args.trial_id,
            args.workspace,
            trialscout_directory=args.trialscout_dir,
            node_executable=args.node,
            retry_errors=args.retry_errors,
            user_corpus=args.user_corpus,
            user_corpus_top_k=args.user_corpus_top_k,
        )
        print(
            json.dumps(
                {
                    "source": str(result.source_path),
                    "log": str(result.log_path),
                    "trial_publications_csv": str(result.publications_csv_path),
                    "registration": str(result.export.registration_path),
                    "publications": [
                        str(path) for path in result.export.publication_paths
                    ],
                    "reviews": [str(path) for path in result.export.review_paths],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if args.command == "discover-batch":
        result = run_trialscout_batch_discovery(
            args.input,
            args.workspace_root,
            batch_name=args.batch_name,
            trialscout_directory=args.trialscout_dir,
            node_executable=args.node,
            retry_errors=args.retry_errors,
            user_corpus=args.user_corpus,
            user_corpus_top_k=args.user_corpus_top_k,
            registration_source=args.registration_source,
        )
        print(
            json.dumps(
                {
                    "batch": str(result.run_directory),
                    "input": str(result.input_path),
                    "log": str(result.log_path),
                    "progress": str(result.progress_path),
                    "trial_publications_csv": str(result.publications_csv_path),
                    "summary": {
                        "trials": len(result.trials),
                        "imported": result.imported_count,
                        "failed": result.failed_count,
                    },
                    "trials": [
                        {
                            "trial_id": trial.trial_id,
                            "workspace": str(trial.workspace),
                            "status": "IMPORTED" if trial.imported else "FAILED",
                            "source": (
                                str(trial.source_path) if trial.source_path else None
                            ),
                            "registration": (
                                str(trial.export.registration_path)
                                if trial.export
                                else None
                            ),
                            "publications": (
                                len(trial.export.publication_paths)
                                if trial.export
                                else 0
                            ),
                            "reviews": (
                                len(trial.export.review_paths) if trial.export else 0
                            ),
                            "error": trial.error,
                        }
                        for trial in result.trials
                    ],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 1 if result.failed_count else 0

    if args.command == "import-primary-fidelity":
        result = import_primary_fidelity_corpus(args.input, args.workspace_root)
        print(
            json.dumps(
                {
                    "summary": {
                        "pairs": len(result.pairs),
                        "fulltext_statuses": {
                            status: sum(
                                pair.fulltext_status == status for pair in result.pairs
                            )
                            for status in sorted(
                                {pair.fulltext_status for pair in result.pairs}
                            )
                        },
                    },
                    "pairs": [
                        {
                            "trial_id": pair.trial_id,
                            "workspace": str(pair.workspace),
                            "review_key": pair.review_key,
                            "fulltext_status": pair.fulltext_status,
                        }
                        for pair in result.pairs
                    ],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if args.command == "handoff":
        result = create_handoff_package(
            summary_csv=args.results,
            trial_publications_csv=args.trial_publications,
            corpus_root=args.corpus,
            output_root=args.output,
        )
        print(
            json.dumps(
                {
                    "output": str(result.output_root),
                    "results": str(result.summary_csv),
                    "trial_publications": str(result.trial_publications_csv),
                    "local_papers": str(result.local_papers_csv),
                    "local_corpus": str(result.local_corpus),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if args.command == "retry-detections":
        result = retry_trialscout_detections(
            args.batch,
            trialscout_directory=args.trialscout_dir,
            workspace_root=args.workspace_root,
            node_executable=args.node,
            attempts=args.attempts,
            timeout_seconds=args.timeout,
            concurrency=args.concurrency,
        )
        print(
            json.dumps(
                {
                    "batch": str(result.batch_directory),
                    "failed_before": result.failed_before,
                    "retried": result.retried,
                    "recovered": result.recovered,
                    "failed_after": result.failed_after,
                    "imported_workspaces": result.imported_workspaces,
                    "backup": (
                        str(result.backup_directory)
                        if result.backup_directory
                        else None
                    ),
                    "report": str(result.report_path),
                    "log": str(result.log_path),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0 if result.failed_after == 0 else 2

    if args.command == "corpus" and args.corpus_command == "import":
        result = import_user_corpus(
            args.input,
            args.output,
            imported_at=datetime.now().astimezone(),
        )
        statuses = {
            status: sum(paper.fulltext_status == status for paper in result.papers)
            for status in sorted({paper.fulltext_status for paper in result.papers})
        }
        print(
            json.dumps(
                {
                    "input": str(result.input_root),
                    "output": str(result.output_root),
                    "manifest": str(result.manifest_path),
                    "catalog": str(result.catalog_path),
                    "source_pdfs": result.source_pdf_count,
                    "unique_papers": result.unique_paper_count,
                    "duplicate_pdfs": result.duplicate_pdf_count,
                    "fulltext_statuses": statuses,
                    "papers_with_registry_ids": sum(
                        bool(paper.registry_ids) for paper in result.papers
                    ),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if args.command == "corpus" and args.corpus_command == "catalog":
        catalog_path = write_corpus_catalog(args.corpus)
        print(json.dumps({"catalog": str(catalog_path)}, ensure_ascii=False, indent=2))
        return 0

    if args.command == "corpus" and args.corpus_command == "match":
        provider = OpenAICompatibleProvider(load_provider_config(args.config))
        result = match_user_corpus(
            args.corpus,
            args.trials,
            args.output,
            provider=provider,
            matched_at=datetime.now().astimezone(),
            top_k=args.top_k,
        )
        print(
            json.dumps(
                {
                    "output": str(result.output_root),
                    "results_json": str(result.results_json),
                    "results_csv": str(result.results_csv),
                    "papers": result.paper_count,
                    "completed": result.completed_count,
                    "failed": result.failed_count,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 1 if result.failed_count else 0

    if args.command == "publication" and args.publication_command == "import-pdf":
        pdf_path, fulltext_path, fulltext = import_publication_pdf(
            args.workspace,
            args.publication_key,
            args.pdf,
            replace=args.replace,
        )
        print(
            json.dumps(
                {
                    "pdf": str(pdf_path),
                    "fulltext": str(fulltext_path),
                    "status": fulltext.status.value,
                    "page_count": fulltext.page_count,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if args.command == "review" and args.review_command == "list":
        reviews = list_reviews(args.workspace)
        if args.queue == "actionable":
            reviews = tuple(
                review
                for review in reviews
                if review.review_priority is not ReviewPriority.LOW
                or review.decision is not LinkDecision.PENDING_REVIEW
            )
        elif args.queue != "all":
            selected_priority = ReviewPriority(args.queue.upper())
            reviews = tuple(
                review
                for review in reviews
                if review.review_priority is selected_priority
            )
        summaries = [
            {
                "review_key": review.review_key,
                "trial_id": review.trial_id,
                "publication_id": review.publication_id,
                "priority": review.review_priority.value,
                "result_detection_status": review.result_detection_status.value,
                "discovery_methods": list(review.discovery_methods),
                "decision": review.decision.value,
                "relationship": review.relationship.value,
                "comparison_eligible": review.comparison_eligible,
            }
            for review in reviews
        ]
        print(json.dumps(summaries, ensure_ascii=False, indent=2))
        return 0

    if args.command == "review" and args.review_command == "show":
        _print_review_context(args.workspace, args.review_key)
        return 0

    if args.command == "review" and args.review_command == "decide":
        interactive = any(
            value is None for value in (args.decision, args.reviewer, args.evidence)
        )
        decision = _prompt_enum(
            "Decision",
            args.decision,
            LinkDecision,
            excluded=frozenset({LinkDecision.PENDING_REVIEW}),
        )
        relationship = (
            _prompt_enum(
                "Relationship",
                args.relationship,
                PublicationRelationship,
                excluded=frozenset({PublicationRelationship.UNKNOWN}),
            )
            if decision is LinkDecision.CONFIRMED
            else PublicationRelationship.UNKNOWN
        )
        if decision is not LinkDecision.CONFIRMED and args.relationship is not None:
            supplied_relationship = _enum_value(
                args.relationship, PublicationRelationship
            )
            if supplied_relationship is not PublicationRelationship.UNKNOWN:
                raise ValueError(
                    "relationship can only be assigned to a confirmed link"
                )
        reviewer = _prompt_required("Reviewer", args.reviewer)
        evidence = _prompt_required("Evidence summary", args.evidence)
        notes = args.notes
        if interactive and notes is None:
            notes = input("Notes (optional): ").strip() or None

        completed = record_review_decision(
            args.workspace,
            args.review_key,
            decision=decision,
            relationship=relationship,
            reviewer=reviewer,
            reviewed_at=datetime.now().astimezone(),
            evidence_summary=evidence,
            notes=notes,
        )
        print(
            json.dumps(
                completed.model_dump(mode="json"),
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if args.command == "search" and args.search_command == "prepare":
        databases = (
            tuple(SearchDatabase(value.upper()) for value in args.database)
            if args.database
            else tuple(SearchDatabase)
        )
        plan_path, markdown_path, plan = prepare_search_plan(
            args.workspace,
            generated_at=datetime.now().astimezone(),
            databases=databases,
        )
        print(
            json.dumps(
                {
                    "plan": str(plan_path),
                    "markdown": str(markdown_path),
                    "trial_id": plan.trial_id,
                    "databases": sorted(
                        {item.database.value for item in plan.suggestions}
                    ),
                    "suggestions": len(plan.suggestions),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if args.command == "search" and args.search_command == "show":
        plan = load_search_plan(args.workspace)
        executions = load_search_executions(args.workspace)
        executions_by_suggestion: dict[str, list[object]] = {}
        for execution in executions:
            executions_by_suggestion.setdefault(execution.suggestion_id, []).append(
                execution
            )
        selected_database = (
            SearchDatabase(args.database.upper()) if args.database else None
        )
        rows = []
        for suggestion in plan.suggestions:
            recorded = executions_by_suggestion.get(suggestion.suggestion_id, [])
            if selected_database and suggestion.database is not selected_database:
                continue
            if args.pending and recorded:
                continue
            rows.append(
                {
                    **suggestion.model_dump(mode="json"),
                    "status": "PENDING" if not recorded else recorded[-1].status.value,
                    "execution_count": len(recorded),
                }
            )
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0

    if args.command == "search" and args.search_command == "record":
        execution = record_search_execution(
            args.workspace,
            args.suggestion_id,
            status=SearchExecutionStatus(args.status.upper()),
            searched_at=datetime.now().astimezone(),
            searched_by=args.searched_by,
            result_count=args.result_count,
            executed_query=args.executed_query,
            database_url=args.database_url,
            notes=args.notes,
            skip_reason=args.skip_reason,
        )
        print(
            json.dumps(
                execution.model_dump(mode="json"),
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if args.command == "search" and args.search_command == "add-publication":
        result = add_manual_publication_candidate(
            args.workspace,
            args.suggestion_id,
            title=args.title,
            publication_year=args.year,
            added_at=datetime.now().astimezone(),
            added_by=args.added_by,
            pmid=args.pmid,
            doi=args.doi,
            authors=tuple(args.author),
            journal=args.journal,
            source_url=args.url,
        )
        print(
            json.dumps(
                {
                    "publication": str(result.publication_path),
                    "publication_id": result.publication.publication_id,
                    "review": str(result.review_path),
                    "review_key": result.review.review_key,
                    "provenance": str(result.provenance_path),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if args.command == "comparison" and args.comparison_command == "prepare":
        preparation = prepare_comparison(args.workspace, args.review_key)
        print(
            json.dumps(
                {
                    "input": str(preparation.input_path),
                    "prompt": str(preparation.prompt_path),
                    "response_schema": str(preparation.response_schema_path),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if args.command == "comparison" and args.comparison_command == "import-result":
        destination, comparison_result = import_comparison_response(
            args.workspace,
            args.review_key,
            args.result,
            method=_enum_value(args.method, ComparisonMethod),
            assessor=args.assessor,
            assessed_at=datetime.now().astimezone(),
        )
        print(
            json.dumps(
                {
                    "comparison": str(destination),
                    "comparison_key": comparison_result.comparison_key,
                    "dimensions": len(comparison_result.dimensions),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if args.command == "comparison" and args.comparison_command == "run-ai":
        provider = OpenAICompatibleProvider(load_provider_config(args.config))
        result = run_ai_comparison(
            args.workspace,
            args.review_key,
            provider,
            assessed_at=datetime.now().astimezone(),
        )
        print(
            json.dumps(
                {
                    "comparison": str(result.comparison_path),
                    "report": str(result.report_path),
                    "provider_response": str(result.response_path),
                    "provider_usage": str(result.usage_path),
                    "assessor": result.comparison.assessor,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if args.command == "comparison" and args.comparison_command == "report":
        report = generate_comparison_report(args.workspace, args.review_key)
        print(
            json.dumps(
                {
                    "report": str(report.path),
                    "comparison_key": report.comparison.comparison_key,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if args.command == "comparison" and args.comparison_command == "regcheck":
        if args.regcheck_command == "prepare":
            result = prepare_regcheck_comparison(
                args.workspace, args.review_key, args.rubric
            )
            print(
                json.dumps(
                    {
                        "registration": str(result.registration_path),
                        "paper": str(result.paper_path),
                        "dimensions": str(result.dimensions_path),
                        "manifest": str(result.manifest_path),
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0

        if args.regcheck_command == "check-account":
            client = RegCheckClient.from_config(load_regcheck_config(args.config))
            print(json.dumps(client.list_reports(), ensure_ascii=False, indent=2))
            return 0

        if args.regcheck_command == "reconcile":
            if args.grace_seconds < 0:
                raise ValueError("--grace-seconds cannot be negative")
            snapshot_at = None
            if args.account_snapshot is not None:
                snapshot_path = args.account_snapshot
            else:
                client = RegCheckClient.from_config(load_regcheck_config(args.config))
                snapshot = client.list_reports()
                snapshot_at = datetime.now().astimezone()
                snapshot_directory = args.workspace_root.resolve() / "_regcheck"
                snapshot_directory.mkdir(parents=True, exist_ok=True)
                snapshot_path = snapshot_directory / (
                    "account-snapshot-"
                    + snapshot_at.strftime("%Y%m%dT%H%M%S%z")
                    + ".json"
                )
                temporary = snapshot_path.with_suffix(".json.tmp")
                temporary.write_text(
                    json.dumps(snapshot, ensure_ascii=False, indent=2, sort_keys=True)
                    + "\n",
                    encoding="utf-8",
                )
                temporary.replace(snapshot_path)
            result = reconcile_regcheck_submissions(
                args.workspace_root,
                snapshot_path,
                snapshot_at=snapshot_at,
                grace_seconds=args.grace_seconds,
                write=not args.dry_run,
            )
            states = {
                state.value: sum(item.state is state for item in result.items)
                for state in ReconciliationState
                if any(item.state is state for item in result.items)
            }
            print(
                json.dumps(
                    {
                        "summary": {
                            "snapshot": str(result.snapshot_path),
                            "snapshot_sha256": result.snapshot_sha256,
                            "snapshot_at": result.snapshot_at.isoformat(),
                            "remote_tasks": result.remote_count,
                            "dry_run": args.dry_run,
                            "states": states,
                        },
                        "pairs": [
                            {
                                "review_key": item.review_key,
                                "state": item.state.value,
                                "reason": item.reason,
                                "task_id": item.task_id,
                                "reconciliation": (
                                    str(item.reconciliation_path)
                                    if item.reconciliation_path
                                    else None
                                ),
                            }
                            for item in result.items
                        ],
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0

        if args.regcheck_command == "delete-all":
            if not args.confirm_delete_all:
                raise ValueError("delete-all requires --confirm-delete-all")
            client = RegCheckClient.from_config(load_regcheck_config(args.config))
            listing = client.list_reports()
            if isinstance(listing, list):
                records = listing
            elif isinstance(listing, dict):
                records = next(
                    (
                        value
                        for key in ("reports", "tasks", "items", "data")
                        if isinstance((value := listing.get(key)), list)
                    ),
                    None,
                )
                if records is None:
                    raise ValueError("RegCheck report listing has an unknown shape")
            else:
                raise ValueError("RegCheck report listing has an unknown shape")
            task_ids = []
            for record in records:
                if not isinstance(record, dict):
                    raise TypeError("RegCheck report listing contains a non-object")
                task_id = record.get("task_id")
                if not isinstance(task_id, str):
                    raise TypeError("RegCheck report listing contains no task_id")
                task_ids.append(task_id)
            if len(task_ids) != len(set(task_ids)):
                raise ValueError("RegCheck report listing contains duplicate task IDs")
            deleted = []
            for task_id in task_ids:
                client.delete_report(task_id)
                deleted.append(task_id)
            print(
                json.dumps(
                    {"deleted_count": len(deleted), "task_ids": deleted},
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0

        if args.regcheck_command in {"submit", "collect"}:
            client = RegCheckClient.from_config(load_regcheck_config(args.config))
            if args.regcheck_command == "submit":
                result = submit_regcheck_comparison(
                    args.workspace, args.review_key, client
                )
                print(
                    json.dumps(
                        {
                            "task_id": result.task_id,
                            "submission": str(result.submission_path),
                            "reused": result.reused,
                        },
                        ensure_ascii=False,
                        indent=2,
                    )
                )
                return 0
            result = collect_regcheck_comparison(
                args.workspace,
                args.review_key,
                client,
                task_id=args.task_id,
            )
            print(
                json.dumps(
                    {
                        "task_id": result.task_id,
                        "state": result.state,
                        "status": str(result.status_path),
                        "provider_report": (
                            str(result.provider_report_path)
                            if result.provider_report_path
                            else None
                        ),
                        "comparison": (
                            str(result.comparison_path)
                            if result.comparison_path
                            else None
                        ),
                        "report": str(result.report_path)
                        if result.report_path
                        else None,
                        "cost_total_usd": result.cost_total_usd,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0

        if args.regcheck_command == "run-batch":
            pairs = discover_regcheck_pairs(args.workspace_root)
            if args.reconciled_only and args.phase != "submit":
                raise ValueError("--reconciled-only can only be used with submit")
            if args.delay_seconds < 0:
                raise ValueError("--delay-seconds cannot be negative")
            if args.phase in {"submit", "collect"} and args.config is None:
                raise ValueError(f"RegCheck batch {args.phase} requires --config")
            client = (
                RegCheckClient.from_config(load_regcheck_config(args.config))
                if args.config is not None
                else None
            )
            rows = []
            for index, (workspace, review_key) in enumerate(pairs, start=1):
                try:
                    if args.phase == "prepare":
                        result = prepare_regcheck_comparison(
                            workspace, review_key, args.rubric
                        )
                        rows.append(
                            {
                                "review_key": review_key,
                                "state": "READY_TO_SUBMIT",
                                "artifact": str(result.manifest_path),
                            }
                        )
                    elif args.phase == "submit":
                        assert client is not None
                        if (
                            args.reconciled_only
                            and load_reconciliation_state(workspace, review_key)
                            is not ReconciliationState.SAFE_TO_RETRY
                        ):
                            rows.append(
                                {
                                    "review_key": review_key,
                                    "state": "SKIPPED_NOT_RECONCILED",
                                }
                            )
                            print(
                                f"[{index}/{len(pairs)}] SKIPPED_NOT_RECONCILED "
                                f"{review_key}",
                                file=sys.stderr,
                                flush=True,
                            )
                            continue
                        result = submit_regcheck_comparison(
                            workspace,
                            review_key,
                            client,
                            allow_reconciled_retry=args.reconciled_only,
                        )
                        rows.append(
                            {
                                "review_key": review_key,
                                "state": "SUBMITTED",
                                "task_id": result.task_id,
                                "reused": result.reused,
                            }
                        )
                    else:
                        assert client is not None
                        result = collect_regcheck_comparison(
                            workspace, review_key, client
                        )
                        rows.append(
                            {
                                "review_key": review_key,
                                "state": result.state,
                                "task_id": result.task_id,
                                "cost_total_usd": result.cost_total_usd,
                            }
                        )
                except (OSError, TypeError, ValueError, RegCheckError) as exc:
                    rows.append(
                        {
                            "review_key": review_key,
                            "state": "ERROR",
                            "error": str(exc),
                        }
                    )
                print(
                    f"[{index}/{len(pairs)}] {rows[-1]['state']} {review_key}",
                    file=sys.stderr,
                    flush=True,
                )
                if (
                    args.phase == "submit"
                    and index < len(pairs)
                    and rows[-1]["state"] != "SKIPPED_NOT_RECONCILED"
                    and args.delay_seconds
                ):
                    time.sleep(args.delay_seconds)
            states = {
                state: sum(row["state"] == state for row in rows)
                for state in sorted({str(row["state"]) for row in rows})
            }
            total_cost = sum(
                float(row["cost_total_usd"])
                for row in rows
                if row.get("cost_total_usd") is not None
            )
            print(
                json.dumps(
                    {
                        "summary": {
                            "generated_at": datetime.now().astimezone().isoformat(),
                            "pairs": len(rows),
                            "states": states,
                            "reported_cost_total_usd": total_cost,
                        },
                        "pairs": rows,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 1 if any(row["state"] == "ERROR" for row in rows) else 0

    if args.command == "status":
        status = inspect_workspace(
            args.workspace,
            include_low_priority=args.all,
        )
        search_progress = inspect_search_progress(args.workspace)
        print(
            json.dumps(
                {
                    "summary": {
                        "total_candidates": status.total_candidates,
                        "displayed_candidates": status.displayed_candidates,
                        "priority_counts": status.priority_counts,
                        "stage_counts": status.stage_counts,
                        "manual_search": {
                            "stage": search_progress.stage,
                            "total_suggestions": search_progress.total_suggestions,
                            "completed_suggestions": (
                                search_progress.completed_suggestions
                            ),
                            "pending_suggestions": search_progress.pending_suggestions,
                            "suggested_commands": list(
                                search_progress.suggested_commands
                            ),
                        },
                    },
                    "candidates": [
                        {
                            "review_key": candidate.review_key,
                            "trial_id": candidate.trial_id,
                            "publication_id": candidate.publication_id,
                            "priority": candidate.priority.value,
                            "stage": candidate.stage.value,
                            "next_action": candidate.next_action.value,
                            "detail": candidate.detail,
                            "suggested_commands": list(
                                suggested_commands(args.workspace, candidate)
                            ),
                        }
                        for candidate in status.candidates
                    ],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    raise RuntimeError(f"unsupported command: {args.command}")


def entrypoint(argv: Sequence[str] | None = None) -> int:
    """Run the user-facing CLI with concise handling for expected failures."""

    try:
        return main(argv)
    except KeyboardInterrupt:
        print("error: interrupted", file=sys.stderr)
        return 130
    except (
        OSError,
        TypeError,
        ValueError,
        ProviderError,
        RegCheckError,
        TrialScoutRunError,
    ) as exc:
        if os.environ.get("TRIAL_PIPELINE_DEBUG"):
            raise
        print(f"error: {exc}", file=sys.stderr)
        print(
            "Set TRIAL_PIPELINE_DEBUG=1 to show the Python traceback.",
            file=sys.stderr,
        )
        return 1
