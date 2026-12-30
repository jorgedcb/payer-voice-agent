import json
from pathlib import Path

import pytest

import prompts
from dispatch import load_sample_spec


def payload(**changes):
    sample_path = Path(__file__).resolve().parents[1] / "examples" / "call_spec.json"
    data = json.loads(sample_path.read_text(encoding="utf-8"))
    return data | changes


def prepare(data):
    import dispatch

    return dispatch.parse_dispatch(json.dumps(data))


async def test_backend_payload_renders_both_agents():
    spec = prepare(payload())
    nav = prompts.instructions("navigator", spec)
    interview = prompts.instructions("verification", spec)
    assert "W123456789" in nav
    assert "Patient date of birth: 01/01/1990" in nav
    assert "member ID: W123456789." in interview
    assert "office and home" in interview
    assert spec.member_id == "W123456789"
    assert spec.member_date_of_birth == "1990-01-01"


@pytest.mark.parametrize(
    "scope,network_first,both",
    [
        ("both_networks", False, True),
        ("provider_network", True, False),
    ],
)
def test_backend_network_scope_keeps_its_meaning(scope, network_first, both):
    spec = prepare(payload(network_benefit_scope=scope))
    rendered = prompts.instructions("verification", spec)
    first_topic = (
        "1. Provider network status"
        if network_first
        else "1. Benefits for physical therapy"
    )
    assert first_topic in rendered
    assert ("both networks' benefits" in rendered) is both
    assert ("in network and out of network" in rendered) is both
    assert "16. Out-of-network reimbursement" in rendered


@pytest.mark.parametrize("scope", ["both_networks", "provider_network"])
def test_the_contracts_network_is_checked_against_and_answered_from(scope):
    rendered = prompts.instructions(
        "verification",
        prepare(payload(network_benefit_scope=scope, contract_network="in_network")),
    )
    assert "Our records show this provider is in network with this plan." in rendered
    assert (
        "When they say out of network, at any point in the call, check it once"
        in rendered
    )
    assert "give the NPI and tax ID" in rendered
    assert "say your records show the provider is in network with them" in rendered
    assert ("this call collects both networks" in rendered) is (
        scope == "provider_network"
    )


def test_without_the_contracts_network_nothing_is_claimed():
    rendered = prompts.instructions("verification", prepare(payload()))
    assert "Our records show" not in rendered
    assert "say you don't have it on file" in rendered


def test_without_a_tax_id_the_check_asks_by_npi_alone():
    rendered = prompts.instructions(
        "verification", prepare(payload(contract_network="in_network", tax_id=None))
    )
    assert "tax ID" not in rendered
    assert "give the NPI, say your records show" in rendered


def test_an_unknown_contracts_network_is_rejected():
    with pytest.raises(ValueError):
        prepare(payload(contract_network="unknown"))


def test_omitting_the_scope_renders_the_legacy_both_networks_script():
    rendered = prompts.instructions("verification", prepare(payload()))
    assert "1. Benefits for physical therapy" in rendered
    assert "both networks' benefits" in rendered


def test_an_unknown_scope_is_rejected():
    with pytest.raises(ValueError):
        prepare(payload(network_benefit_scope="everything"))


@pytest.mark.parametrize(
    "flag", ["require_both_network_benefits", "collect_oon_benefits"]
)
@pytest.mark.parametrize("value", [True, False])
@pytest.mark.parametrize("scope", [None, "provider_network"])
def test_dispatch_rejects_retired_network_flags(flag, value, scope):
    data = payload(**{flag: value})
    if scope is not None:
        data["network_benefit_scope"] = scope
    with pytest.raises(ValueError, match="Extra inputs are not permitted"):
        prepare(data)


def test_omitted_defaults_and_explicit_false_are_distinct():
    spec = prepare(payload(auth_required_in_network=False))
    rendered = prompts.instructions("verification", spec)
    assert "Ask whether prior authorization is required in network" not in rendered
    assert "Ask whether prior authorization is required out of network" in rendered
    assert "NOTES ABOUT THIS PAYER" not in prompts.instructions("navigator", spec)


@pytest.mark.parametrize("data", [{}, [], {"first": "Old prompt payload"}])
def test_invalid_payload_is_not_replaced_by_sample_data(data):
    with pytest.raises(ValueError):
        prepare(data)


def test_member_zip_reaches_the_navigator_only_when_sent():
    assert "Patient ZIP code: 78701" in prompts.instructions(
        "navigator", prepare(payload())
    )
    for missing in (None, "", "  "):
        rendered = prompts.instructions(
            "navigator", prepare(payload(member_zip=missing))
        )
        assert "ZIP" not in rendered


def test_the_provider_address_reaches_the_navigator():
    rendered = prompts.instructions("navigator", prepare(payload()))
    assert "Provider address: 123 Sample Street, Austin, Texas, 78701 (" in rendered


def test_group_number_reaches_the_navigator_only_when_sent():
    assert "Group number: 482910" in prompts.instructions(
        "navigator", prepare(payload(group_number="482910"))
    )
    for missing in (None, "", "  "):
        rendered = prompts.instructions(
            "navigator", prepare(payload(group_number=missing))
        )
        assert "Group number" not in rendered


@pytest.mark.parametrize(
    "zip_code", ["7870", "787011", "78701-1234", "7870A", "７８７０１", "٧٨٧٠١"]
)
def test_member_zip_must_be_five_digits(zip_code):
    with pytest.raises(ValueError, match="member_zip must be five digits"):
        prepare(payload(member_zip=zip_code))


def test_missing_diagnosis_is_a_fact_not_a_sentence_to_recite():
    spec = prepare(payload(dx_code=""))
    rendered = prompts.instructions("verification", spec)
    assert "The verification concerns general benefits." not in rendered
    assert "no diagnosis code" in rendered.lower()


async def test_handoff_gives_the_interview_the_same_spec():
    from unittest.mock import Mock

    from livekit.agents import llm

    from navigator import NavigatorAgent

    spec = prepare(payload())
    navigator = NavigatorAgent(
        spec=spec,
        llm_models={"menu": Mock(spec=llm.LLM), "hold": Mock(spec=llm.LLM)},
    )
    interview = await navigator.representative_answered(opening="Hi, this is Greta.")
    assert "W123456789" in navigator.instructions
    assert "member ID: W123456789." in interview.instructions


@pytest.mark.parametrize("raw", ["", "not json", "{}"])
async def test_real_job_rejects_missing_metadata_before_starting_a_call(raw):
    from types import SimpleNamespace

    from agent import entrypoint

    ctx = SimpleNamespace(is_fake_job=lambda: False, job=SimpleNamespace(metadata=raw))
    with pytest.raises(ValueError):
        await entrypoint(ctx)


@pytest.mark.parametrize(
    "service_type,label",
    [
        ("mental_health", "ABA therapy"),
        ("mental_health_provider_outpatient", "ABA therapy"),
        ("physical_therapy", "physical therapy"),
        ("occupational_therapy", "occupational therapy"),
        ("speech_therapy", "speech therapy"),
        ("mri_cat_scan", "diagnostic imaging"),
        ("diagnostic_medical", "diagnostic imaging"),
        ("diagnostic_x_ray", "diagnostic imaging"),
        ("mammogram_low_risk_patient", "mammography"),
    ],
)
def test_both_prompts_derive_the_service_label(service_type, label):
    spec = prepare(payload(service_type=service_type))
    assert f"benefits and eligibility questions for {label}." in prompts.instructions(
        "navigator", spec
    )
    assert f"Benefits for {label}" in prompts.instructions("verification", spec)


@pytest.mark.parametrize("diagnosis", ["", "M54.5"])
@pytest.mark.parametrize(
    "service_type",
    [
        "mri_cat_scan",
        "diagnostic_medical",
        "diagnostic_x_ray",
        "mammogram_low_risk_patient",
    ],
)
def test_an_imaging_provider_is_radiology_and_its_services_are_not_therapy(
    service_type, diagnosis
):
    spec = prepare(payload(service_type=service_type, dx_code=diagnosis))
    navigator = prompts.instructions("navigator", spec)
    interview = prompts.instructions("verification", spec)
    assert "Asked for the provider's specialty, say radiology." in navigator
    assert "Provider type: radiology group practice" in navigator
    assert "provider type / specialty: radiology group practice." in interview
    assert "rehabilitative: rehabilitative." not in interview
    assert "rehabilitative?: rehabilitative." not in interview
    assert "rehabilitative?: neither" in interview


def test_dispatch_cannot_override_the_service_label():
    with pytest.raises(ValueError):
        prepare(payload(spoken_label="ABA therapy"))


@pytest.mark.parametrize(
    "service,diagnosis,ask_limits,expected",
    [
        ("occupational_therapy", "F84.0", True, True),
        ("speech_therapy", "F84.0", True, True),
        ("physical_therapy", "F84.0", True, False),
        ("mental_health", "F84.0", True, False),
        ("mental_health_provider_outpatient", "F84.0", True, False),
        ("speech_therapy", "F80.9", True, True),
        ("occupational_therapy", "F82", True, True),
        ("speech_therapy", "f88", True, True),
        ("speech_therapy", "F90.0", True, False),
        ("occupational_therapy", "", True, False),
        ("speech_therapy", "F84.0", False, False),
    ],
)
def test_visit_limit_followup_is_derived_from_call_facts(
    service, diagnosis, ask_limits, expected
):
    data = payload(service_type=service, dx_code=diagnosis, ask_visit_limits=ask_limits)
    rendered = prompts.instructions("verification", prepare(data))
    assert ("different under diagnosis code" in rendered) is expected


@pytest.mark.parametrize(
    "service,diagnosis,expected",
    [
        ("speech_therapy", "F84.0", "habilitative"),
        ("occupational_therapy", "F80.9", "habilitative"),
        ("speech_therapy", " f80.2 ", "habilitative"),
        ("speech_therapy", "R48.8", "rehabilitative"),
        ("physical_therapy", "M54.5", "rehabilitative"),
        ("speech_therapy", "", "rehabilitative"),
        ("physical_therapy", "F84.0", None),
        ("physical_therapy", "F82", None),
        ("speech_therapy", "F81.0", None),
        ("mental_health_provider_outpatient", "F84.0", None),
        ("mental_health", "", None),
        ("diagnostic_medical", "R10.9", None),
    ],
)
def test_therapy_benefit_follows_service_and_diagnosis(service, diagnosis, expected):
    spec = prepare(payload(service_type=service, dx_code=diagnosis))
    rendered = prompts.instructions("verification", spec)

    assert spec.therapy_benefit == expected
    habilitative = expected == "habilitative"
    assert ("looking for habilitative" in rendered) is habilitative
    assert ("The services are habilitative" in rendered) is habilitative
    assert ("rehabilitative or general" in rendered) is habilitative
    assert ("habilitative or rehabilitative?: rehabilitative" in rendered) is (
        expected == "rehabilitative"
    )


def test_sample_loads_from_another_directory(monkeypatch, tmp_path):
    sample_path = Path(__file__).resolve().parents[1] / "examples" / "call_spec.json"
    expected = prepare(json.loads(sample_path.read_text()))
    monkeypatch.chdir(tmp_path)

    assert load_sample_spec() == expected


@pytest.mark.parametrize(
    "codes,spoken",
    [
        (["0362T", "0373T"], "0362T, 0373T"),
        (["0362T", "0363T", "0364T"], "0362T, 0363T, 0364T"),
        (["0362", "0362T", "H0031"], "0362, 0362T, H0031"),
        (
            ["0362T", "97153", "97151", "97152", "0373T"],
            "0362T, 97151 to 97153, and 0373T",
        ),
        (["97151", "97152", "97153", "840"], "97151 to 97153, and 840"),
    ],
)
def test_interview_preserves_complete_procedure_codes(codes, spoken):
    spec = prepare(payload(cpt_codes=codes))
    rendered = prompts.instructions("verification", spec)
    assert f"CPT codes: {spoken}." in rendered
    assert "office and home" in rendered
    assert spec.cpt_codes == codes


def test_the_diagnosis_code_is_kept_as_icd_10_writes_it():
    assert prepare(payload(dx_code=" f84.0 ")).dx_code == "F84.0"
    assert prepare(payload(dx_code="  ")).dx_code == ""


@pytest.mark.parametrize(
    "service_type,label",
    [
        ("physical_therapy", "physical therapy"),
        ("occupational_therapy", "occupational therapy"),
        ("speech_therapy", "speech therapy"),
        ("mental_health", "ABA therapy"),
        ("mental_health_provider_outpatient", "ABA therapy"),
    ],
)
def test_both_agents_know_the_provider_bills_professionally(service_type, label):
    spec = prepare(payload(service_type=service_type))
    nav = prompts.instructions("navigator", spec)
    interview = prompts.instructions("verification", spec)
    assert f"Provider type: {label} group practice" in nav
    assert "billing professional claims on the CMS-1500" in nav
    assert f"provider type / specialty: {label} group practice." in interview
    assert "billing: professional, on the CMS-1500 form." in interview


@pytest.mark.parametrize(
    "service_type",
    [
        "physical_therapy",
        "occupational_therapy",
        "speech_therapy",
        "mental_health",
        "mental_health_provider_outpatient",
    ],
)
def test_both_agents_answer_specialist(service_type):
    spec = prepare(payload(service_type=service_type))
    nav = prompts.instructions("navigator", spec)
    interview = prompts.instructions("verification", spec)
    assert "primary care provider or a specialist, choose specialist" in nav
    assert "primary care (PCP) or specialist?: specialist." in interview
