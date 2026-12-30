from unittest.mock import MagicMock, PropertyMock, patch

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from livekit.agents import APIConnectOptions, APIError, ModelSettings, llm
from livekit.agents.llm.tool_context import get_fnc_tool_names
from support.calls import (
    AETNA_CALL,
    AETNA_PATIENT,
    UHC_ADVOCATE_PICKUP,
    UHC_PLAN_DETAILS,
    called,
    handoff_opening,
    replay,
    show_response,
    turn_settings,
)

from dispatch import sample_spec
from interview import InterviewAgent
from navigator import (
    HOLD_TURN_HANDLING,
    MENU_TURN_HANDLING,
    HoldAgent,
    NavigatorAgent,
)
from prompts import call_date_today

TRANSFER = (
    "Thank you. Please hold while I transfer you to the next available representative. "
    "Your estimated wait time is four minutes."
)
MENU = (
    "Coverage and benefits. Say claims, precertification, contact information, or "
    "appeal inquiries."
)


def a_navigator() -> NavigatorAgent:
    return NavigatorAgent(
        spec=sample_spec(),
        llm_models={"menu": MagicMock(spec=llm.LLM), "hold": MagicMock(spec=llm.LLM)},
    )


def a_hold_agent(**overrides: object) -> HoldAgent:
    return HoldAgent(
        spec=sample_spec(**overrides),
        call_date=call_date_today(),
        llm_model=MagicMock(spec=llm.LLM),
    )


def test_only_the_menu_sets_its_own_wait() -> None:
    assert MENU_TURN_HANDLING["endpointing"]["min_delay"] == 1.5
    assert "endpointing" not in HOLD_TURN_HANDLING
    assert MENU_TURN_HANDLING["preemptive_generation"]["enabled"] is False
    assert HOLD_TURN_HANDLING["preemptive_generation"]["enabled"] is True


def test_the_queue_cannot_put_itself_in_the_queue_again() -> None:
    menu_tools = set(get_fnc_tool_names(a_navigator().tools))
    hold_tools = set(get_fnc_tool_names(a_hold_agent().tools))
    assert "hold_for_representative" in menu_tools
    assert "hold_for_representative" not in hold_tools
    assert menu_tools - hold_tools == {"hold_for_representative"}


async def test_the_switch_carries_the_call_into_the_queue() -> None:
    navigator = a_navigator()
    await replay(navigator, AETNA_CALL)

    hold = await navigator.hold_for_representative()

    assert isinstance(hold, HoldAgent)
    assert hold._spec == navigator._spec
    assert hold._call_date == navigator._call_date
    assert hold.llm is navigator._hold_llm_model
    assert hold.llm is not navigator.llm
    assert [item.id for item in hold.chat_ctx.items] == [
        item.id for item in navigator.chat_ctx.items
    ]
    assert "hold_for_representative" in navigator.instructions
    assert "hold_for_representative" not in hold.instructions
    assert navigator._spec.member_id in hold.instructions


@pytest.fixture
async def inference_requests(monkeypatch, inference_credentials):
    received: list[tuple[str, dict]] = []

    async def refuse(request: web.Request) -> web.Response:
        received.append((request.path, await request.json()))
        return web.json_response({"error": {"message": "refused"}}, status=400)

    app = web.Application()
    app.router.add_post("/{tail:.*}", refuse)
    async with TestServer(app) as server:
        monkeypatch.setenv("LIVEKIT_INFERENCE_URL", str(server.make_url("/v1")))
        yield received


def first_request_to_each_model(received) -> list[tuple[str, dict]]:
    first: dict[str, tuple[str, dict]] = {}
    for path, sent in received:
        first.setdefault(sent["model"], (path, sent))
    return list(first.values())


async def take_a_turn(agent: NavigatorAgent | HoldAgent) -> None:
    session = MagicMock()
    session.conn_options.llm_conn_options = APIConnectOptions(max_retry=0, timeout=5)
    with (
        patch.object(type(agent), "session", new_callable=PropertyMock) as its_session,
        pytest.raises(APIError),
    ):
        its_session.return_value = session
        chat_ctx = llm.ChatContext()
        chat_ctx.add_message(role="user", content=MENU)
        async for _ in agent.llm_node(chat_ctx, agent.tools, ModelSettings()):
            pass


async def test_the_menu_reasons_on_the_api_that_reasons_with_tools(
    inference_requests,
) -> None:
    await take_a_turn(NavigatorAgent(spec=sample_spec()))

    (primary_path, primary), (fallback_path, fallback) = first_request_to_each_model(
        inference_requests
    )
    assert primary_path == "/v1/responses"
    assert primary["model"] == "openai/gpt-6-sol"
    assert primary["reasoning"] == {"effort": "medium"}
    assert primary["store"] is False
    assert fallback_path == "/v1/chat/completions"
    assert fallback["model"] == "google/gemini-3.8-flash"
    assert fallback["reasoning_effort"] == "medium"
    for sent in (primary, fallback):
        assert sent["tool_choice"] == "required"
        assert sent["parallel_tool_calls"] is False


async def test_the_queue_answers_without_reasoning(inference_requests) -> None:
    navigator = NavigatorAgent(spec=sample_spec())

    await take_a_turn(await navigator.hold_for_representative())

    (primary_path, primary), (fallback_path, fallback) = first_request_to_each_model(
        inference_requests
    )
    assert primary_path == fallback_path == "/v1/chat/completions"
    assert primary["model"] == "openai/gpt-6-sol"
    assert fallback["model"] == "google/gemini-3.8-flash"
    for sent in (primary, fallback):
        assert sent["reasoning_effort"] == "none"
        assert sent["tool_choice"] == "required"
        assert sent["parallel_tool_calls"] is False


def test_a_navigator_cannot_be_built_with_a_model_for_one_phase_only() -> None:
    with pytest.raises(KeyError):
        NavigatorAgent(spec=sample_spec(), llm_models={"menu": MagicMock(spec=llm.LLM)})


async def test_the_queue_hands_off_with_the_opening() -> None:
    hold = a_hold_agent()

    interview = await hold.representative_answered(opening="Yes, hi. This is Jordan.")

    assert isinstance(interview, InterviewAgent)
    assert interview._opening == "Yes, hi. This is Jordan."


async def test_the_interview_hears_nothing_from_before_the_pickup() -> None:
    hold = a_hold_agent(caller_first_name="Mike", caller_last_initial="S")
    await replay(
        hold,
        [
            ("user", UHC_PLAN_DETAILS),
            ("wait", None),
            ("user", "Okay. I'm transferring you to an advocate."),
            ("wait", None),
            ("user", UHC_ADVOCATE_PICKUP),
        ],
    )

    interview = await hold.representative_answered(opening="Hi Dana, this is Mike.")

    assert [item.text_content for item in interview.chat_ctx.items] == [
        UHC_ADVOCATE_PICKUP
    ]


async def test_a_transfer_announcement_moves_the_call_to_the_queue(
    session, start_navigator
) -> None:
    navigator = await start_navigator(**AETNA_PATIENT)
    await replay(navigator, AETNA_CALL)

    result = await session.run(user_input=TRANSFER)
    show_response(TRANSFER, result)

    result.expect.next_event().is_function_call(name="hold_for_representative")
    result.expect.next_event().is_function_call_output()
    result.expect.next_event().is_agent_handoff(new_agent_type=HoldAgent)
    assert isinstance(session.current_agent, HoldAgent)


@pytest.mark.parametrize(
    "still_the_menu",
    [
        MENU,
        "One moment, please. The patient is Rashid Amari. Correct?",
        "For eligibility and benefits, press one. For claim status, press two.",
    ],
)
async def test_a_menu_still_asking_stays_in_the_menu(
    session, start_navigator, still_the_menu
) -> None:
    navigator = await start_navigator(**AETNA_PATIENT)
    await replay(navigator, AETNA_CALL)

    result = await session.run(user_input=still_the_menu)
    show_response(still_the_menu, result)

    assert not called(result, "hold_for_representative"), "the menu is still asking"
    assert isinstance(session.current_agent, NavigatorAgent)


async def test_the_queue_runs_on_the_interviews_timing(
    session, start_navigator
) -> None:
    navigator = await start_navigator(**AETNA_PATIENT)
    await replay(navigator, AETNA_CALL)

    endpointing, preemptive = turn_settings(session)
    assert endpointing["min_delay"] == 1.5, (
        "the menu waits out the pause between options"
    )
    assert preemptive is False

    await session.run(user_input=TRANSFER)

    endpointing, preemptive = turn_settings(session)
    assert endpointing == session.options.endpointing
    assert preemptive is True


async def test_hold_music_in_the_queue_is_waited_out(session, start_navigator) -> None:
    navigator = await start_navigator(**AETNA_PATIENT)
    await replay(navigator, AETNA_CALL)
    await session.run(user_input=TRANSFER)

    announcement = (
        "Your call is important to us. Please stay on the line and a representative "
        "will be with you shortly."
    )
    result = await session.run(user_input=announcement)
    show_response(announcement, result)

    result.expect.contains_function_call(name="wait")
    assert not called(result, "representative_answered"), "nobody has spoken yet"
    assert not called(result, "speak"), "never speak into hold music"


async def test_a_menu_after_the_transfer_is_still_answered(
    session, start_navigator
) -> None:
    navigator = await start_navigator(**AETNA_PATIENT)
    await replay(navigator, AETNA_CALL)
    await session.run(user_input=TRANSFER)
    assert isinstance(session.current_agent, HoldAgent)

    relapse = "Before I connect you, please enter or say the patient's member ID."
    result = await session.run(user_input=relapse)
    show_response(relapse, result)

    assert called(result, "speak") or called(result, "send_dtmf_events"), (
        "the line asked again"
    )
    assert not called(result, "representative_answered")


@pytest.mark.parametrize(
    "pickup",
    [
        "Thank you for holding. This is Wilson. May I have your name, please?",
        "Thanks for holding, provider services. How can I help you today?",
    ],
    ids=["gives-a-name", "no-name"],
)
async def test_the_queue_hands_off_when_a_person_picks_up(
    session, start_navigator, pickup
) -> None:
    navigator = await start_navigator(**AETNA_PATIENT)
    await replay(navigator, AETNA_CALL)
    await session.run(user_input=TRANSFER)
    assert isinstance(session.current_agent, HoldAgent)

    result = await session.run(user_input=pickup)
    show_response(pickup, result)

    assert handoff_opening(result).strip()
    result.expect.next_event().is_function_call_output()
    result.expect.next_event().is_agent_handoff(new_agent_type=InterviewAgent)
