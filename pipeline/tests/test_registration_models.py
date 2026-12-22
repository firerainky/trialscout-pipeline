from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from trial_pipeline.models import (
    ArmRole,
    EnrollmentType,
    OrganizationRole,
    OutcomeRole,
    RegisteredOutcome,
    RegistrationSource,
    RegistrationSourceType,
    RegistryIdentifier,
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
    make_storage_key,
)


def make_source() -> RegistrationSource:
    return RegistrationSource(
        source_type=RegistrationSourceType.REGISTRY_EXPORT,
        source_file="registration.source.xml",
        retrieved_at=datetime(2026, 10, 1, tzinfo=UTC),
    )


def test_storage_key_handles_registry_ids_with_slashes() -> None:
    assert make_storage_key("CTRI/2099/01/000001") == "ctri-2099-01-000001"


def test_trial_uses_full_registry_identifier_as_trial_id() -> None:
    trial = TrialRegistration(
        trial_id="ChiCTR-ONC-99000001",
        registry="ChiCTR",
        registry_ids=(
            RegistryIdentifier(
                id="ChiCTR-ONC-99000001",
                registry="ChiCTR",
                is_primary=True,
            ),
        ),
        brief_title="Synthetic reminder study",
        outcomes=(
            RegisteredOutcome(
                role=OutcomeRole.PRIMARY,
                measure="Task completion",
                timeframe="Three months",
            ),
        ),
        source=make_source(),
    )

    assert trial.trial_id == "ChiCTR-ONC-99000001"
    assert trial.trial_key == "chictr-onc-99000001"

    serialized = trial.model_dump(mode="json")
    assert serialized["trial_key"] == "chictr-onc-99000001"
    assert serialized["outcomes"][0]["role"] == "PRIMARY"


def test_trial_supports_multiple_registry_identifiers() -> None:
    trial = TrialRegistration(
        trial_id="ChiCTR-ONC-99000001",
        registry="ChiCTR",
        registry_ids=(
            RegistryIdentifier(
                id="ChiCTR-ONC-99000001",
                registry="ChiCTR",
                is_primary=True,
            ),
            RegistryIdentifier(
                id="NCT01234567",
                registry="ClinicalTrials.gov",
                is_primary=False,
            ),
        ),
        brief_title="Example trial",
        source=make_source(),
    )

    assert len(trial.registry_ids) == 2


def test_trial_rejects_primary_identifier_mismatch() -> None:
    with pytest.raises(
        ValidationError,
        match="primary registry identifier must match trial_id",
    ):
        TrialRegistration(
            trial_id="NCT99000004",
            registry="ClinicalTrials.gov",
            registry_ids=(
                RegistryIdentifier(
                    id="NCT99999999",
                    registry="ClinicalTrials.gov",
                    is_primary=True,
                ),
            ),
            brief_title="Example trial",
            source=make_source(),
        )


def test_trial_rejects_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        TrialRegistration(
            trial_id="NCT99000004",
            registry="ClinicalTrials.gov",
            registry_ids=(
                RegistryIdentifier(
                    id="NCT99000004",
                    registry="ClinicalTrials.gov",
                    is_primary=True,
                ),
            ),
            brief_title="Example trial",
            source=make_source(),
            unexpected_field="not allowed",
        )


def test_registry_identifier_strips_surrounding_whitespace() -> None:
    identifier = RegistryIdentifier(
        id="  NCT99000004  ",
        registry="  ClinicalTrials.gov  ",
        is_primary=True,
    )

    assert identifier.id == "NCT99000004"
    assert identifier.registry == "ClinicalTrials.gov"


def test_registration_source_requires_timezone() -> None:
    with pytest.raises(
        ValidationError,
        match="retrieved_at must include a timezone",
    ):
        RegistrationSource(
            source_type=RegistrationSourceType.REGISTRY_API,
            source_file="registration.source.json",
            retrieved_at=datetime(2026, 10, 1),  # noqa: DTZ001 - intentionally naive
        )


def test_registered_outcome_normalizes_optional_blank_text() -> None:
    outcome = RegisteredOutcome(
        role=OutcomeRole.PRIMARY,
        measure="  Task completion  ",
        description="   ",
        timeframe="  Three months  ",
    )

    assert outcome.measure == "Task completion"
    assert outcome.description is None
    assert outcome.timeframe == "Three months"


def test_trial_rejects_duplicate_registry_identifiers() -> None:
    with pytest.raises(
        ValidationError,
        match="registry_ids contains duplicate identifiers",
    ):
        TrialRegistration(
            trial_id="NCT99000004",
            registry="ClinicalTrials.gov",
            registry_ids=(
                RegistryIdentifier(
                    id="NCT99000004",
                    registry="ClinicalTrials.gov",
                    is_primary=True,
                ),
                RegistryIdentifier(
                    id="nct99000004",
                    registry="ClinicalTrials.gov",
                    is_primary=False,
                ),
            ),
            brief_title="Example trial",
            source=make_source(),
        )


def test_trial_requires_exactly_one_primary_identifier() -> None:
    with pytest.raises(
        ValidationError,
        match="exactly one primary identifier",
    ):
        TrialRegistration(
            trial_id="NCT99000004",
            registry="ClinicalTrials.gov",
            registry_ids=(
                RegistryIdentifier(
                    id="NCT99000004",
                    registry="ClinicalTrials.gov",
                    is_primary=False,
                ),
            ),
            brief_title="Example trial",
            source=make_source(),
        )


def test_trial_rejects_primary_registry_name_mismatch() -> None:
    with pytest.raises(
        ValidationError,
        match="primary registry name must match registry",
    ):
        TrialRegistration(
            trial_id="NCT99000004",
            registry="ChiCTR",
            registry_ids=(
                RegistryIdentifier(
                    id="NCT99000004",
                    registry="ClinicalTrials.gov",
                    is_primary=True,
                ),
            ),
            brief_title="Example trial",
            source=make_source(),
        )


def test_trial_supports_complete_structured_registration() -> None:
    trial = TrialRegistration(
        trial_id="NCT99000004",
        registry="ClinicalTrials.gov",
        registry_ids=(
            RegistryIdentifier(
                id="NCT99000004",
                registry="ClinicalTrials.gov",
                is_primary=True,
            ),
        ),
        brief_title="Example trial",
        official_title="A randomized example trial",
        acronym="EXAMPLE",
        summary=TrialSummary(
            brief="A short summary.",
            detailed="A detailed protocol summary.",
        ),
        conditions=("Condition A", "Condition B"),
        countries=("China", "United States"),
        design=TrialDesign(
            study_type="INTERVENTIONAL",
            phases=("PHASE2",),
            allocation="RANDOMIZED",
            intervention_model="PARALLEL",
            masking="DOUBLE",
            primary_purpose="TREATMENT",
            is_randomized=True,
            number_of_arms=2,
        ),
        enrollment=TrialEnrollment(
            count=120,
            enrollment_type=EnrollmentType.ACTUAL,
        ),
        dates=TrialDates(
            registration="2015-01-03",
            start="2015-02",
            primary_completion="2017",
            completion="2017-11-30",
            last_update="2018-01-15",
        ),
        status="COMPLETED",
        interventions=(
            TrialIntervention(
                name="Study treatment",
                intervention_type="DRUG",
                description="Daily oral treatment.",
                arm_labels=("Treatment",),
            ),
        ),
        arms=(
            StudyArm(
                label="Treatment",
                role=ArmRole.EXPERIMENTAL,
                intervention_names=("Study treatment",),
            ),
            StudyArm(
                label="Control",
                role=ArmRole.PLACEBO_COMPARATOR,
                intervention_names=("Placebo",),
            ),
        ),
        population=TrialPopulation(
            sex="ALL",
            minimum_age="18 Years",
            maximum_age="65 Years",
            healthy_volunteers=False,
            eligibility_criteria="Adults with Condition A.",
        ),
        organizations=(
            TrialOrganization(
                name="Example University",
                role=OrganizationRole.SPONSOR,
                country="China",
            ),
        ),
        investigators=(
            TrialInvestigator(
                name="Example Investigator",
                role="PRINCIPAL_INVESTIGATOR",
                affiliation="Example University",
            ),
        ),
        outcomes=(
            RegisteredOutcome(
                role=OutcomeRole.PRIMARY,
                measure="Symptom score",
                description="Change from baseline.",
                timeframe="Week 12",
                measurement_method="Participant questionnaire",
                instrument="Validated symptom scale",
            ),
            RegisteredOutcome(
                role=OutcomeRole.SAFETY,
                measure="Serious adverse events",
                timeframe="Through week 12",
            ),
        ),
        source=make_source(),
    )

    assert trial.design.is_randomized is True
    assert trial.enrollment is not None
    assert trial.enrollment.count == 120
    assert trial.dates.start == "2015-02"
    assert trial.outcomes[1].role is OutcomeRole.SAFETY


@pytest.mark.parametrize(
    "invalid_date",
    ["2017/08/03", "2017-13", "2017-02-30", "August 2017"],
)
def test_trial_dates_reject_invalid_values(invalid_date: str) -> None:
    with pytest.raises(ValidationError, match="date must"):
        TrialDates(start=invalid_date)


def test_trial_dates_accept_partial_iso_dates() -> None:
    dates = TrialDates(
        registration="2014",
        start="2014-06",
        completion="2015-07-09",
    )

    assert dates.registration == "2014"
    assert dates.start == "2014-06"
    assert dates.completion == "2015-07-09"


def test_investigator_rejects_contact_details() -> None:
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        TrialInvestigator(
            name="Example Investigator",
            email="investigator@example.org",
        )
