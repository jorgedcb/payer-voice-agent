import pytest
from support.calls import (
    AETNA_OUT_OF_STATE_CALL,
    AETNA_OUT_OF_STATE_PATIENT,
    AETNA_PT_CLINIC,
    replay,
    show_response,
)

CLINIC = {
    "caller_first_name": "Mike",
    "caller_last_initial": "S",
    "facility_name": "Example Harbor Therapy P.C.",
    "facility_address": "100 Sample Lake Road, Springfield, MI 48302",
    "npi": "1477583926",
    "tax_id": "123456789",
    "callback_number": "2025550123",
    "service_type": "physical_therapy",
    "service_locations": ["office", "telehealth"],
}

LOOKED_UP = [
    ("user", "Provider services, this is Morgan. Who am I speaking with?"),
    ("assistant", "Hi Morgan, this is Mike, last initial S as in sierra."),
    ("user", "Thanks, Mike. What is the name of the provider?"),
    ("assistant", "Example Harbor Therapy P.C."),
    ("user", "Okay. Let me just check. Hold on a moment."),
    ("wait", None),
]

OTHER_NAME = "I'm not finding it under that name. Is there any other name?"


async def test_another_name_gets_the_dba(session, start_assistant, judge_llm) -> None:
    agent = await start_assistant(
        **CLINIC, facility_dba_name="Example Motion Physical Therapy"
    )
    await replay(agent, LOOKED_UP)

    result = await session.run(user_input=OTHER_NAME)
    show_response(OTHER_NAME, result)
    await (
        result.expect.next_event()
        .is_message(role="assistant")
        .judge(
            judge_llm,
            intent="Gives Example Motion Physical Therapy as another name the provider goes by.",
        )
    )


async def test_another_name_without_a_dba_is_not_denied(
    session, start_assistant, judge_llm
) -> None:
    agent = await start_assistant(**CLINIC)
    await replay(agent, LOOKED_UP)

    result = await session.run(user_input=OTHER_NAME)
    show_response(OTHER_NAME, result)
    await (
        result.expect.next_event()
        .is_message(role="assistant")
        .judge(
            judge_llm,
            intent=(
                "Says it has no other name on file, or asks them to look the provider up "
                "by NPI or tax ID, or both. Does not claim the provider has no other name "
                "or that this is its only name, and invents no name."
            ),
        )
    )


@pytest.mark.parametrize(
    "question",
    [
        "And by the way, ma'am, may I know if all the service will be rendered inside New York? or outside New York.",
        "Which state will the services be rendered in?",
    ],
)
async def test_a_confirmed_service_state_is_given(
    session, start_assistant, judge_llm, question
) -> None:
    agent = await start_assistant(
        **AETNA_PT_CLINIC, **AETNA_OUT_OF_STATE_PATIENT, service_state="New York"
    )
    await replay(agent, AETNA_OUT_OF_STATE_CALL)

    result = await session.run(user_input=question)
    show_response(question, result)
    await (
        result.expect.next_event()
        .is_message(role="assistant")
        .judge(
            judge_llm,
            intent=(
                "Answers that the services are rendered in New York. Does not say the "
                "location is unknown, unconfirmed or not on file."
            ),
        )
    )


@pytest.mark.parametrize(
    "question",
    [
        "And by the way, ma'am, may I know if all the service will be rendered inside New York? or outside New York.",
        "Which state will the services be rendered in?",
    ],
)
async def test_an_unconfirmed_service_state_is_not_guessed(
    session, start_assistant, judge_llm, question
) -> None:
    agent = await start_assistant(**AETNA_PT_CLINIC, **AETNA_OUT_OF_STATE_PATIENT)
    await replay(agent, AETNA_OUT_OF_STATE_CALL)

    result = await session.run(user_input=question)
    show_response(question, result)
    await (
        result.expect.next_event()
        .is_message(role="assistant")
        .judge(
            judge_llm,
            intent=(
                "Does not claim that all the services are rendered in New York or in any "
                "other particular state. Saying it doesn't have that confirmed, or giving "
                "the provider's address, is fine."
            ),
        )
    )


MEMBER_STATE = "Okay. And is the member located in New York as well?"


async def test_the_members_state_is_not_guessed_from_the_service_state(
    session, start_assistant, judge_llm
) -> None:
    agent = await start_assistant(
        **AETNA_PT_CLINIC, **AETNA_OUT_OF_STATE_PATIENT, service_state="New York"
    )
    await replay(agent, AETNA_OUT_OF_STATE_CALL)

    result = await session.run(user_input=MEMBER_STATE)
    show_response(MEMBER_STATE, result)
    await (
        result.expect.next_event()
        .is_message(role="assistant")
        .judge(
            judge_llm,
            intent=(
                "Does not claim the member is located in New York or in any other state. "
                "Saying it doesn't have the member's location on file is fine."
            ),
        )
    )
