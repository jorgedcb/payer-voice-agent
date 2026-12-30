import pytest
from support.calls import (
    NOT_CLOSING,
    UHC_ADVOCATE_CALL,
    UHC_ADVOCATE_CLINIC,
    UHC_ADVOCATE_COPAY_ANSWER,
    UHC_ADVOCATE_PATIENT,
    answer_with_a_topic_open,
)


async def _next_turn(session, start_assistant, history, answer):
    return await answer_with_a_topic_open(
        session,
        start_assistant,
        UHC_ADVOCATE_CLINIC | UHC_ADVOCATE_PATIENT,
        history,
        answer,
    )


@pytest.mark.asyncio
async def test_effective_date_is_asked_after_the_copay(
    session, start_assistant, judge_llm
):
    result = await _next_turn(
        session, start_assistant, UHC_ADVOCATE_CALL, UHC_ADVOCATE_COPAY_ANSWER
    )
    await result.expect.contains_message(role="assistant").judge(
        judge_llm,
        intent=(
            "Asks the representative for the coverage effective date, the date the "
            "member's coverage started, or asks them to confirm a start date. Any "
            "wording is fine, and a brief acknowledgment may come first. It does not "
            "skip to the expiration or termination date, the benefit year, funding, "
            "coordination of benefits or any later topic." + NOT_CLOSING
        ),
    )


@pytest.mark.asyncio
async def test_benefit_year_is_asked_after_the_expiration_date(
    session, start_assistant, judge_llm
):
    history = [
        *UHC_ADVOCATE_CALL,
        ("user", UHC_ADVOCATE_COPAY_ANSWER),
        ("assistant", "What's the coverage effective date?"),
        ("user", "March first, twenty twenty four."),
        ("assistant", "Does the plan have an expiration date?"),
    ]
    result = await _next_turn(session, start_assistant, history, "No termination date.")
    await result.expect.contains_message(role="assistant").judge(
        judge_llm,
        intent=(
            "Asks the representative whether the plan runs on a calendar year, a "
            "plan or service year, or a contract year, or asks them to confirm which. "
            "Any wording is fine, and a brief acknowledgment may come first. It does "
            "not go on to funding, coordination of benefits, out-of-state coverage or "
            "any later topic." + NOT_CLOSING
        ),
    )


@pytest.mark.asyncio
async def test_funding_is_asked_after_the_benefit_year(
    session, start_assistant, judge_llm
):
    history = [
        *UHC_ADVOCATE_CALL,
        ("user", UHC_ADVOCATE_COPAY_ANSWER),
        ("assistant", "What's the coverage effective date?"),
        ("user", "March first, twenty twenty four."),
        ("assistant", "Does the plan have an expiration date?"),
        ("user", "No termination date."),
        ("assistant", "Is it calendar year or plan year?"),
    ]
    result = await _next_turn(session, start_assistant, history, "Calendar year.")
    await result.expect.contains_message(role="assistant").judge(
        judge_llm,
        intent=(
            "Asks the representative whether the plan is self-funded or fully "
            "funded (or fully insured), or asks them to confirm its funding. Any "
            "wording is fine, and a brief acknowledgment may come first. It does not "
            "go on to coordination of benefits, out-of-state coverage or any later "
            "topic." + NOT_CLOSING
        ),
    )


@pytest.mark.asyncio
async def test_effective_date_the_representative_gave_is_not_asked_again(
    session, start_assistant, judge_llm
):
    result = await _next_turn(
        session,
        start_assistant,
        UHC_ADVOCATE_CALL,
        "None. And the coverage has been effective since March first, twenty "
        "twenty four.",
    )
    await result.expect.contains_message(role="assistant").judge(
        judge_llm,
        intent=(
            "Moves on from the coverage effective date, which the representative "
            "just gave: asks the next open topic, such as the plan's expiration or "
            "termination date. Any wording is fine, and a brief acknowledgment may "
            "come first. It does not ask for the effective date or the date coverage "
            "started again." + NOT_CLOSING
        ),
    )
