"""Read-only workspace workflow status and next-action guidance."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from shlex import join as shell_join

from .comparison import load_comparison
from .fulltext import load_publication_fulltext
from .models import (
    RESULTS_RELATIONSHIPS,
    FullTextStatus,
    LinkDecision,
    ReviewPriority,
    TrialPublicationReview,
    make_storage_key,
)
from .review import list_reviews


class WorkflowStage(StrEnum):
    AWAITING_LINK_REVIEW = "AWAITING_LINK_REVIEW"
    LINK_UNCERTAIN = "LINK_UNCERTAIN"
    LINK_REJECTED = "LINK_REJECTED"
    LINKED_NON_RESULTS = "LINKED_NON_RESULTS"
    FULLTEXT_REQUIRED = "FULLTEXT_REQUIRED"
    FULLTEXT_UNUSABLE = "FULLTEXT_UNUSABLE"
    READY_FOR_COMPARISON = "READY_FOR_COMPARISON"
    REPORT_REQUIRED = "REPORT_REQUIRED"
    COMPLETE = "COMPLETE"


class NextAction(StrEnum):
    REVIEW_CANDIDATE = "REVIEW_CANDIDATE"
    RESOLVE_UNCERTAIN_LINK = "RESOLVE_UNCERTAIN_LINK"
    IMPORT_PDF = "IMPORT_PDF"
    REPLACE_OR_OCR_PDF = "REPLACE_OR_OCR_PDF"
    RUN_COMPARISON = "RUN_COMPARISON"
    GENERATE_REPORT = "GENERATE_REPORT"
    NONE = "NONE"


@dataclass(frozen=True)
class CandidateWorkflowStatus:
    review_key: str
    trial_id: str
    publication_id: str
    priority: ReviewPriority
    stage: WorkflowStage
    next_action: NextAction
    detail: str | None = None


@dataclass(frozen=True)
class WorkspaceWorkflowStatus:
    total_candidates: int
    displayed_candidates: int
    priority_counts: dict[str, int]
    stage_counts: dict[str, int]
    candidates: tuple[CandidateWorkflowStatus, ...]


def suggested_commands(
    workspace: Path,
    candidate: CandidateWorkflowStatus,
) -> tuple[str, ...]:
    """Return copyable CLI commands for the candidate's next human action."""

    base = ("uv", "run", "trial-pipeline")
    workspace_args = ("--workspace", str(workspace.resolve()))
    review_args = (candidate.review_key, *workspace_args)
    publication_key = make_storage_key(candidate.publication_id)

    if candidate.next_action in {
        NextAction.REVIEW_CANDIDATE,
        NextAction.RESOLVE_UNCERTAIN_LINK,
    }:
        return (
            shell_join((*base, "review", "show", *review_args)),
            shell_join((*base, "review", "decide", *review_args)),
        )
    if candidate.next_action is NextAction.IMPORT_PDF:
        return (
            shell_join(
                (
                    *base,
                    "publication",
                    "import-pdf",
                    publication_key,
                    "--pdf",
                    "/absolute/path/to/paper.pdf",
                    *workspace_args,
                )
            ),
        )
    if candidate.next_action is NextAction.REPLACE_OR_OCR_PDF:
        return (
            shell_join(
                (
                    *base,
                    "publication",
                    "import-pdf",
                    publication_key,
                    "--pdf",
                    "/absolute/path/to/ocr-corrected-paper.pdf",
                    *workspace_args,
                    "--replace",
                )
            ),
        )
    if candidate.next_action is NextAction.RUN_COMPARISON:
        return (
            shell_join(
                (
                    *base,
                    "comparison",
                    "run-ai",
                    *review_args,
                    "--config",
                    "configs/provider.toml",
                )
            ),
        )
    if candidate.next_action is NextAction.GENERATE_REPORT:
        return (shell_join((*base, "comparison", "report", *review_args)),)
    return ()


def _candidate_workflow_status(
    workspace: Path,
    review: TrialPublicationReview,
) -> CandidateWorkflowStatus:
    common = {
        "review_key": review.review_key,
        "trial_id": review.trial_id,
        "publication_id": review.publication_id,
        "priority": review.review_priority,
    }

    if review.decision is LinkDecision.PENDING_REVIEW:
        return CandidateWorkflowStatus(
            **common,
            stage=WorkflowStage.AWAITING_LINK_REVIEW,
            next_action=NextAction.REVIEW_CANDIDATE,
        )
    if review.decision is LinkDecision.UNCERTAIN:
        return CandidateWorkflowStatus(
            **common,
            stage=WorkflowStage.LINK_UNCERTAIN,
            next_action=NextAction.RESOLVE_UNCERTAIN_LINK,
        )
    if review.decision is LinkDecision.REJECTED:
        return CandidateWorkflowStatus(
            **common,
            stage=WorkflowStage.LINK_REJECTED,
            next_action=NextAction.NONE,
        )
    if review.relationship not in RESULTS_RELATIONSHIPS:
        return CandidateWorkflowStatus(
            **common,
            stage=WorkflowStage.LINKED_NON_RESULTS,
            next_action=NextAction.NONE,
        )

    resolved_workspace = workspace.resolve()
    comparison_directory = resolved_workspace / "comparisons" / review.review_key
    comparison_path = comparison_directory / "comparison.json"
    if comparison_path.exists():
        load_comparison(resolved_workspace, review.review_key)
        report_path = comparison_directory / "report.md"
        if report_path.exists():
            return CandidateWorkflowStatus(
                **common,
                stage=WorkflowStage.COMPLETE,
                next_action=NextAction.NONE,
            )
        return CandidateWorkflowStatus(
            **common,
            stage=WorkflowStage.REPORT_REQUIRED,
            next_action=NextAction.GENERATE_REPORT,
        )

    publication_key = make_storage_key(review.publication_id)
    fulltext_path = (
        resolved_workspace / "publications" / publication_key / "fulltext.json"
    )
    if not fulltext_path.exists():
        return CandidateWorkflowStatus(
            **common,
            stage=WorkflowStage.FULLTEXT_REQUIRED,
            next_action=NextAction.IMPORT_PDF,
        )

    fulltext = load_publication_fulltext(resolved_workspace, publication_key)
    if fulltext.status not in {FullTextStatus.OK, FullTextStatus.PARTIAL}:
        return CandidateWorkflowStatus(
            **common,
            stage=WorkflowStage.FULLTEXT_UNUSABLE,
            next_action=NextAction.REPLACE_OR_OCR_PDF,
            detail=f"full-text status is {fulltext.status.value}",
        )
    return CandidateWorkflowStatus(
        **common,
        stage=WorkflowStage.READY_FOR_COMPARISON,
        next_action=NextAction.RUN_COMPARISON,
        detail=f"full-text status is {fulltext.status.value}",
    )


def inspect_workspace(
    workspace: Path,
    *,
    include_low_priority: bool = False,
) -> WorkspaceWorkflowStatus:
    """Inspect all candidate records without modifying the workspace."""

    reviews = list_reviews(workspace)
    selected = tuple(
        review
        for review in reviews
        if include_low_priority
        or review.review_priority is not ReviewPriority.LOW
        or review.decision is not LinkDecision.PENDING_REVIEW
    )
    candidates = tuple(
        _candidate_workflow_status(workspace, review) for review in selected
    )
    priority_counts = Counter(review.review_priority.value for review in reviews)
    stage_counts = Counter(candidate.stage.value for candidate in candidates)
    return WorkspaceWorkflowStatus(
        total_candidates=len(reviews),
        displayed_candidates=len(candidates),
        priority_counts=dict(sorted(priority_counts.items())),
        stage_counts=dict(sorted(stage_counts.items())),
        candidates=candidates,
    )
