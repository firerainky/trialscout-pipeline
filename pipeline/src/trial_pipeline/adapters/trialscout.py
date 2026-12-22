"""Convert TrialScout live-run payloads into pipeline models."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from trial_pipeline.models import (
    ArmRole,
    EnrollmentType,
    OrganizationRole,
    OutcomeRole,
    Publication,
    PublicationIdentifier,
    PublicationIdentifierType,
    PublicationSource,
    PublicationSourceType,
    RegisteredOutcome,
    RegistrationSource,
    RegistrationSourceType,
    RegistryIdentifier,
    ResultDetectionStatus,
    StudyArm,
    TrialDates,
    TrialDesign,
    TrialEnrollment,
    TrialIntervention,
    TrialInvestigator,
    TrialOrganization,
    TrialPopulation,
    TrialRegistration,
    TrialSummary,
)


@dataclass(frozen=True)
class TrialScoutPublicationCandidate:
    publication: Publication
    discovery_methods: tuple[str, ...]
    result_detection_status: ResultDetectionStatus
    result_detection_reason: str | None = None
    result_detection_error: str | None = None


def _required_text(value: Any, field_name: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError(f"{field_name} is required")
    return text


def _optional_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _text_values(value: Any) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        return ()
    return tuple(text for item in value if (text := _optional_text(item)))


def _first_mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _normalize_partial_date(value: Any, field_name: str) -> str | None:
    if value is None:
        return None

    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()

    text = _optional_text(value)
    if text is None:
        return None

    if re.fullmatch(r"\d{4}(?:-\d{2})?(?:-\d{2})?", text):
        return text

    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"invalid {field_name}: {text}") from exc
    return parsed.date().isoformat()


def _optional_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().casefold()
        if normalized in {"true", "yes", "y", "1"}:
            return True
        if normalized in {"false", "no", "n", "0"}:
            return False
    return None


def _enrollment_type(value: Any) -> EnrollmentType:
    normalized = str(value or "").strip().casefold()
    if normalized == "actual":
        return EnrollmentType.ACTUAL
    if normalized in {"anticipated", "planned", "target"}:
        return EnrollmentType.ANTICIPATED
    return EnrollmentType.UNKNOWN


def _arm_role(value: Any) -> ArmRole:
    normalized = re.sub(r"[\s-]+", "_", str(value or "").strip()).upper()
    aliases = {
        "EXPERIMENTAL": ArmRole.EXPERIMENTAL,
        "ACTIVE_COMPARATOR": ArmRole.ACTIVE_COMPARATOR,
        "PLACEBO_COMPARATOR": ArmRole.PLACEBO_COMPARATOR,
        "NO_INTERVENTION": ArmRole.NO_INTERVENTION,
    }
    return aliases.get(normalized, ArmRole.OTHER)


def _parse_retrieved_at(value: Any) -> datetime:
    text = _required_text(value, "processedAt")
    parsed = datetime.fromisoformat(text)

    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("processedAt must include a timezone")

    return parsed


def _parse_publication_date(value: Any) -> tuple[int, date | None]:
    text = _required_text(value, "publicationDate")

    year_match = re.fullmatch(r"(\d{4})(?:-\d{2})?(?:-\d{2})?", text)
    if year_match is None:
        raise ValueError(f"invalid publicationDate: {text}")

    year = int(year_match.group(1))
    exact_date = date.fromisoformat(text) if len(text) == 10 else None
    return year, exact_date


def _parse_authors(value: Any) -> tuple[str, ...]:
    if isinstance(value, list):
        return tuple(str(item).strip() for item in value if str(item).strip())

    if isinstance(value, str):
        return tuple(part.strip() for part in value.split(",") if part.strip())

    return ()


def _unique_text_values(*values: Any) -> tuple[str, ...]:
    normalized: list[str] = []
    seen: set[str] = set()
    for value in values:
        for text in _text_values(value):
            key = text.casefold()
            if key not in seen:
                normalized.append(text)
                seen.add(key)
    return tuple(normalized)


def _publication_lookup_key(row: dict[str, Any]) -> str | None:
    publication_id = _optional_text(row.get("publicationId"))
    if publication_id is not None:
        return publication_id.casefold()

    pmid = _optional_text(row.get("pmid"))
    if pmid is not None:
        return f"pmid:{pmid}".casefold()

    doi = _optional_text(row.get("doi"))
    publication = row.get("publication")
    if doi is None and isinstance(publication, dict):
        doi = _optional_text(publication.get("doi"))
    if doi is not None:
        return f"doi:{doi}".casefold()
    local_paper_key = _optional_text(row.get("localPaperKey"))
    return (
        f"local:{local_paper_key}".casefold() if local_paper_key is not None else None
    )


def _detection_results_by_identifier(
    payload: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    rows = payload.get("detectionResults")
    if rows is None:
        return {}
    if not isinstance(rows, list):
        raise TypeError("payload.detectionResults must be an array or null")

    results: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        key = _publication_lookup_key(row)
        if key is None:
            continue
        if key in results:
            raise ValueError(f"duplicate detection result for publication {key}")
        results[key] = row
    return results


def _failed_result_identifiers(payload: dict[str, Any]) -> set[str]:
    rows = payload.get("failedResultDiscoveries")
    if rows is None:
        return set()
    if not isinstance(rows, list):
        raise TypeError("payload.failedResultDiscoveries must be an array or null")
    identifiers: set[str] = set()
    for value in rows:
        identifier = _optional_text(value)
        if identifier is None:
            continue
        if ":" not in identifier and identifier.isdigit():
            identifier = f"pmid:{identifier}"
        identifiers.add(identifier.casefold())
    return identifiers


def _candidate_from_trialscout(
    publication_row: dict[str, Any],
    *,
    retrieved_at: datetime,
    detection: dict[str, Any] | None,
    failed_result_identifiers: set[str],
) -> TrialScoutPublicationCandidate:
    publication = _publication_from_trialscout(
        publication_row,
        retrieved_at=retrieved_at,
    )
    discovery_methods = _unique_text_values(
        publication_row.get("sources"),
        detection.get("sources") if detection else None,
    ) or ("TrialScout publication discovery",)

    publication_key = _publication_lookup_key(publication_row)
    if detection is None:
        if publication_key is not None and publication_key in failed_result_identifiers:
            return TrialScoutPublicationCandidate(
                publication=publication,
                discovery_methods=discovery_methods,
                result_detection_status=ResultDetectionStatus.EVALUATION_FAILED,
                result_detection_error="TrialScout result detection failed",
            )
        return TrialScoutPublicationCandidate(
            publication=publication,
            discovery_methods=discovery_methods,
            result_detection_status=ResultDetectionStatus.NOT_EVALUATED,
        )

    if detection.get("success") is not True:
        return TrialScoutPublicationCandidate(
            publication=publication,
            discovery_methods=discovery_methods,
            result_detection_status=ResultDetectionStatus.EVALUATION_FAILED,
            result_detection_error=(
                _optional_text(detection.get("error"))
                or "TrialScout result detection failed"
            ),
        )

    result = _first_mapping(detection.get("result"))
    has_results = result.get("hasResults")
    if not isinstance(has_results, bool):
        has_results = detection.get("hasResults")
    if not isinstance(has_results, bool):
        return TrialScoutPublicationCandidate(
            publication=publication,
            discovery_methods=discovery_methods,
            result_detection_status=ResultDetectionStatus.EVALUATION_FAILED,
            result_detection_error=(
                "successful TrialScout result detection omitted hasResults"
            ),
        )

    return TrialScoutPublicationCandidate(
        publication=publication,
        discovery_methods=discovery_methods,
        result_detection_status=(
            ResultDetectionStatus.LIKELY_RESULTS
            if has_results
            else ResultDetectionStatus.NOT_RESULTS
        ),
        result_detection_reason=_optional_text(
            result.get("reason") or detection.get("reason")
        ),
    )


def _structured_outcomes(
    values: Any,
    role: OutcomeRole,
) -> list[RegisteredOutcome]:
    if not isinstance(values, list):
        return []

    outcomes: list[RegisteredOutcome] = []

    for value in values:
        if isinstance(value, str):
            measure = value.strip()
            description = None
            timeframe = None
            measurement_method = None
            instrument = None
        elif isinstance(value, dict):
            measure = _optional_text(
                value.get("measure") or value.get("name") or value.get("outcome")
            )
            description = _optional_text(value.get("description"))
            timeframe = _optional_text(value.get("timeFrame") or value.get("timeframe"))
            measurement_method = _optional_text(
                value.get("measurementMethod") or value.get("method")
            )
            instrument = _optional_text(value.get("instrument"))
        else:
            continue

        if measure:
            outcomes.append(
                RegisteredOutcome(
                    role=role,
                    measure=measure,
                    description=description,
                    timeframe=timeframe,
                    measurement_method=measurement_method,
                    instrument=instrument,
                )
            )

    return outcomes


def _csv_primary_outcomes(trial: dict[str, Any]) -> list[RegisteredOutcome]:
    csv_fields = trial.get("csvFields")
    if not isinstance(csv_fields, dict):
        return []

    raw = _optional_text(csv_fields.get("Registered primary outcome(s)"))
    if not raw:
        return []

    return [
        RegisteredOutcome(
            role=OutcomeRole.PRIMARY,
            measure=measure,
        )
        for part in raw.split(";")
        if (measure := part.strip())
    ]


def _registry_identifiers(
    trial: dict[str, Any], trial_id: str, registry: str
) -> tuple[RegistryIdentifier, ...]:
    identifiers = [RegistryIdentifier(id=trial_id, registry=registry, is_primary=True)]
    seen = {trial_id.casefold()}

    secondary_ids = trial.get("secondaryIds")
    if not isinstance(secondary_ids, list):
        return tuple(identifiers)

    for item in secondary_ids:
        if isinstance(item, dict):
            identifier = _optional_text(item.get("id"))
            issuing_registry = _optional_text(
                item.get("registry") or item.get("issuingAuthority")
            )
        else:
            identifier = _optional_text(item)
            issuing_registry = None

        if identifier is None or identifier.casefold() in seen:
            continue

        identifiers.append(
            RegistryIdentifier(
                id=identifier,
                registry=issuing_registry or "Secondary registry",
            )
        )
        seen.add(identifier.casefold())

    return tuple(identifiers)


def _trial_design(trial: dict[str, Any]) -> TrialDesign:
    design = _first_mapping(trial.get("design"))
    raw_phases = trial.get("phases")
    phases = _text_values(raw_phases)
    if not phases:
        phase = _optional_text(trial.get("phase"))
        phases = (phase,) if phase else ()

    return TrialDesign(
        study_type=_optional_text(trial.get("studyType")),
        phases=phases,
        allocation=_optional_text(design.get("allocation")),
        intervention_model=_optional_text(
            design.get("interventionModel") or design.get("assignment")
        ),
        masking=_optional_text(design.get("masking")),
        primary_purpose=_optional_text(design.get("primaryPurpose")),
        description=_optional_text(design.get("description")),
        is_randomized=_optional_bool(design.get("isRandomized")),
        number_of_arms=design.get("numberOfArms")
        if isinstance(design.get("numberOfArms"), int)
        and not isinstance(design.get("numberOfArms"), bool)
        else None,
    )


def _trial_enrollment(trial: dict[str, Any]) -> TrialEnrollment | None:
    enrollment = _first_mapping(trial.get("enrollmentInfo"))
    count = enrollment.get("count")
    if isinstance(count, str) and count.strip().isdigit():
        count = int(count.strip())
    if not isinstance(count, int) or isinstance(count, bool):
        return None
    return TrialEnrollment(
        count=count,
        enrollment_type=_enrollment_type(enrollment.get("type")),
    )


def _trial_dates(trial: dict[str, Any]) -> TrialDates:
    return TrialDates(
        registration=_normalize_partial_date(
            trial.get("registrationDate"), "trial.registrationDate"
        ),
        start=_normalize_partial_date(trial.get("startDate"), "trial.startDate"),
        primary_completion=_normalize_partial_date(
            trial.get("primaryCompletionDate"), "trial.primaryCompletionDate"
        ),
        completion=_normalize_partial_date(
            trial.get("completionDate"), "trial.completionDate"
        ),
        last_update=_normalize_partial_date(
            trial.get("lastUpdate"), "trial.lastUpdate"
        ),
    )


def _trial_interventions(value: Any) -> tuple[TrialIntervention, ...]:
    if not isinstance(value, list):
        return ()

    interventions: list[TrialIntervention] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        name = _optional_text(item.get("name"))
        if name is None:
            continue
        interventions.append(
            TrialIntervention(
                name=name,
                intervention_type=_optional_text(item.get("type")),
                description=_optional_text(item.get("description")),
                arm_labels=_text_values(item.get("armLabels")),
            )
        )
    return tuple(interventions)


def _study_arms(value: Any) -> tuple[StudyArm, ...]:
    if not isinstance(value, list):
        return ()

    arms: list[StudyArm] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        label = _optional_text(item.get("label"))
        if label is None:
            continue
        arms.append(
            StudyArm(
                label=label,
                role=_arm_role(item.get("type") or item.get("role")),
                description=_optional_text(item.get("description")),
                intervention_names=_text_values(item.get("interventionNames")),
            )
        )
    return tuple(arms)


def _trial_organizations(trial: dict[str, Any]) -> tuple[TrialOrganization, ...]:
    organizations: list[TrialOrganization] = []
    seen: set[tuple[str, OrganizationRole]] = set()

    def append(name: Any, role: OrganizationRole, country: Any = None) -> None:
        normalized_name = _optional_text(name)
        if normalized_name is None:
            return
        key = (normalized_name.casefold(), role)
        if key in seen:
            return
        organizations.append(
            TrialOrganization(
                name=normalized_name,
                role=role,
                country=_optional_text(country),
            )
        )
        seen.add(key)

    organization = _first_mapping(trial.get("organization"))
    append(
        organization.get("fullName"),
        OrganizationRole.SPONSOR,
        organization.get("country"),
    )
    append(trial.get("leadSponsorName"), OrganizationRole.SPONSOR)

    for name in _text_values(trial.get("collaboratorNames")):
        append(name, OrganizationRole.COLLABORATOR)
    for name in _text_values(trial.get("fundingSources")):
        append(name, OrganizationRole.FUNDER)

    return tuple(organizations)


def _trial_investigators(trial: dict[str, Any]) -> tuple[TrialInvestigator, ...]:
    investigators: list[TrialInvestigator] = []
    seen: set[str] = set()

    def append(name: Any, role: Any = None) -> None:
        normalized_name = _optional_text(name)
        if normalized_name is None or normalized_name.casefold() in seen:
            return
        investigators.append(
            TrialInvestigator(
                name=normalized_name,
                role=_optional_text(role),
            )
        )
        seen.add(normalized_name.casefold())

    append(trial.get("investigatorFullName"), trial.get("investigatorType"))
    for name in _text_values(trial.get("principalInvestigators")):
        append(name, "Principal investigator")

    return tuple(investigators)


def _trial_countries(trial: dict[str, Any]) -> tuple[str, ...]:
    countries = list(_text_values(trial.get("countries")))
    country = _optional_text(trial.get("country"))
    organization = _first_mapping(trial.get("organization"))
    organization_country = _optional_text(organization.get("country"))

    for candidate in (country, organization_country):
        if candidate and candidate.casefold() not in {
            item.casefold() for item in countries
        }:
            countries.append(candidate)
    return tuple(countries)


def _registration_from_trial(
    trial: dict[str, Any],
    *,
    source_file: str,
    retrieved_at: datetime,
) -> TrialRegistration:
    trial_id = _required_text(
        trial.get("trialId") or trial.get("nctId"),
        "trial.trialId",
    )
    registry = _required_text(
        trial.get("registryName") or trial.get("registryType"),
        "trial.registryName",
    )

    outcomes = _structured_outcomes(
        trial.get("primaryOutcomes"),
        OutcomeRole.PRIMARY,
    )
    outcomes.extend(
        _structured_outcomes(
            trial.get("secondaryOutcomes"),
            OutcomeRole.SECONDARY,
        )
    )

    if not outcomes:
        outcomes.extend(_csv_primary_outcomes(trial))

    source_type = (
        RegistrationSourceType.CSV_ROW
        if str(trial.get("source", "")).casefold() == "csv"
        else RegistrationSourceType.REGISTRY_API
    )

    return TrialRegistration(
        trial_id=trial_id,
        registry=registry,
        registry_ids=_registry_identifiers(trial, trial_id, registry),
        brief_title=_required_text(
            trial.get("briefTitle") or trial.get("officialTitle"),
            "trial.briefTitle",
        ),
        official_title=_optional_text(trial.get("officialTitle")),
        acronym=_optional_text(trial.get("acronym")),
        summary=TrialSummary(
            brief=_optional_text(trial.get("briefSummary")),
            detailed=_optional_text(trial.get("detailedDescription")),
        ),
        conditions=_text_values(trial.get("conditions")),
        countries=_trial_countries(trial),
        design=_trial_design(trial),
        enrollment=_trial_enrollment(trial),
        dates=_trial_dates(trial),
        status=_optional_text(trial.get("overallStatus")),
        interventions=_trial_interventions(trial.get("interventions")),
        arms=_study_arms(trial.get("arms")),
        population=TrialPopulation(
            sex=_optional_text(trial.get("sex")),
            minimum_age=_optional_text(trial.get("minimumAge")),
            maximum_age=_optional_text(trial.get("maximumAge")),
            healthy_volunteers=_optional_bool(trial.get("healthyVolunteers")),
            eligibility_criteria=_optional_text(trial.get("eligibilityCriteria")),
        ),
        organizations=_trial_organizations(trial),
        investigators=_trial_investigators(trial),
        outcomes=tuple(outcomes),
        source=RegistrationSource(
            source_type=source_type,
            source_file=source_file,
            retrieved_at=retrieved_at,
        ),
    )


def _publication_from_trialscout(
    publication: dict[str, Any],
    *,
    retrieved_at: datetime,
) -> Publication:
    pmid = _optional_text(publication.get("pmid"))
    doi = _optional_text(publication.get("doi"))
    local_paper_key = _optional_text(publication.get("localPaperKey"))

    identifiers: list[PublicationIdentifier] = []

    if pmid:
        identifiers.append(
            PublicationIdentifier(
                identifier_type=PublicationIdentifierType.PMID,
                value=pmid,
                is_primary=True,
            )
        )

    if doi:
        identifiers.append(
            PublicationIdentifier(
                identifier_type=PublicationIdentifierType.DOI,
                value=doi,
                is_primary=not pmid,
            )
        )

    if local_paper_key:
        identifiers.append(
            PublicationIdentifier(
                identifier_type=PublicationIdentifierType.MANUAL,
                value=f"local:{local_paper_key}",
                is_primary=not identifiers,
            )
        )

    if not identifiers:
        raise ValueError("publication must contain a PMID, DOI, or local paper key")

    if publication.get("publicationDate") is not None:
        publication_year, publication_date = _parse_publication_date(
            publication.get("publicationDate")
        )
    elif local_paper_key and isinstance(publication.get("publicationYear"), int):
        publication_year = publication["publicationYear"]
        publication_date = None
    else:
        raise ValueError("publication must contain publicationDate or publicationYear")

    return Publication(
        identifiers=tuple(identifiers),
        title=_required_text(publication.get("title"), "publication.title"),
        abstract=_optional_text(publication.get("abstract")),
        authors=_parse_authors(publication.get("authors")),
        journal=_optional_text(publication.get("journal")),
        publication_year=publication_year,
        publication_date=publication_date,
        source=PublicationSource(
            source_type=(
                PublicationSourceType.PUBMED
                if pmid
                else (
                    PublicationSourceType.CROSSREF
                    if doi
                    else PublicationSourceType.USER_UPLOAD
                )
            ),
            retrieved_at=retrieved_at,
        ),
    )


def _payload_to_models(
    payload: dict[str, Any],
    *,
    source_file: str,
) -> tuple[TrialRegistration, tuple[TrialScoutPublicationCandidate, ...]]:
    """Convert one TrialScout live-run JSON payload."""

    retrieved_at = _parse_retrieved_at(payload.get("processedAt"))

    trial_data = payload.get("trial")
    if not isinstance(trial_data, dict):
        raise TypeError("payload.trial must be an object")

    registration = _registration_from_trial(
        trial_data,
        source_file=source_file,
        retrieved_at=retrieved_at,
    )

    publication_rows = payload.get("publications")
    if not isinstance(publication_rows, list):
        raise TypeError("payload.publications must be an array")

    detections = _detection_results_by_identifier(payload)
    failed_result_identifiers = _failed_result_identifiers(payload)
    candidates = tuple(
        _candidate_from_trialscout(
            publication_row,
            retrieved_at=retrieved_at,
            detection=detections.get(_publication_lookup_key(publication_row) or ""),
            failed_result_identifiers=failed_result_identifiers,
        )
        for publication_row in publication_rows
        if isinstance(publication_row, dict)
    )

    return registration, candidates


def load_trialscout_live_payload(
    source_path: Path,
) -> tuple[TrialRegistration, tuple[TrialScoutPublicationCandidate, ...]]:
    """Read and convert one TrialScout live-run JSON file."""

    resolved_path = source_path.resolve()

    try:
        raw = resolved_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"could not read TrialScout payload: {resolved_path}") from exc

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid TrialScout JSON: {resolved_path}") from exc

    if not isinstance(payload, dict):
        raise TypeError("TrialScout JSON root must be an object")

    return _payload_to_models(
        payload,
        source_file=str(resolved_path),
    )
