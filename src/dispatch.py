"""The single call specification shared by both agents.

Accepts the backend VoiceCallSpec fields used for payer calls. The backend owns
service and network policy; the worker only renders its resolved snapshot.
"""

import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

# ICD-10 F80-F89, the developmental disorders (autism is F84.0), except F81: a
# scholastic-skills disorder such as dyslexia is educational, not habilitative.
DEVELOPMENTAL_DIAGNOSIS = re.compile(r"F8[02-9]")


class CallSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    payer_phone_number: str
    npi: str
    # "facility" means an organization's NPI: the backend dials only a group's.
    # It says nothing about billing, which is professional on every call.
    npi_type: Literal["individual", "facility"]
    tax_id: str | None = None
    facility_name: str
    facility_address: str
    callback_number: str
    caller_first_name: str
    caller_last_initial: str | None = None
    # ElevenLabs voice for this call, picked when it was triggered. None uses the
    # worker's own default (see voices.tts_chain).
    tts_voice_id: str | None = None
    member_id: str
    member_name: str
    member_date_of_birth: str
    # Five digits. Some menus (BCBS Michigan) authenticate the member with it and
    # end the call without it.
    member_zip: str | None = None
    # The plan's group number, as the clinic entered it. Some menus (BCBS Texas)
    # ask for it when a member ID matches more than one policy, and loop without it.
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
    ]
    ask_visit_limits: bool
    ask_mnr: bool
    auth_required_in_network: bool | None = None
    auth_required_out_network: bool | None = None
    # Which networks' benefits the interview collects; the backend snapshots
    # the company setting at dispatch. both_networks: ask both on every call.
    # provider_network: ask network status first, collect that network only.
    network_benefit_scope: Literal["both_networks", "provider_network"] = (
        "both_networks"
    )
    # The provider's network on this plan as the clinic's payer contracts state it,
    # looked up by the backend at dispatch. The agent's answer when a representative
    # asks whether the provider is contracted, and what it checks their answer
    # against. None: the contracts state nothing, which never means out of network.
    contract_network: Literal["in_network", "out_of_network"] | None = None

    @property
    def therapy_benefit(self) -> Literal["habilitative", "rehabilitative"] | None:
        """Which therapy benefit the representative should read, when the call
        settles it; representatives ask which one before they read a benefit.

        Speech or occupational therapy for a developmental diagnosis is
        habilitative, whatever the payer. Physical, occupational or speech
        therapy with no diagnosis or a non-developmental one is rehabilitative.
        Anything else is not settled here: ABA, physical therapy for a
        developmental diagnosis, and F81's educational codes.
        """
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
        """As ICD-10 writes it: the interview spells it and matches it."""
        return value.strip().upper()

    @field_validator("caller_last_initial")
    @classmethod
    def _one_spellable_letter(cls, value: str | None) -> str | None:
        """One Latin letter or nothing: both prompts speak it, and the interview
        spells it with the NATO alphabet, which has nothing for anything else."""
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
        """Five ASCII digits or nothing: the navigator keys it, and a menu asking
        for the member's ZIP wants exactly five. `\\d` would also admit other
        scripts' digits, which no keypad has."""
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
    """Load the shared console/test example independently of the working directory."""
    path = Path(__file__).resolve().parent.parent / "examples" / "call_spec.json"
    return parse_dispatch(path.read_text(encoding="utf-8"))


def sample_spec(**overrides: object) -> CallSpec:
    """The sample spec with fields replaced, validated like a real dispatch."""
    return CallSpec.model_validate(load_sample_spec().model_dump() | overrides)
