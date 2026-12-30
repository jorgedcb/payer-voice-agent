import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

# External: ICD-10 F80-F89 are developmental disorders (autism F84.0); F81 is scholastic skills.
DEVELOPMENTAL_DIAGNOSIS = re.compile(r"F8[02-9]")


class CallSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    payer_phone_number: str
    npi: str
    npi_type: Literal["individual", "facility"]
    tax_id: str | None = None
    facility_name: str
    facility_dba_name: str | None = None
    facility_address: str
    service_state: str | None = None
    callback_number: str
    caller_first_name: str
    caller_last_initial: str | None = None
    tts_voice_id: str | None = None
    member_id: str
    member_name: str
    member_date_of_birth: str
    # External: BCBS Michigan's phone menu authenticates the member by ZIP code and hangs up without it.
    member_zip: str | None = None
    # External: BCBS Texas's phone menu asks for the group number when a member ID matches several policies.
    group_number: str | None = None
    ivr_instructions: str | None = None
    cpt_codes: list[str]
    dx_code: str
    service_locations: list[str] = Field(default_factory=list)
    service_type: Literal[
        "mental_health",
        "mental_health_provider_outpatient",
        "physical_therapy",
        "occupational_therapy",
        "speech_therapy",
        "mri_cat_scan",
        "diagnostic_medical",
        "diagnostic_x_ray",
        "mammogram_low_risk_patient",
    ]
    ask_visit_limits: bool
    ask_mnr: bool
    auth_required_in_network: bool | None = None
    auth_required_out_network: bool | None = None
    pre_cert_contact_on_file: bool = False
    network_benefit_scope: Literal["both_networks", "provider_network"] = (
        "both_networks"
    )
    contract_network: Literal["in_network", "out_of_network"] | None = None

    @property
    def therapy_benefit(self) -> Literal["habilitative", "rehabilitative"] | None:
        if self.service_type not in (
            "physical_therapy",
            "occupational_therapy",
            "speech_therapy",
        ):
            return None
        if DEVELOPMENTAL_DIAGNOSIS.match(self.dx_code):
            if self.service_type == "physical_therapy":
                return None
            return "habilitative"
        if self.dx_code.startswith("F81"):
            return None
        return "rehabilitative"

    @property
    def habilitative(self) -> bool:
        return self.therapy_benefit == "habilitative"

    @field_validator("dx_code")
    @classmethod
    def _bare_code(cls, value: str) -> str:
        return value.strip().upper()

    @field_validator("caller_last_initial")
    @classmethod
    def _one_spellable_letter(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        value = value.strip()
        if not re.fullmatch(r"[A-Za-z]", value):
            raise ValueError("caller_last_initial must be a single letter A-Z")
        return value

    @field_validator("group_number")
    @classmethod
    def _blank_is_none(cls, value: str | None) -> str | None:
        return (value or "").strip() or None

    @field_validator("member_zip")
    @classmethod
    def _five_digit_zip(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        value = value.strip()
        if not re.fullmatch(r"[0-9]{5}", value):
            raise ValueError("member_zip must be five digits")
        return value


def parse_dispatch(raw: str) -> CallSpec:
    spec = CallSpec.model_validate_json(raw)
    if not spec.payer_phone_number.strip():
        raise ValueError("payer_phone_number is required")
    return spec


def load_sample_spec() -> CallSpec:
    path = Path(__file__).resolve().parent.parent / "examples" / "call_spec.json"
    return parse_dispatch(path.read_text(encoding="utf-8"))


def sample_spec(**overrides: object) -> CallSpec:
    return CallSpec.model_validate(load_sample_spec().model_dump() | overrides)
