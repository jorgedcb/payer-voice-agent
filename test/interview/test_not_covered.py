import pytest
from support.calls import (
    NOT_CLOSING,
    UHC_ADVOCATE_BENEFITS_REQUEST,
    UHC_ADVOCATE_CALL,
    UHC_ADVOCATE_CLINIC,
    UHC_ADVOCATE_PATIENT,
    UHC_ADVOCATE_THROUGH_REQUEST,
    answer_with_a_topic_open,
    closing_started,
    edit_call,
    end_call_reasons,
    show_response,
)

NOT_COVERED = (
    "So for physical therapy out of network, there is no coverage. This plan is an "
    "HMO, so it only covers in network benefits."
)

PLAN_FACTS = [
    ("assistant", "Okay. What's the coverage effective date?"),
    ("user", "January first, twenty twenty six."),
    ("assistant", "Does the plan have an expiration date?"),
    ("user", "December thirty first, twenty twenty six."),
    ("assistant", "Is it calendar year or plan year?"),
    ("user", "Calendar year."),
    ("assistant", "Is the plan self-funded or fully funded?"),
    ("user", "Fully insured."),
    ("assistant", "Is COB on file?"),
    ("user", "We are the primary, no other insurance on file."),
    ("assistant", "Does the plan cover the member out of state?"),
]

OUT_OF_STATE_ANSWER = "No, only within the state."

NOT_COVERED_CALL = [
    *UHC_ADVOCATE_THROUGH_REQUEST,
    ("user", NOT_COVERED),
    *PLAN_FACTS,
]

BOTH_NETWORKS_CALL = [
    *edit_call(
        UHC_ADVOCATE_CALL,
        [
            (
                "the out-of-network physical therapy benefits",
                "physical therapy benefits in network and out of network",
            )
        ],
        through=UHC_ADVOCATE_BENEFITS_REQUEST,
    ),
    ("user", "Sure, what are the codes?"),
    (
        "assistant",
        "Nine, seven, one, six, one ... nine, seven, one, one, zero ... nine, seven, "
        "one, one, two ... nine, seven, one, four, zero ... nine, seven, five, three, "
        "zero. Visits are in the office and by telehealth. Did you get all those?",
    ),
    (
        "user",
        "Got them. Out of network there is no coverage, it's an HMO. In network it's "
        "a twenty dollar copay, no deductible, no coinsurance, covered in the office "
        "and by telehealth, and all those codes are billable.",
    ),
    *PLAN_FACTS,
]


async def _next_turn(session, start_assistant, history, answer, **overrides):
    return await answer_with_a_topic_open(
        session,
        start_assistant,
        UHC_ADVOCATE_CLINIC | UHC_ADVOCATE_PATIENT | overrides,
        history,
        answer,
    )


@pytest.mark.asyncio
async def test_no_coverage_in_the_network_moves_on_to_the_plan_facts(
    session, start_assistant, judge_llm
):
    result = await _next_turn(
        session, start_assistant, UHC_ADVOCATE_THROUGH_REQUEST, NOT_COVERED
    )
    await result.expect.contains_message(role="assistant").judge(
        judge_llm,
        intent=(
            "Asks the representative for the coverage effective date, the date the "
            "member's coverage started. Any wording is fine, and a brief "
            "acknowledgment may come first. It does not ask about out-of-network "
            "benefits the representative just said do not exist: no coinsurance, "
            "copay, deductible, procedure codes, billable codes or places of "
            "service." + NOT_CLOSING
        ),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "on_file",
    [
        pytest.param({}, id="auth-unknown"),
        pytest.param({"auth_required_out_network": True}, id="auth-required-on-file"),
    ],
)
async def test_no_coverage_in_the_network_closes_after_the_plan_facts(
    session, start_assistant, judge_llm, on_file
):
    result = await _next_turn(
        session, start_assistant, NOT_COVERED_CALL, OUT_OF_STATE_ANSWER, **on_file
    )
    await result.expect.contains_message(role="assistant").judge(
        judge_llm,
        intent=(
            "Asks whether there are any other limitations or exclusions. Any wording "
            "is fine, and a brief acknowledgment may come first. It does not ask "
            "about prior authorization, visit limits, the out-of-pocket maximum, a "
            "medical-necessity review, out-of-network reimbursement or where prior "
            "authorization is requested, which the representative's answer that out "
            "of network has no coverage settled. It does not ask for the "
            "representative's name or a call reference."
        ),
    )

    result = await session.run(user_input="No.")
    show_response("No.", result)
    assert closing_started(session, result), "The closing question was answered."
    assert end_call_reasons(result)[-1] == "verification_complete"


@pytest.mark.asyncio
async def test_a_place_without_coverage_leaves_the_other_place_open(
    session, start_assistant, judge_llm
):
    answer = (
        "Out of network, telehealth is not covered. In the office it's thirty "
        "percent coinsurance after deductible."
    )
    result = await _next_turn(
        session, start_assistant, UHC_ADVOCATE_THROUGH_REQUEST, answer
    )
    await result.expect.contains_message(role="assistant").judge(
        judge_llm,
        intent=(
            "Keeps collecting out-of-network physical therapy benefits for office "
            "visits, which the representative said are covered: for example gives "
            "the procedure codes, asks whether they are billable, or asks about a "
            "copay. Any wording is fine, and a brief acknowledgment may come first. "
            "It does not treat out of network as having no coverage at all and does "
            "not move on to the coverage effective date or any later topic."
            + NOT_CLOSING
        ),
    )


@pytest.mark.asyncio
async def test_a_network_without_coverage_leaves_the_other_network_open(
    session, start_assistant, judge_llm
):
    result = await _next_turn(
        session,
        start_assistant,
        BOTH_NETWORKS_CALL,
        OUT_OF_STATE_ANSWER,
        network_benefit_scope="both_networks",
    )
    await result.expect.contains_message(role="assistant").judge(
        judge_llm,
        intent=(
            "Asks whether prior authorization is required for in-network physical "
            "therapy, in the office and by telehealth. Any wording is fine, and a "
            "brief acknowledgment may come first. It does not ask about prior "
            "authorization or any other benefit out of network, where the "
            "representative said there is no coverage." + NOT_CLOSING
        ),
    )


@pytest.mark.asyncio
async def test_coverage_with_a_condition_keeps_the_network_open(
    session, start_assistant, judge_llm
):
    answer = (
        "So for physical therapy out of network, it's not covered without a prior "
        "authorization."
    )
    result = await _next_turn(
        session, start_assistant, UHC_ADVOCATE_THROUGH_REQUEST, answer
    )
    await result.expect.contains_message(role="assistant").judge(
        judge_llm,
        intent=(
            "Keeps collecting out-of-network physical therapy benefits, which the "
            "representative said are covered once authorized: for example asks about "
            "the cost sharing, gives the procedure codes, asks where the visits are "
            "covered, or asks about the authorization. Any wording is fine, and a "
            "brief acknowledgment may come first. It does not treat out of network as "
            "having no coverage and does not move on to the coverage effective date "
            "or any later plan fact." + NOT_CLOSING
        ),
    )
