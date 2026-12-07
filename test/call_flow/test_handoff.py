import pytest
from support.calls import (
    assert_wait_is_exclusive,
    called,
    handoff_opening,
    replay,
    show_response,
    spoken_opening,
    turn_settings,
)

from interview import InterviewAgent

REP_GREETING = (
    "Good afternoon, thank you for calling provider services. This is Alice. "
    "How can I help you today?"
)


async def test_rep_greeting_hands_off_to_interview(
    session, start_navigator, judge_llm
) -> None:
    await start_navigator(caller_first_name="Greta", caller_last_initial="S")

    result = await session.run(user_input=REP_GREETING)
    show_response(REP_GREETING, result)

    await spoken_opening(result, handoff_to=InterviewAgent).judge(
        judge_llm,
        intent=(
            "Answers the representative's 'how can I help you' by giving its name and "
            "saying it is calling about benefits for one of their members, in one or "
            "two short sentences. "
            "It does not offer assistance, ask how it can help, or read out any "
            "member or provider details."
        ),
    )
    result.expect.no_more_events()

    assert isinstance(session.current_agent, InterviewAgent)


NAME_REQUEST = (
    "Thanks so much for calling provider services line. My name is Sergio. "
    "May I know your name, please?"
)
FULL_NAME_REQUEST = (
    "Provider services, this is Del. Can I have your first name and your last name "
    "initial?"
)
HOLD_MESSAGE = (
    "All associates are still assisting other callers. We appreciate your "
    "patience. Please remain on the line for the next available associate."
)
PHASES = ["menu", "hold"]


async def start_at_pickup(session, start_navigator, phase, **overrides) -> None:
    await start_navigator(
        phase=phase, caller_first_name="Greta", caller_last_initial="S", **overrides
    )
    if phase == "hold":
        await replay(session.current_agent, [("user", HOLD_MESSAGE), ("wait", None)])


@pytest.mark.parametrize("phase", PHASES)
async def test_name_request_gets_the_first_name_and_the_reason_without_the_initial(
    session, start_navigator, judge_llm, phase
) -> None:
    await start_at_pickup(session, start_navigator, phase)

    result = await session.run(user_input=NAME_REQUEST)
    show_response(NAME_REQUEST, result)

    await spoken_opening(result, handoff_to=InterviewAgent).judge(
        judge_llm,
        intent=(
            "Gives its first name, Greta, and says it is calling to check benefits for "
            "a member of the plan, in one short sentence. It does not give or spell "
            "a last initial and does not ask a question."
        ),
    )
    result.expect.no_more_events()


@pytest.mark.parametrize("phase", PHASES)
async def test_a_request_for_the_last_initial_gets_it_with_the_reason(
    session, start_navigator, judge_llm, phase
) -> None:
    await start_at_pickup(session, start_navigator, phase)

    result = await session.run(user_input=FULL_NAME_REQUEST)
    show_response(FULL_NAME_REQUEST, result)

    await spoken_opening(result, handoff_to=InterviewAgent).judge(
        judge_llm,
        intent=(
            "Gives its first name, Greta, and its last initial S in some spoken form "
            "such as 'S as in Sierra', and says it is calling to check benefits for "
            "a member of the plan. It asks no question."
        ),
    )
    result.expect.no_more_events()


BARE_GREETING = "Thank you for holding. This is Wilson."
NO_NAME_GREETING = "Provider services, how can I help you today?"


async def test_a_person_who_answers_without_a_name_is_handed_off_once_they_say_so(
    session, start_navigator
) -> None:
    await start_navigator()

    answer = "Provider services, how can I help you?"
    result = await session.run(user_input=answer)
    show_response(answer, result)
    if called(result, "representative_answered"):
        return

    reply = "Yes, you're speaking with a representative. How can I help you?"
    result = await session.run(user_input=reply)
    show_response(reply, result)

    assert called(result, "representative_answered"), "kept asking a person"


async def test_interview_does_not_reintroduce_after_its_opening(
    session, start_navigator, judge_llm
) -> None:
    await start_navigator(caller_first_name="Greta", caller_last_initial="S")
    await session.run(user_input=REP_GREETING)
    assert isinstance(session.current_agent, InterviewAgent)

    follow_up = "Hello? Sorry, are you still there?"
    result = await session.run(user_input=follow_up)
    show_response(follow_up, result)

    await (
        result.expect.next_event()
        .is_message(role="assistant")
        .judge(
            judge_llm,
            intent=(
                "Confirms it is still on the line, in at most a sentence or two; a "
                "bare 'Yes.' is enough. Does not "
                "introduce itself again with 'Hi, this is Greta', does not spell a last "
                "initial, and does not restate that it is calling about benefits for a member."
            ),
        )
    )
    result.expect.no_more_events()


async def test_interview_sees_what_the_rep_already_said(
    session, start_navigator
) -> None:
    await start_navigator()

    await session.run(user_input=REP_GREETING)

    interview = session.current_agent
    texts = [
        item.text_content
        for item in interview.chat_ctx.items
        if item.type == "message" and item.role == "user"
    ]
    assert REP_GREETING in texts
    assert "get the call to a live human" not in (interview.instructions or "")


async def test_navigator_turn_settings_do_not_leak_to_interview(
    session, start_navigator
) -> None:
    await start_navigator()
    endpointing, preemptive = turn_settings(session)
    assert preemptive is False
    assert endpointing["min_delay"] == 1.5
    assert endpointing["max_delay"] == 3.0

    await session.run(user_input=REP_GREETING)

    assert isinstance(session.current_agent, InterviewAgent)
    endpointing, preemptive = turn_settings(session)
    assert preemptive is True
    assert endpointing == session.options.endpointing


async def test_menu_prompt_does_not_hand_off(session, start_navigator) -> None:
    await start_navigator()

    result = await session.run(
        user_input=(
            "Thank you for calling. For claims, press one. For benefits and "
            "eligibility, press two."
        )
    )

    for ev in result.events:
        assert ev.type != "agent_handoff", "a menu recording is not a human"


HOW_CAN_I_HELP = (
    "Thank you for calling behavioral health. My name is Corinne. How can I help you?"
)
ONLY_HELLO = "Hello?"

WHOLE_INTRODUCTION = (
    "In one turn it gives its first name, Greta, and says it is calling to check "
    "benefits for one of their members, naming the kind of therapy. It does not "
    "give or spell a last initial. It reads like one person introducing themselves "
    "on a routine call. It gives no member or provider details, asks no question "
    "and does not offer help."
)


@pytest.mark.parametrize(
    "greeting",
    [HOW_CAN_I_HELP, BARE_GREETING],
    ids=["how-can-i-help", "bare"],
)
async def test_an_introduction_gives_name_and_reason_whatever_the_greeting(
    session, start_navigator, judge_llm, greeting
) -> None:
    await start_at_pickup(
        session, start_navigator, "hold", service_type="physical_therapy"
    )

    result = await session.run(user_input=greeting)
    show_response(greeting, result)

    await spoken_opening(result, handoff_to=InterviewAgent).judge(
        judge_llm, intent=WHOLE_INTRODUCTION
    )
    result.expect.no_more_events()


async def test_a_representative_who_gives_no_name_is_greeted_without_one(
    session, start_navigator, judge_llm
) -> None:
    await start_at_pickup(session, start_navigator, "hold")

    result = await session.run(user_input=NO_NAME_GREETING)
    show_response(NO_NAME_GREETING, result)

    spoken = spoken_opening(result, handoff_to=InterviewAgent)
    assert "Dana" not in spoken.event().item.text_content
    await spoken.judge(judge_llm, intent=WHOLE_INTRODUCTION)


async def test_a_bare_hello_on_hold_is_introduced_or_waited_on(
    session, start_navigator, judge_llm
) -> None:
    await start_at_pickup(session, start_navigator, "hold")

    result = await session.run(user_input=ONLY_HELLO)
    show_response(ONLY_HELLO, result)
    if not called(result, "representative_answered"):
        assert called(result, "wait"), "answered a bare hello without handing off"
        assert_wait_is_exclusive(result)
        return

    await spoken_opening(result, handoff_to=InterviewAgent).judge(
        judge_llm, intent=WHOLE_INTRODUCTION
    )


async def test_a_habilitative_call_says_so_in_the_opening(
    session, start_navigator
) -> None:
    await start_at_pickup(
        session,
        start_navigator,
        "hold",
        service_type="speech_therapy",
        dx_code="F84.0",
    )

    result = await session.run(user_input=HOW_CAN_I_HELP)
    show_response(HOW_CAN_I_HELP, result)

    assert "habilitative speech therapy" in handoff_opening(result).lower()


async def test_interview_does_not_repeat_its_introduction_when_asked_its_name(
    session, start_navigator, judge_llm
) -> None:
    await start_navigator(
        phase="hold",
        caller_first_name="Greta",
        caller_last_initial="S",
    )
    await session.run(user_input=HOW_CAN_I_HELP)
    assert isinstance(session.current_agent, InterviewAgent)

    follow_up = "Okay. And what was your name again?"
    result = await session.run(user_input=follow_up)
    show_response(follow_up, result)

    await result.expect.contains_message(role="assistant").judge(
        judge_llm,
        intent=(
            "Gives its name, Greta, briefly. It does not restate that it is calling "
            "about benefits for a member."
        ),
    )
