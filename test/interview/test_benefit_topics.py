import re
from itertools import product

import pytest

from dispatch import sample_spec
from prompts import instructions

_TOPIC = re.compile(r"^### \d+\. (.+)$", re.M)


def titles(**overrides: object) -> list[str]:
    return _TOPIC.findall(instructions("verification", sample_spec(**overrides)))


def test_topics_follow_what_the_call_asks() -> None:
    assert titles() == [
        "Benefits for physical therapy",
        "Provider network status",
        "Coverage effective date",
        "Coverage expiration date",
        "Benefit year type and benefit period end date",
        "Funding",
        "Coordination of benefits",
        "Out-of-state coverage",
        "Prior authorization",
        "Visit limits",
        "Visit limit type and visits used",
        "Out-of-pocket maximum applies to the service",
        "Copay counts toward the out-of-pocket maximum",
        "Deductible counts toward the out-of-pocket maximum",
        "Medical-necessity review",
        "Out-of-network reimbursement",
    ]
    assert titles(network_benefit_scope="provider_network")[:2] == [
        "Provider network status",
        "Benefits for physical therapy",
    ]
    left_out = set(titles()) - set(
        titles(
            auth_required_in_network=True,
            auth_required_out_network=True,
            pre_cert_contact_on_file=True,
            ask_visit_limits=False,
            ask_mnr=False,
        )
    )
    assert left_out == {
        "Prior authorization",
        "Visit limits",
        "Visit limit type and visits used",
        "Medical-necessity review",
    }


def test_every_spec_renders_distinct_topics() -> None:
    services = ["physical_therapy", "speech_therapy", "mental_health"]
    auths = [None, True, False]
    for scope, contract, service, dx, auth_in, auth_out, phone, limits, mnr in product(
        ["both_networks", "provider_network"],
        ["in_network", "out_of_network", None],
        services,
        ["", "F84.0"],
        auths,
        auths,
        [True, False],
        [True, False],
        [True, False],
    ):
        spec = sample_spec(
            network_benefit_scope=scope,
            contract_network=contract,
            service_type=service,
            dx_code=dx,
            auth_required_in_network=auth_in,
            auth_required_out_network=auth_out,
            pre_cert_contact_on_file=phone,
            ask_visit_limits=limits,
            ask_mnr=mnr,
        )
        prompt = instructions("verification", spec)
        rendered = _TOPIC.findall(prompt)
        assert rendered and len(rendered) == prompt.count("\n### ")
        assert len(set(rendered)) == len(rendered)


ASKS_WHERE_AUTH_IS_REQUESTED = "the department that handles prior authorizations"


@pytest.mark.parametrize(
    ("auth_in", "auth_out", "phone_on_file", "asks"),
    [
        (None, None, False, True),
        (True, True, False, True),
        (True, False, False, True),
        (False, False, False, False),
        (None, None, True, False),
        (True, True, True, False),
    ],
)
def test_where_auth_is_requested_is_asked_only_without_a_number_on_file(
    auth_in: bool | None, auth_out: bool | None, phone_on_file: bool, asks: bool
) -> None:
    spec = sample_spec(
        auth_required_in_network=auth_in,
        auth_required_out_network=auth_out,
        pre_cert_contact_on_file=phone_on_file,
    )
    prompt = instructions("verification", spec)
    assert (ASKS_WHERE_AUTH_IS_REQUESTED in prompt) is asks
    assert (
        "Prior authorization"
        in titles(
            auth_required_in_network=auth_in,
            auth_required_out_network=auth_out,
            pre_cert_contact_on_file=phone_on_file,
        )
    ) is (asks or auth_in is None or auth_out is None)
