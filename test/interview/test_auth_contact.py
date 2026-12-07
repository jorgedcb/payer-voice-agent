import pytest
from support.calls import (
    ANTHEM_ABA_AUTH_QUESTION,
    ANTHEM_ABA_CALL,
    ANTHEM_ABA_LAST_ANSWER,
    ANTHEM_ABA_PATIENT,
    called,
    closing_started,
    edit_call,
    replay,
    show_response,
)

ASKS_WHERE_TO_REQUEST = (
    "Asks where the authorization is requested: the phone number of the department "
    "that handles prior authorizations, or the fax or portal used for them. No "
    "particular wording is required. It does not ask whether there are other "
    "limitations or exclusions, and does not start closing the call."
)

DOES_NOT_ASK_WHERE_TO_REQUEST = (
    "Moves on with the benefits check. It does not ask for a phone number, fax "
    "or portal for prior authorizations."
)

VOLUNTEERED_AUTH = (
    "All five codes need prior authorization, and with it they're covered in full."
)


@pytest.mark.asyncio
async def test_auth_required_is_followed_by_where_to_request_it(
    session, start_assistant, judge_llm
) -> None:
    agent = await start_assistant(**ANTHEM_ABA_PATIENT)
    await replay(agent, edit_call(ANTHEM_ABA_CALL, through=ANTHEM_ABA_AUTH_QUESTION))

    answer = "Correct."
    result = await session.run(user_input=answer)
    show_response(answer, result)

    assert not called(result, "end_call")
    await (
        result.expect.next_event()
        .is_message(role="assistant")
        .judge(judge_llm, intent=ASKS_WHERE_TO_REQUEST)
    )


@pytest.mark.asyncio
async def test_a_requirement_said_during_benefits_waits_for_its_topic(
    session, start_assistant, judge_llm
) -> None:
    agent = await start_assistant(**ANTHEM_ABA_PATIENT)
    await replay(
        agent,
        edit_call(
            ANTHEM_ABA_CALL,
            through="Okay. Can you check the in-network ABA therapy benefits for those "
            "codes and places of service?",
        ),
    )

    result = await session.run(user_input=VOLUNTEERED_AUTH)
    show_response(VOLUNTEERED_AUTH, result)

    await (
        result.expect.next_event()
        .is_message(role="assistant")
        .judge(
            judge_llm,
            intent="Continues the benefits check for these codes, for example by "
            "confirming coverage at each place of service or whether the codes are "
            "billable. It does not ask for a phone number, fax or portal for prior "
            "authorizations.",
        )
    )


@pytest.mark.asyncio
async def test_closing_waits_for_where_to_request_auth(
    session, start_assistant, judge_llm
) -> None:
    agent = await start_assistant(**ANTHEM_ABA_PATIENT)
    await replay(agent, ANTHEM_ABA_CALL)

    result = await session.run(user_input=ANTHEM_ABA_LAST_ANSWER)
    show_response(ANTHEM_ABA_LAST_ANSWER, result)

    assert not closing_started(session, result)
    await (
        result.expect.next_event()
        .is_message(role="assistant")
        .judge(judge_llm, intent=ASKS_WHERE_TO_REQUEST)
    )


@pytest.mark.asyncio
async def test_auth_required_on_file_asks_only_where_to_request_it(
    session, start_assistant, judge_llm
) -> None:
    agent = await start_assistant(
        **ANTHEM_ABA_PATIENT,
        auth_required_in_network=True,
        auth_required_out_network=True,
    )
    await replay(
        agent,
        edit_call(
            ANTHEM_ABA_CALL, through="Does the plan cover the member out of state?"
        ),
    )

    answer = "No, nothing out of state."
    result = await session.run(user_input=answer)
    show_response(answer, result)

    await (
        result.expect.next_event()
        .is_message(role="assistant")
        .judge(
            judge_llm,
            intent=ASKS_WHERE_TO_REQUEST
            + " It does not ask whether prior authorization is required.",
        )
    )


@pytest.mark.asyncio
async def test_no_auth_contact_when_auth_is_not_required(
    session, start_assistant, judge_llm
) -> None:
    agent = await start_assistant(**ANTHEM_ABA_PATIENT)
    await replay(
        agent,
        edit_call(
            ANTHEM_ABA_CALL,
            [
                (
                    VOLUNTEERED_AUTH,
                    "All five codes are covered in full, and no prior authorization is "
                    "required.",
                )
            ],
            through=ANTHEM_ABA_AUTH_QUESTION,
        ),
    )

    answer = "No, no authorization is needed."
    result = await session.run(user_input=answer)
    show_response(answer, result)

    await (
        result.expect.next_event()
        .is_message(role="assistant")
        .judge(judge_llm, intent=DOES_NOT_ASK_WHERE_TO_REQUEST)
    )


@pytest.mark.asyncio
async def test_auth_contact_given_with_the_answer_is_not_asked_again(
    session, start_assistant, judge_llm
) -> None:
    agent = await start_assistant(**ANTHEM_ABA_PATIENT)
    await replay(agent, edit_call(ANTHEM_ABA_CALL, through=ANTHEM_ABA_AUTH_QUESTION))

    answer = (
        "Correct. You'd call our utilization management line at eight hundred, five "
        "five five, zero one nine nine to request it."
    )
    result = await session.run(user_input=answer)
    show_response(answer, result)

    assert not called(result, "end_call")
    await (
        result.expect.next_event()
        .is_message(role="assistant")
        .judge(judge_llm, intent=DOES_NOT_ASK_WHERE_TO_REQUEST)
    )
