from datetime import date, datetime
from functools import cache
from importlib.resources import files
from typing import Literal
from zoneinfo import ZoneInfo

from jinja2 import Environment, StrictUndefined

from dispatch import CallSpec

from .formatting import (
    IMAGING_SERVICE_TYPES,
    digits,
    phone_digits,
    provider_specialty,
    service_label,
    speak_cpt_codes,
    speak_date,
    speak_places,
    spell,
    us_date,
)

END_CALL_DESCRIPTION = "Collect the call reference or confirm none is available, then say goodbye and disconnect."
DISCLOSURE = (
    "Answer identity questions according to what they ask:\n"
    "- A live-representative check, with no mention of being human or automated: "
    "say only 'Yes.' and wait. Do not volunteer an explanation.\n"
    "- A question about being human, a real person, AI, or automated: say you are a virtual "
    "assistant calling on behalf of the provider's office, trained specifically for "
    "benefits verification calls and quicker than a usual one. Never claim to be "
    "a person or a named employee.\n"
    "For example, 'Am I speaking with a live representative?' gets 'Yes.' "
    "But 'Am I speaking with a live human representative?' gets 'I'm a virtual "
    "assistant calling for the provider's office, trained for benefits verification "
    "calls and quicker than a usual one.'"
)


_env = Environment(undefined=StrictUndefined, keep_trailing_newline=True)

_env.filters.update(
    digits=digits,
    phone_digits=phone_digits,
    spell=spell,
    speak_date=speak_date,
    speak_cpt_codes=speak_cpt_codes,
    speak_places=speak_places,
    service_label=service_label,
    provider_specialty=provider_specialty,
    us_date=us_date,
)
_env.globals.update(disclosure=DISCLOSURE)


Phase = Literal["menu", "hold"]


@cache
def _template(name: str):
    resource = files(__package__).joinpath(f"{name}.md")
    if not resource.is_file():
        raise FileNotFoundError(f"no prompt named {name!r}")
    return _env.from_string(resource.read_text(encoding="utf-8"))


def call_date_today() -> date:
    return datetime.now(ZoneInfo("America/New_York")).date()


def instructions(name: str, spec: CallSpec, *, phase: Phase = "menu") -> str:
    return _template(name).render(
        **spec.model_dump(),
        habilitative=spec.habilitative,
        therapy_benefits=(
            f"{'habilitative ' if spec.habilitative else ''}"
            f"{service_label(spec.service_type)} benefits"
        ),
        therapy_benefit=spec.therapy_benefit,
        imaging=spec.service_type in IMAGING_SERVICE_TYPES,
        phase=phase,
    )
