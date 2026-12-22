import json
from pathlib import Path

import pytest

from trial_pipeline.adapters import load_trialscout_live_payload
from trial_pipeline.models import (
    ArmRole,
    EnrollmentType,
    OrganizationRole,
    OutcomeRole,
    PublicationIdentifierType,
    PublicationSourceType,
    RegistrationSourceType,
    ResultDetectionStatus,
)

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "trialscout_live_payload.json"


def load_fixture_data() -> dict:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def write_payload(
    path: Path,
    payload: dict,
) -> Path:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return path


def test_live_payload_maps_registration_and_publication() -> None:
    registration, candidates = load_trialscout_live_payload(FIXTURE_PATH)

    assert registration.trial_id == "ChiCTR-ONC-99000001"
    assert registration.trial_key == "chictr-onc-99000001"
    assert registration.source.source_type == RegistrationSourceType.CSV_ROW
    assert registration.source.source_file == str(FIXTURE_PATH.resolve())
    assert Path(registration.source.source_file).is_file()

    assert len(registration.outcomes) == 4
    assert all(outcome.role == OutcomeRole.PRIMARY for outcome in registration.outcomes)
    assert registration.outcomes[0].measure == "Task completion"

    assert len(candidates) == 1
    candidate = candidates[0]
    publication = candidate.publication

    assert publication.publication_id == "PMID:99000001"
    assert publication.publication_key == "pmid-99000001"
    assert publication.publication_year == 2017
    assert publication.publication_date is not None
    assert publication.publication_date.isoformat() == "2017-08-03"
    assert len(publication.authors) == 2
    assert candidate.result_detection_status is ResultDetectionStatus.NOT_EVALUATED
    assert candidate.discovery_methods == ("pubmed_gpt_v2_live_cached",)

    identifier_types = {
        identifier.identifier_type for identifier in publication.identifiers
    }
    assert identifier_types == {
        PublicationIdentifierType.PMID,
        PublicationIdentifierType.DOI,
    }


def test_live_payload_maps_structured_registration_fields(tmp_path: Path) -> None:
    payload = load_fixture_data()
    payload["trial"].update(
        {
            "secondaryIds": [
                {"id": "NCT01234567", "issuingAuthority": "ClinicalTrials.gov"},
                {"id": "chictr-onc-99000001", "issuingAuthority": "Duplicate"},
            ],
            "acronym": "FAM",
            "briefSummary": "A short summary.",
            "detailedDescription": "A detailed description.",
            "conditions": ["Intrauterine adhesions"],
            "countries": ["China"],
            "studyType": "Interventional",
            "phase": "Phase 2",
            "design": {
                "allocation": "Randomized",
                "assignment": "Parallel",
                "masking": "Double",
                "primaryPurpose": "Treatment",
                "description": "Two-arm randomized trial",
                "isRandomized": True,
                "numberOfArms": 2,
            },
            "enrollmentInfo": {"count": "30", "type": "Actual"},
            "registrationDate": "2016-01",
            "startDate": "2016-02-01T00:00:00.000Z",
            "primaryCompletionDate": "2017",
            "completionDate": "2017-09-30",
            "lastUpdate": "2018-01-15T09:30:00+08:00",
            "overallStatus": "Completed",
            "interventions": [
                {
                    "type": "Procedure",
                    "name": "Study cards",
                    "description": "Fresh study cards",
                    "armLabels": ["Treatment"],
                }
            ],
            "arms": [
                {
                    "label": "Treatment",
                    "type": "Experimental",
                    "description": "Receives study cards",
                    "interventionNames": ["Study cards"],
                }
            ],
            "sex": "Female",
            "minimumAge": "18 Years",
            "maximumAge": "45 Years",
            "healthyVolunteers": "No",
            "eligibilityCriteria": "Patients with intrauterine adhesions.",
            "organization": {
                "fullName": "Example Hospital",
                "country": "China",
            },
            "leadSponsorName": "Example Hospital",
            "collaboratorNames": ["Example University"],
            "fundingSources": ["Example Foundation"],
            "investigatorFullName": "Lead Investigator",
            "investigatorType": "Scientific contact",
            "investigatorEmail": "private@example.org",
            "principalInvestigators": ["Lead Investigator", "Second Investigator"],
            "primaryOutcomes": [
                {
                    "measure": "Task score",
                    "description": "Change from baseline",
                    "timeFrame": "Three months",
                    "measurementMethod": "Hysteroscopy",
                    "instrument": "Task scoring system",
                }
            ],
            "secondaryOutcomes": ["Response time"],
        }
    )

    source_path = write_payload(tmp_path / "structured.json", payload)
    registration, _ = load_trialscout_live_payload(source_path)

    assert [item.id for item in registration.registry_ids] == [
        "ChiCTR-ONC-99000001",
        "NCT01234567",
    ]
    assert registration.acronym == "FAM"
    assert registration.summary.brief == "A short summary."
    assert registration.conditions == ("Intrauterine adhesions",)
    assert registration.countries == ("China",)
    assert registration.design.phases == ("Phase 2",)
    assert registration.design.is_randomized is True
    assert registration.enrollment is not None
    assert registration.enrollment.count == 30
    assert registration.enrollment.enrollment_type is EnrollmentType.ACTUAL
    assert registration.dates.registration == "2016-01"
    assert registration.dates.start == "2016-02-01"
    assert registration.dates.last_update == "2018-01-15"
    assert registration.interventions[0].name == "Study cards"
    assert registration.arms[0].role is ArmRole.EXPERIMENTAL
    assert registration.population.healthy_volunteers is False
    assert [item.role for item in registration.organizations] == [
        OrganizationRole.SPONSOR,
        OrganizationRole.COLLABORATOR,
        OrganizationRole.FUNDER,
    ]
    assert [item.name for item in registration.investigators] == [
        "Lead Investigator",
        "Second Investigator",
    ]
    assert registration.outcomes[0].measurement_method == "Hysteroscopy"
    assert registration.outcomes[0].instrument == "Task scoring system"
    assert registration.outcomes[1].role is OutcomeRole.SECONDARY

    serialized = registration.model_dump(mode="json")
    assert "investigatorEmail" not in json.dumps(serialized)
    assert "private@example.org" not in json.dumps(serialized)


def test_live_payload_accepts_year_only_publication_date(
    tmp_path: Path,
) -> None:
    payload = load_fixture_data()
    payload["publications"][0]["publicationDate"] = "2017"

    source_path = write_payload(
        tmp_path / "year-only.json",
        payload,
    )
    _, candidates = load_trialscout_live_payload(source_path)

    assert candidates[0].publication.publication_year == 2017
    assert candidates[0].publication.publication_date is None


def test_live_payload_maps_result_detection_states(tmp_path: Path) -> None:
    payload = load_fixture_data()
    base_publication = payload["publications"][0]
    payload["publications"] = [
        {
            **base_publication,
            "pmid": pmid,
            "title": f"Candidate {pmid}",
            "sources": ["pubmed_naive_cached"],
        }
        for pmid in ("10000001", "10000002", "10000003", "10000004")
    ]
    payload["detectionResults"] = [
        {
            "pmid": "10000001",
            "sources": ["linked_at_registration_cached"],
            "success": True,
            "hasResults": True,
            "result": {
                "hasResults": True,
                "reason": "Reports trial results.",
            },
        },
        {
            "pmid": "10000002",
            "success": True,
            "hasResults": False,
            "result": {
                "hasResults": False,
                "reason": "Does not report trial results.",
            },
        },
        {
            "pmid": "10000003",
            "success": False,
            "hasResults": False,
            "error": "Provider timed out",
            "result": None,
        },
    ]
    source_path = write_payload(tmp_path / "detections.json", payload)

    _, candidates = load_trialscout_live_payload(source_path)

    assert [candidate.result_detection_status for candidate in candidates] == [
        ResultDetectionStatus.LIKELY_RESULTS,
        ResultDetectionStatus.NOT_RESULTS,
        ResultDetectionStatus.EVALUATION_FAILED,
        ResultDetectionStatus.NOT_EVALUATED,
    ]
    assert candidates[0].result_detection_reason == "Reports trial results."
    assert candidates[0].discovery_methods == (
        "pubmed_naive_cached",
        "linked_at_registration_cached",
    )
    assert candidates[2].result_detection_error == "Provider timed out"


def test_live_payload_maps_doi_only_detection(tmp_path: Path) -> None:
    payload = load_fixture_data()
    publication = payload["publications"][0]
    publication["pmid"] = None
    publication["doi"] = "10.1000/demo-two"
    publication["sources"] = ["google_scholar_cached"]
    payload["detectionResults"] = [
        {
            "publicationId": "doi:10.1000/demo-two",
            "pmid": None,
            "doi": "10.1000/demo-two",
            "sources": ["google_scholar_cached"],
            "success": True,
            "hasResults": True,
            "result": {
                "hasResults": True,
                "reason": "Reports this trial's results.",
            },
        }
    ]

    source_path = write_payload(tmp_path / "doi-only.json", payload)
    _, candidates = load_trialscout_live_payload(source_path)

    candidate = candidates[0]
    assert candidate.publication.publication_id == (
        "DOI:10.1000/demo-two"
    )
    assert candidate.publication.source.source_type is PublicationSourceType.CROSSREF
    assert candidate.result_detection_status is ResultDetectionStatus.LIKELY_RESULTS
    assert candidate.result_detection_reason == "Reports this trial's results."


def test_live_payload_maps_user_corpus_detection(tmp_path: Path) -> None:
    payload = load_fixture_data()
    payload["publications"] = [
        {
            "pmid": None,
            "doi": None,
            "localPaperKey": "abc123",
            "title": "User supplied results publication",
            "abstract": "Full text excerpt",
            "authors": "Author A",
            "publicationYear": 2024,
            "publicationDate": None,
            "sources": ["user_corpus"],
        }
    ]
    payload["detectionResults"] = [
        {
            "publicationId": "local:abc123",
            "localPaperKey": "abc123",
            "success": True,
            "result": {"hasResults": True, "reason": "Study details agree."},
            "sources": ["user_corpus"],
        }
    ]
    source_path = write_payload(tmp_path / "local-payload.json", payload)

    _, candidates = load_trialscout_live_payload(source_path)

    candidate = candidates[0]
    assert candidate.publication.publication_id == "MANUAL:local:abc123"
    assert candidate.publication.publication_year == 2024
    assert candidate.publication.source.source_type is PublicationSourceType.USER_UPLOAD
    assert candidate.result_detection_status is ResultDetectionStatus.LIKELY_RESULTS


def test_live_payload_rejects_publication_without_identifier(
    tmp_path: Path,
) -> None:
    payload = load_fixture_data()
    payload["publications"][0]["pmid"] = None
    payload["publications"][0]["doi"] = None

    source_path = write_payload(
        tmp_path / "missing-identifier.json",
        payload,
    )

    with pytest.raises(
        ValueError,
        match="publication must contain a PMID, DOI, or local paper key",
    ):
        load_trialscout_live_payload(source_path)


def test_live_payload_rejects_non_object_json(
    tmp_path: Path,
) -> None:
    source_path = tmp_path / "array.json"
    source_path.write_text("[]", encoding="utf-8")

    with pytest.raises(
        TypeError,
        match="JSON root must be an object",
    ):
        load_trialscout_live_payload(source_path)
