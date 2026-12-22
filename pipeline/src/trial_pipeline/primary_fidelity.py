"""Import the curated PRIMARY_FIDELITY trial-publication corpus."""

from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import UTC, date, datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from pypdf import PdfReader

from .fulltext import import_publication_pdf
from .models import (
    ArmRole,
    EnrollmentType,
    LinkDecision,
    OrganizationRole,
    OutcomeRole,
    Publication,
    PublicationIdentifier,
    PublicationIdentifierType,
    PublicationRelationship,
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
    TrialOrganization,
    TrialPopulation,
    TrialPublicationReview,
    TrialRegistration,
    TrialSummary,
    make_storage_key,
)

@dataclass(frozen=True)
class PrimaryFidelityImport:
    trial_id: str
    workspace: Path
    review_key: str
    fulltext_status: str


@dataclass(frozen=True)
class PrimaryFidelityBatchImport:
    pairs: tuple[PrimaryFidelityImport, ...]


class _VisibleTextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        normalized = " ".join(data.split())
        if normalized:
            self.parts.append(normalized)


def _render_model(model: Any) -> str:
    payload = model.model_dump(mode="json", exclude_computed_fields=True)
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _write_exact(path: Path, content: str) -> None:
    if path.exists():
        if path.read_text(encoding="utf-8") != content:
            raise FileExistsError(f"refusing to overwrite different content: {path}")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(content, encoding="utf-8")
    temporary.replace(path)


def _snapshot_time(path: Path) -> datetime:
    return datetime.fromtimestamp(path.stat().st_mtime, tz=UTC)


def _text(value: Any) -> str | None:
    if value is None:
        return None
    normalized = " ".join(str(value).split())
    return normalized or None


def _texts(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    values = (
        value if isinstance(value, list | tuple) else re.split(r"[;\n]+", str(value))
    )
    return tuple(item for raw in values if (item := _text(raw)))


def _integer(value: Any) -> int | None:
    if value is None:
        return None
    match = re.search(r"\d+", str(value))
    return int(match.group()) if match else None


def _registry_name(trial_id: str) -> str:
    if trial_id.upper().startswith("NCT"):
        return "ClinicalTrials.gov"
    if trial_id.casefold().startswith("chictr"):
        return "ChiCTR"
    if trial_id.upper().startswith("IRCT"):
        return "IRCT"
    if trial_id.upper().startswith("ISRCTN"):
        return "ISRCTN"
    if trial_id.upper().startswith("CTRI"):
        return "CTRI"
    if trial_id.upper().startswith("KCT"):
        return "CRIS"
    if re.fullmatch(r"\d{4}-\d{6}-\d{2}", trial_id):
        return "EU Clinical Trials Register"
    return "Unknown registry"


def _source(path: Path) -> RegistrationSource:
    return RegistrationSource(
        source_type=RegistrationSourceType.REGISTRY_EXPORT,
        source_file=str(path.resolve()),
        retrieved_at=_snapshot_time(path),
    )


def _base_registration(
    trial_id: str,
    source_path: Path,
    *,
    brief_title: str,
    official_title: str | None = None,
    outcomes: tuple[RegisteredOutcome, ...] = (),
    **values: Any,
) -> TrialRegistration:
    registry = _registry_name(trial_id)
    return TrialRegistration(
        trial_id=trial_id,
        registry=registry,
        registry_ids=(
            RegistryIdentifier(id=trial_id, registry=registry, is_primary=True),
        ),
        brief_title=brief_title,
        official_title=official_title,
        outcomes=outcomes,
        source=_source(source_path),
        **values,
    )


def _ctgov_registration(path: Path, trial_id: str) -> TrialRegistration:
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    protocol = raw["protocolSection"]
    identification = protocol.get("identificationModule", {})
    status = protocol.get("statusModule", {})
    description = protocol.get("descriptionModule", {})
    conditions = protocol.get("conditionsModule", {})
    design = protocol.get("designModule", {})
    arms_module = protocol.get("armsInterventionsModule", {})
    eligibility = protocol.get("eligibilityModule", {})
    outcomes_module = protocol.get("outcomesModule", {})
    sponsors = protocol.get("sponsorCollaboratorsModule", {})
    contacts = protocol.get("contactsLocationsModule", {})

    def outcome_rows(key: str, role: OutcomeRole) -> list[RegisteredOutcome]:
        return [
            RegisteredOutcome(
                role=role,
                measure=row.get("measure") or "Unspecified outcome",
                description=row.get("description"),
                timeframe=row.get("timeFrame"),
            )
            for row in outcomes_module.get(key, [])
        ]

    outcomes = outcome_rows("primaryOutcomes", OutcomeRole.PRIMARY)
    outcomes.extend(outcome_rows("secondaryOutcomes", OutcomeRole.SECONDARY))
    outcomes.extend(outcome_rows("otherOutcomes", OutcomeRole.OTHER))

    enrollment = design.get("enrollmentInfo") or {}
    enrollment_count = enrollment.get("count")
    enrollment_model = None
    if isinstance(enrollment_count, int):
        enrollment_type = str(enrollment.get("type", "UNKNOWN")).upper()
        try:
            normalized_enrollment_type = EnrollmentType(enrollment_type)
        except ValueError:
            normalized_enrollment_type = EnrollmentType.UNKNOWN
        enrollment_model = TrialEnrollment(
            count=enrollment_count,
            enrollment_type=normalized_enrollment_type,
        )

    design_info = design.get("designInfo") or {}
    interventions = tuple(
        TrialIntervention(
            name=row.get("name") or "Unspecified intervention",
            intervention_type=row.get("type"),
            description=row.get("description"),
            arm_labels=tuple(row.get("armGroupLabels") or ()),
        )
        for row in arms_module.get("interventions", [])
    )
    arm_roles = {
        "EXPERIMENTAL": ArmRole.EXPERIMENTAL,
        "ACTIVE_COMPARATOR": ArmRole.ACTIVE_COMPARATOR,
        "PLACEBO_COMPARATOR": ArmRole.PLACEBO_COMPARATOR,
        "NO_INTERVENTION": ArmRole.NO_INTERVENTION,
    }
    arms = tuple(
        StudyArm(
            label=row.get("label") or "Unspecified arm",
            role=arm_roles.get(row.get("type"), ArmRole.OTHER),
            description=row.get("description"),
            intervention_names=tuple(row.get("interventionNames") or ()),
        )
        for row in arms_module.get("armGroups", [])
    )

    organizations: list[TrialOrganization] = []
    lead = sponsors.get("leadSponsor") or identification.get("organization") or {}
    if lead.get("name") or lead.get("fullName"):
        organizations.append(
            TrialOrganization(
                name=lead.get("name") or lead.get("fullName"),
                role=OrganizationRole.SPONSOR,
            )
        )
    organizations.extend(
        TrialOrganization(name=row["name"], role=OrganizationRole.COLLABORATOR)
        for row in sponsors.get("collaborators", [])
        if row.get("name")
    )

    countries = tuple(
        dict.fromkeys(
            row["country"]
            for row in contacts.get("locations", [])
            if row.get("country")
        )
    )

    def struct_date(key: str) -> str | None:
        return (status.get(key) or {}).get("date")

    return _base_registration(
        trial_id,
        path,
        brief_title=identification.get("briefTitle")
        or identification.get("officialTitle")
        or trial_id,
        official_title=identification.get("officialTitle"),
        acronym=identification.get("acronym"),
        summary=TrialSummary(
            brief=description.get("briefSummary"),
            detailed=description.get("detailedDescription"),
        ),
        conditions=tuple(conditions.get("conditions") or ()),
        countries=countries,
        design=TrialDesign(
            study_type=design.get("studyType"),
            phases=tuple(design.get("phases") or ()),
            allocation=design_info.get("allocation"),
            intervention_model=design_info.get("interventionModel"),
            masking=(design_info.get("maskingInfo") or {}).get("masking"),
            primary_purpose=design_info.get("primaryPurpose"),
            is_randomized=(design_info.get("allocation") == "RANDOMIZED"),
            number_of_arms=design.get("nArms"),
        ),
        enrollment=enrollment_model,
        dates=TrialDates(
            registration=(status.get("studyFirstPostDateStruct") or {}).get("date"),
            start=struct_date("startDateStruct"),
            primary_completion=struct_date("primaryCompletionDateStruct"),
            completion=struct_date("completionDateStruct"),
            last_update=(status.get("lastUpdatePostDateStruct") or {}).get("date"),
        ),
        status=status.get("overallStatus"),
        interventions=interventions,
        arms=arms,
        population=TrialPopulation(
            sex=eligibility.get("sex"),
            minimum_age=eligibility.get("minimumAge"),
            maximum_age=eligibility.get("maximumAge"),
            healthy_volunteers=eligibility.get("healthyVolunteers"),
            eligibility_criteria=eligibility.get("eligibilityCriteria"),
        ),
        organizations=tuple(organizations),
        outcomes=tuple(outcomes),
    )


def _fallback_registration(path: Path, trial_id: str) -> TrialRegistration:
    row = json.loads(path.read_text(encoding="utf-8-sig"))
    primary = _texts(
        row.get("enrichment_primary_outcome") or row.get("primary_outcome")
    )
    secondary = _texts(
        row.get("enrichment_secondary_outcome") or row.get("secondary_outcome")
    )
    timeframe = _text(
        row.get("enrichment_outcome_timeframe") or row.get("outcome_timeframe")
    )
    outcomes = tuple(
        [
            RegisteredOutcome(
                role=OutcomeRole.PRIMARY,
                measure=measure,
                timeframe=timeframe,
            )
            for measure in primary
        ]
        + [
            RegisteredOutcome(
                role=OutcomeRole.SECONDARY,
                measure=measure,
                timeframe=timeframe,
            )
            for measure in secondary
        ]
    )
    enrollment_count = _integer(
        row.get("actual_enrollment")
        or row.get("target_enrollment")
        or row.get("enrollment_raw")
    )
    sponsor = _text(row.get("sponsor") or row.get("institution"))
    intervention = _text(
        row.get("enrichment_intervention_detail") or row.get("intervention_name")
    )
    return _base_registration(
        trial_id,
        path,
        brief_title=row.get("title") or row.get("official_title") or trial_id,
        official_title=row.get("official_title"),
        conditions=_texts(row.get("condition")),
        countries=_texts(row.get("country")),
        design=TrialDesign(
            study_type=_text(row.get("study_type")),
            phases=_texts(row.get("phase")),
            description=_text(row.get("study_design")),
        ),
        enrollment=(
            TrialEnrollment(count=enrollment_count)
            if enrollment_count is not None
            else None
        ),
        dates=TrialDates(
            registration=_text(row.get("registration_date")),
            start=_text(row.get("study_start_date")),
        ),
        status=_text(row.get("recruitment_status")),
        interventions=(
            (TrialIntervention(name=intervention),) if intervention is not None else ()
        ),
        organizations=(
            (TrialOrganization(name=sponsor, role=OrganizationRole.SPONSOR),)
            if sponsor is not None
            else ()
        ),
        outcomes=outcomes,
    )


def _xml_registration(path: Path, trial_id: str) -> TrialRegistration:
    root = ET.parse(path).getroot()
    trial = root.find(".//trial")
    if trial is None:
        trial = root

    def value(query: str) -> str | None:
        node = trial.find(query)
        return _text(node.text if node is not None else None)

    primary = tuple(
        RegisteredOutcome(role=OutcomeRole.PRIMARY, measure=text)
        for node in trial.findall(".//primary_outcome/*")
        if (text := _text(node.text))
    )
    secondary = tuple(
        RegisteredOutcome(role=OutcomeRole.SECONDARY, measure=text)
        for node in trial.findall(".//secondary_outcome/*")
        if (text := _text(node.text))
    )
    enrollment = _integer(value(".//target_size"))
    intervention = value(".//i_freetext")
    sponsor = value(".//primary_sponsor")
    return _base_registration(
        trial_id,
        path,
        brief_title=value(".//public_title")
        or value(".//scientific_title")
        or trial_id,
        official_title=value(".//scientific_title"),
        conditions=_texts(value(".//hc_freetext")),
        countries=_texts(value(".//countries/country2")),
        design=TrialDesign(
            study_type=value(".//study_type"),
            phases=_texts(value(".//phase")),
            description=value(".//study_design"),
        ),
        enrollment=TrialEnrollment(count=enrollment)
        if enrollment is not None
        else None,
        dates=TrialDates(
            registration=value(".//date_registration"),
            start=value(".//date_enrolment"),
        ),
        status=value(".//recruitment_status"),
        interventions=(
            (TrialIntervention(name=intervention),) if intervention is not None else ()
        ),
        organizations=(
            (TrialOrganization(name=sponsor, role=OrganizationRole.SPONSOR),)
            if sponsor is not None
            else ()
        ),
        outcomes=primary + secondary,
    )


def _html_parts(path: Path) -> list[str]:
    parser = _VisibleTextParser()
    parser.feed(path.read_text(encoding="utf-8", errors="replace"))
    return parser.parts


def _next_value(parts: list[str], label: str) -> str | None:
    try:
        return parts[parts.index(label) + 1]
    except (ValueError, IndexError):
        return None


def _cris_registration(path: Path, trial_id: str) -> TrialRegistration:
    parts = _html_parts(path)
    outcomes: list[RegisteredOutcome] = []
    section_start = parts.index("10. Outcome Measure(s)")
    section_end = next(
        index
        for index in range(section_start + 1, len(parts))
        if parts[index].startswith("11. Study Results")
    )
    role: OutcomeRole | None = None
    index = section_start
    while index < section_end:
        item = parts[index]
        if item == "Primary":
            role = OutcomeRole.PRIMARY
        elif item == "Secondary":
            role = OutcomeRole.SECONDARY
        elif item == "Outcome" and role is not None and index + 1 < section_end:
            measure = parts[index + 1]
            timeframe = None
            if index + 3 < section_end and parts[index + 2] == "Timepoint":
                timeframe = parts[index + 3]
            outcomes.append(
                RegisteredOutcome(role=role, measure=measure, timeframe=timeframe)
            )
        index += 1

    enrollment = _integer(_next_value(parts, "Target Number of Participant"))
    return _base_registration(
        trial_id,
        path,
        brief_title=_next_value(parts, "Public/Brief Title") or trial_id,
        official_title=_next_value(parts, "Scientific Title"),
        design=TrialDesign(
            study_type=_next_value(parts, "Study Type"),
            primary_purpose=_next_value(parts, "Study Purpose"),
            intervention_model=_next_value(parts, "Intervention Model"),
        ),
        enrollment=TrialEnrollment(count=enrollment)
        if enrollment is not None
        else None,
        status=_next_value(parts, "Overall Recruitment Status"),
        outcomes=tuple(outcomes),
    )


def _extract_pdf_text(path: Path) -> str:
    with PdfReader(path) as document:
        return "\n".join(page.extract_text() for page in document.pages)


def _label(text: str, label: str) -> str | None:
    match = re.search(rf"(?m)^{re.escape(label)}\s*(.+)$", text)
    return _text(match.group(1)) if match else None


def _isrctn_registration(path: Path, trial_id: str) -> TrialRegistration:
    text = _extract_pdf_text(path)
    primary = re.search(
        r"Primary outcome\(s\)\s+(.+?)\s+Key secondary outcome\(s\)",
        text,
        flags=re.DOTALL,
    )
    secondary = re.search(
        r"Key secondary outcome\(s\)\s+(.+?)\s+Completion date",
        text,
        flags=re.DOTALL,
    )
    scientific = re.search(r"Scientific Title\s+(.+?)\s+Acronym", text, flags=re.DOTALL)
    return _base_registration(
        trial_id,
        path,
        brief_title="Effect of platelet-rich plasma gel on intrauterine adhesions",
        official_title=_text(scientific.group(1)) if scientific else None,
        conditions=("Intrauterine adhesion",),
        countries=("China",),
        design=TrialDesign(
            study_type="Interventional",
            allocation="RANDOMIZED",
            number_of_arms=2,
        ),
        dates=TrialDates(registration="2020-07-02", completion="2021-05-31"),
        status="COMPLETED",
        outcomes=tuple(
            item
            for item in (
                RegisteredOutcome(
                    role=OutcomeRole.PRIMARY,
                    measure=_text(primary.group(1)) if primary else "Primary outcome",
                ),
                RegisteredOutcome(
                    role=OutcomeRole.SECONDARY,
                    measure=_text(secondary.group(1))
                    if secondary
                    else "Secondary outcome",
                ),
            )
        ),
    )


def _ctri_registration(path: Path, trial_id: str) -> TrialRegistration:
    text = _extract_pdf_text(path)
    title_match = re.search(
        r"Scientific Title of Study\s+(.+?)\s+Secondary IDs if Any",
        text,
        flags=re.DOTALL,
    )
    primary_match = re.search(
        r"Primary Outcome\s+Outcome\s+Timepoints\s+(.+?)\s+Secondary Outcome",
        text,
        flags=re.DOTALL,
    )
    primary_text = _text(primary_match.group(1)) if primary_match else "Primary outcome"
    primary_text = re.sub(r"\s+NOT APPLICABLE\s*", "; ", primary_text)
    outcome_measures = tuple(
        normalized
        for raw in re.split(r"\s*\d+\.\s*", primary_text)
        if (normalized := _text(raw))
    )
    outcomes = tuple(
        RegisteredOutcome(role=OutcomeRole.PRIMARY, measure=measure)
        for measure in outcome_measures
    )
    return _base_registration(
        trial_id,
        path,
        brief_title=(
            _text(title_match.group(1))
            if title_match
            else "Autologous stem cell therapy"
        ),
        conditions=("Intrauterine adhesions", "Infertility"),
        countries=("India",),
        design=TrialDesign(
            study_type="Interventional",
            phases=("PHASE4",),
            intervention_model="SINGLE_GROUP",
            number_of_arms=1,
        ),
        enrollment=TrialEnrollment(
            count=20, enrollment_type=EnrollmentType.ANTICIPATED
        ),
        dates=TrialDates(registration="2013-08-13", start="2011-11-24"),
        status="RECRUITING",
        interventions=(
            TrialIntervention(
                name="Autologous haematopoietic stem cells",
                intervention_type="BIOLOGICAL",
            ),
        ),
        outcomes=outcomes,
    )


def _multiline_field(text: str, start: str, end: str) -> str | None:
    match = re.search(
        rf"(?m)^{re.escape(start)}\s*(.+?)(?=^{re.escape(end)})",
        text,
        flags=re.DOTALL,
    )
    return _text(match.group(1)) if match else None


def _euctr_registration(path: Path, trial_id: str) -> TrialRegistration:
    text = path.read_text(encoding="utf-8-sig")
    primary = _multiline_field(
        text,
        "E.5.1 Primary end point(s):",
        "E.5.1 Primary end point(s) (es):",
    )
    primary_time = _multiline_field(
        text,
        "E.5.1.1 Timepoint(s) of evaluation of this end point:",
        "E.5.1.1 Timepoint(s) of evaluation of this end point (es):",
    )
    secondary = _multiline_field(
        text,
        "E.5.2 Secondary end point(s):",
        "E.5.2 Secondary end point(s) (es):",
    )
    secondary_time = _multiline_field(
        text,
        "E.5.2.1 Timepoint(s) of evaluation of this end point:",
        "E.5.2.1 Timepoint(s) of evaluation of this end point (es):",
    )
    title = _label(text, "A.3 Full title of the trial:") or trial_id
    return _base_registration(
        trial_id,
        path,
        brief_title=title,
        official_title=title,
        acronym=_label(
            text, "A.3.2 Name or abbreviated title of the trial where available:"
        ),
        conditions=(
            _label(text, "E.1.1 Medical condition(s) being investigated:")
            or "Asherman's syndrome",
        ),
        countries=("Spain",),
        design=TrialDesign(
            study_type="INTERVENTIONAL",
            phases=("PHASE1", "PHASE2"),
            allocation="NON_RANDOMIZED",
            intervention_model="SINGLE_GROUP",
            number_of_arms=1,
        ),
        dates=TrialDates(registration="2018-01-04"),
        status="ONGOING",
        outcomes=(
            RegisteredOutcome(
                role=OutcomeRole.PRIMARY,
                measure=primary or "Safety and tolerability",
                timeframe=primary_time,
            ),
            RegisteredOutcome(
                role=OutcomeRole.SECONDARY,
                measure=secondary or "Efficacy outcomes",
                timeframe=secondary_time,
            ),
        ),
    )


def _load_registration(pair: Path, trial_id: str) -> TrialRegistration:
    registry = pair / "01_registry"
    if re.fullmatch(r"\d{4}-\d{6}-\d{2}", trial_id):
        return _euctr_registration(next(registry.glob("*.txt")), trial_id)
    json_files = sorted(registry.glob("*.json"))
    for path in json_files:
        try:
            raw = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        if isinstance(raw, dict) and "protocolSection" in raw:
            return _ctgov_registration(path, trial_id)
    for path in json_files:
        if "local_record_fallback" in path.name:
            return _fallback_registration(path, trial_id)
    xml_files = sorted(registry.glob("*.xml"))
    if xml_files:
        return _xml_registration(xml_files[0], trial_id)
    if trial_id.upper().startswith("KCT"):
        return _cris_registration(next(registry.glob("*.html")), trial_id)
    if trial_id.upper().startswith("ISRCTN"):
        return _isrctn_registration(next(registry.glob("*.pdf")), trial_id)
    if trial_id.upper().startswith("CTRI"):
        return _ctri_registration(next(registry.glob("*.pdf")), trial_id)
    raise ValueError(f"unsupported registry source for {trial_id}: {registry}")


def _crossref_cache_path(import_root: Path, doi: str) -> Path:
    return import_root / "crossref" / f"{make_storage_key(doi)}.json"


def _crossref_work(import_root: Path, doi: str) -> tuple[dict[str, Any], datetime]:
    cache = _crossref_cache_path(import_root, doi)
    if cache.exists():
        payload = json.loads(cache.read_text(encoding="utf-8"))
        return payload["message"], datetime.fromisoformat(payload["retrieved_at"])

    url = "https://api.crossref.org/works/" + urllib.parse.quote(doi, safe="")
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "trial-pipeline/1.0 (mailto:results-detector@example.org)",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        message = json.load(response)["message"]
    retrieved_at = datetime.now(tz=UTC)
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(
        json.dumps(
            {"retrieved_at": retrieved_at.isoformat(), "message": message},
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    return message, retrieved_at


def _crossref_date(work: dict[str, Any]) -> date | None:
    for key in ("published", "published-print", "published-online", "issued"):
        parts = (work.get(key) or {}).get("date-parts") or []
        if not parts or not parts[0]:
            continue
        year, *rest = parts[0]
        month = rest[0] if rest else 1
        day = rest[1] if len(rest) > 1 else 1
        try:
            return date(int(year), int(month), int(day))
        except ValueError:
            continue
    return None


def _publication(import_root: Path, doi: str) -> Publication:
    work, retrieved_at = _crossref_work(import_root, doi)
    published = _crossref_date(work)
    if published is None:
        raise ValueError(f"Crossref returned no publication date for {doi}")
    authors = tuple(
        name
        for author in work.get("author", [])
        if (
            name := _text(" ".join((author.get("given", ""), author.get("family", ""))))
        )
    )
    titles = work.get("title") or []
    if not titles:
        raise ValueError(f"Crossref returned no title for {doi}")
    return Publication(
        identifiers=(
            PublicationIdentifier(
                identifier_type=PublicationIdentifierType.DOI,
                value=doi,
                is_primary=True,
            ),
        ),
        title=titles[0],
        abstract=work.get("abstract"),
        authors=authors,
        journal=_text((work.get("container-title") or [None])[0]),
        publication_year=published.year,
        publication_date=published,
        source=PublicationSource(
            source_type=PublicationSourceType.CROSSREF,
            retrieved_at=retrieved_at,
        ),
    )


def _verify_pdf_doi(pdf: Path, doi: str) -> None:
    with PdfReader(pdf) as document:
        text = "\n".join(
            page.extract_text() for page in document.pages[:3]
        )
    compact = re.sub(r"\s+", "", text).casefold()
    if doi.casefold() not in compact:
        raise ValueError(f"verified DOI {doi} was not found near the start of {pdf}")


def import_primary_fidelity_corpus(
    source_root: Path,
    workspace_root: Path,
) -> PrimaryFidelityBatchImport:
    source = source_root.resolve()
    output = workspace_root.resolve()
    pair_directories = sorted(path for path in source.iterdir() if path.is_dir())
    if not pair_directories:
        raise ValueError("expected at least one curated pair")

    imports: list[PrimaryFidelityImport] = []
    import_root = output / "_imports" / "primary-fidelity"
    for pair in pair_directories:
        metadata_path = pair / "03_metadata" / "metadata.json"
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        trial_id = metadata["registry_id"]
        doi = metadata.get("publication_doi")
        if not isinstance(doi, str) or not re.fullmatch(r"10\.\d{4,9}/\S+", doi):
            raise ValueError(f"no verified publication DOI for {trial_id}")

        registration = _load_registration(pair, trial_id)
        pdfs = tuple((pair / "02_primary_publication").glob("*.pdf"))
        if len(pdfs) != 1:
            raise ValueError(f"expected one primary publication PDF in {pair}")
        pdf = pdfs[0]
        _verify_pdf_doi(pdf, doi)
        publication = _publication(import_root, doi)

        review = TrialPublicationReview(
            trial_id=trial_id,
            publication_id=publication.publication_id,
            discovery_methods=("PRIMARY_FIDELITY_CURATED_PAIR",),
            result_detection_status=ResultDetectionStatus.LIKELY_RESULTS,
            result_detection_reason=(
                "The PRIMARY_FIDELITY corpus identifies this as the selected primary "
                "results publication."
            ),
            decision=LinkDecision.CONFIRMED,
            relationship=PublicationRelationship.PRIMARY_RESULTS,
            reviewer="PRIMARY_FIDELITY_DATASET",
            reviewed_at=_snapshot_time(metadata_path),
            evidence_summary=(
                "Human-curated trial-primary-publication pair supplied in the "
                "PRIMARY_FIDELITY corpus."
            ),
        )

        workspace = output / registration.trial_key
        registration_path = (
            workspace / "trials" / registration.trial_key / "registration.json"
        )
        publication_path = (
            workspace
            / "publications"
            / publication.publication_key
            / "publication.json"
        )
        review_path = workspace / "reviews" / review.review_key / "review.json"
        _write_exact(registration_path, _render_model(registration))
        _write_exact(publication_path, _render_model(publication))
        _write_exact(review_path, _render_model(review))
        _, _, fulltext = import_publication_pdf(
            workspace,
            publication.publication_key,
            pdf,
        )
        imports.append(
            PrimaryFidelityImport(
                trial_id=trial_id,
                workspace=workspace,
                review_key=review.review_key,
                fulltext_status=fulltext.status.value,
            )
        )

    return PrimaryFidelityBatchImport(pairs=tuple(imports))
