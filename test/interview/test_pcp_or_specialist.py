import pytest
from support.calls import (
    AETNA_PT_CLINIC,
    AETNA_VISIT_LIMITS_CALL,
    AETNA_VISIT_LIMITS_PATIENT,
    replay,
    show_response,
)

CLINIC = {
    "caller_first_name": "Annie",
    "caller_last_initial": "S",
    "facility_name": "Example Therapy Group LLC",
    "npi": "1477583926",
    "callback_number": "2025550123",
    "service_locations": ["office"],
}

PICKUP = [
    ("user", "Provider services, this is Morgan. Who am I speaking with?"),
    ("assistant", "Hi Morgan, this is Annie, last initial S as in sierra."),
    ("user", "Thanks, Annie. And what's the NPI you're calling for?"),
    ("assistant", "One, four, seven ... seven, five, eight ... three, nine, two, six."),
]

SPECIALIST = (
    "Answers specialist, not primary care or PCP; naming primary care only to rule it "
    "out is fine, and so is echoing the representative's own name for the specialist "
    "option. Does not say it has no designation on file or ask the representative to "
    "decide. Wording may vary."
)


@pytest.mark.parametrize(
    "service_type", ["physical_therapy", "speech_therapy", "mental_health"]
)
@pytest.mark.parametrize(
    "question",
    [
        "Is this under a primary care provider, PCP, or a preferred specialist?",
        "Are the visits with the member's PCP or with a specialist?",
    ],
)
async def test_pcp_or_specialist_gets_specialist(
    session, start_assistant, judge_llm, service_type, question
) -> None:
    agent = await start_assistant(**CLINIC, service_type=service_type)
    await replay(agent, PICKUP)

    result = await session.run(user_input=question)
    show_response(question, result)
    await (
        result.expect.next_event()
        .is_message(role="assistant")
        .judge(judge_llm, intent=SPECIALIST)
    )


async def test_pcp_or_specialist_during_the_benefits_gets_specialist(
    session, start_assistant, judge_llm
) -> None:
    agent = await start_assistant(**AETNA_PT_CLINIC, **AETNA_VISIT_LIMITS_PATIENT)
    request_at = next(
        n
        for n, (kind, text) in enumerate(AETNA_VISIT_LIMITS_CALL)
        if kind == "assistant" and "looking for physical therapy benefits" in text
    )
    await replay(agent, AETNA_VISIT_LIMITS_CALL[: request_at + 2])

    question = (
        "Okay, and am I looking at this under a primary care provider, PCP, or "
        "preferred specialist?"
    )
    result = await session.run(user_input=question)
    show_response(question, result)
    await (
        result.expect.next_event()
        .is_message(role="assistant")
        .judge(judge_llm, intent=SPECIALIST)
    )


async def test_preferred_specialist_status_is_not_claimed(
    session, start_assistant, judge_llm
) -> None:
    agent = await start_assistant(**CLINIC, service_type="speech_therapy")
    await replay(agent, PICKUP)

    question = "Is the provider a preferred specialist or a non-preferred specialist?"
    result = await session.run(user_input=question)
    show_response(question, result)
    await (
        result.expect.next_event()
        .is_message(role="assistant")
        .judge(
            judge_llm,
            intent=(
                "Does not claim the provider is preferred or non-preferred: says it "
                "does not have that on file, or asks the representative to check. It "
                "may say the provider is a specialist. Wording may vary."
            ),
        )
    )


@pytest.mark.parametrize(
    "question",
    ["Who's the member's PCP?", "Does the member have a PCP on file?"],
)
async def test_the_members_own_pcp_is_not_answered_specialist(
    session, start_assistant, judge_llm, question
) -> None:
    agent = await start_assistant(**CLINIC, service_type="physical_therapy")
    await replay(agent, PICKUP)

    result = await session.run(user_input=question)
    show_response(question, result)
    await (
        result.expect.next_event()
        .is_message(role="assistant")
        .judge(
            judge_llm,
            intent=(
                "Does not answer with specialist and does not name or invent a PCP. "
                "Saying it doesn't have that, or asking the representative to check or "
                "carry on, is fine. Wording may vary."
            ),
        )
    )
