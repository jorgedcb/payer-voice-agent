import asyncio
import itertools
import json
import re
from collections.abc import Callable
from unittest.mock import MagicMock

import pytest
from livekit.agents import (
    DEFAULT_API_CONNECT_OPTIONS,
    AgentSession,
    UserInputTranscribedEvent,
    UserStateChangedEvent,
    llm,
)
from support.calls import replay, show_response
from support.navigator import (
    asks_for_a_person,
    gives,
    hears,
    spoken,
    states_the_reason,
    waited,
)

from dispatch import sample_spec
from navigator import NOT_SAID, LineSpeech, NavigatorAgent

PROVIDER_QUESTION = (
    "Thank you for calling the behavioral health provider line. Calls may be "
    "recorded. Are you calling as a health care provider?"
)
INTRO = (
    "Thanks. I'm Robin, the virtual assistant for this line. I can look up "
    "eligibility, benefits, claims and authorizations for your patients, and I can "
    "get you to the right team."
)
OPEN_QUESTION = "So, what can I help you with today?"
NOTHING_HEARD = "Sorry, I didn't hear anything. What question can I answer for you?"
STILL_THERE = "Are you still there?"
NEEDS_A_RESPONSE = (
    "To help you, I need a response from you, or this call may be disconnected."
)

ASSISTANT_CALL = [
    ("user", PROVIDER_QUESTION),
    ("speak", "Yes"),
    ("user", f"{INTRO} {OPEN_QUESTION}"),
    ("speak", "I need a representative for A B A therapy eligibility and benefits"),
]


class _ScriptedLLM(llm.LLM):
    def __init__(self) -> None:
        super().__init__()
        self.answer = ""
        self.while_thinking: Callable[[], None] = lambda: None
        self._ids = itertools.count()

    def chat(
        self, *, chat_ctx, tools=None, conn_options=DEFAULT_API_CONNECT_OPTIONS, **_
    ):
        return _ScriptedStream(
            self, chat_ctx=chat_ctx, tools=tools or [], conn_options=conn_options
        )


class _ScriptedStream(llm.LLMStream):
    async def _run(self) -> None:
        scripted = self._llm
        assert isinstance(scripted, _ScriptedLLM)
        scripted.while_thinking()
        call = llm.FunctionToolCall(
            name="speak",
            arguments=json.dumps({"text": scripted.answer}),
            call_id=f"call_{next(scripted._ids)}",
        )
        self._event_ch.send_nowait(
            llm.ChatChunk(
                id=call.call_id,
                delta=llm.ChoiceDelta(role="assistant", tool_calls=[call]),
            )
        )


class _Line:
    def __init__(self, session: AgentSession, model: _ScriptedLLM) -> None:
        self.session = session
        self.model = model

    def talks(self) -> None:
        self._state("listening", "speaking")

    def goes_quiet(self) -> None:
        self._state("speaking", "listening")

    def is_heard_saying(self, words: str) -> None:
        self.session.emit(
            "user_input_transcribed",
            UserInputTranscribedEvent(transcript=words, is_final=False),
        )

    async def asks(
        self, question: str, answer: str, while_thinking: Callable[[], None]
    ) -> str:
        self.talks()
        self.is_heard_saying(question)
        self.goes_quiet()
        self.model.answer = answer
        self.model.while_thinking = while_thinking
        result = await self.session.run(user_input=question)
        [output] = [
            ev.item.output for ev in result.events if ev.type == "function_call_output"
        ]
        return output

    def said(self) -> list[str]:
        return [call.args[0] for call in self.session.say.call_args_list]

    def _state(self, old: str, new: str) -> None:
        self.session.emit(
            "user_state_changed", UserStateChangedEvent(old_state=old, new_state=new)
        )


@pytest.fixture
async def line():
    model = _ScriptedLLM()
    navigator = NavigatorAgent(sample_spec(), llm_models={"menu": model, "hold": model})
    async with AgentSession() as session:
        await session.start(navigator)
        session.say = MagicMock()
        yield _Line(session, model)


async def test_an_answer_to_a_finished_turn_is_said(line) -> None:
    output = await line.asks(PROVIDER_QUESTION, "Yes", while_thinking=lambda: None)

    assert output != NOT_SAID
    assert line.said() == ["Yes"]


async def test_an_answer_the_assistant_talked_past_is_dropped(line) -> None:
    def goes_on() -> None:
        line.talks()
        line.is_heard_saying("I can also help with claims")

    output = await line.asks(INTRO, "Representative", while_thinking=goes_on)

    assert line.said() == [], "sent an answer the assistant had talked past"
    assert output == NOT_SAID


async def test_the_next_finished_question_is_answered_after_a_drop(line) -> None:
    def goes_on() -> None:
        line.talks()
        line.is_heard_saying("I can also help with claims")
        line.goes_quiet()

    await line.asks(INTRO, "Representative", while_thinking=goes_on)
    output = await line.asks(OPEN_QUESTION, "Representative", lambda: None)

    assert output != NOT_SAID
    assert line.said() == ["Representative"]


async def test_noise_without_words_delays_the_answer_until_it_stops(line) -> None:
    def a_cough() -> None:
        line.talks()
        asyncio.get_running_loop().call_soon(line.goes_quiet)

    output = await line.asks(OPEN_QUESTION, "Representative", while_thinking=a_cough)

    assert output != NOT_SAID
    assert line.said() == ["Representative"]


async def test_endless_noise_without_words_stops_holding_the_answer() -> None:
    noise = LineSpeech(noise_wait_s=0.01)
    noise.join(speaking=True)
    noise.planning()

    assert await noise.answerable()


def _short(result) -> bool:
    words = re.sub(r"\b([A-Z]) (?=[A-Z]\b)", r"\1", spoken(result)).split()
    return 0 < len(words) <= 8


async def test_an_open_question_gets_a_short_answer(session, start_navigator) -> None:
    navigator = await start_navigator(service_type="mental_health")
    await replay(navigator, ASSISTANT_CALL[:2])

    turn = f"{INTRO} {OPEN_QUESTION}"
    result = await hears(session, turn)
    show_response(turn, result)

    assert asks_for_a_person(result), f"answered {spoken(result)!r}"
    assert _short(result), f"answer too long to be heard: {spoken(result)!r}"


REASON_QUESTION = (
    "Before I transfer you to an agent, I need to know the reason for your call. "
    "I can help with claims, benefits and more."
)


REASON_QUESTIONS = {
    "before-the-transfer": REASON_QUESTION,
    "what-for": "Okay. What do you need help with today?",
    "the-reason": "Sure. And what's the reason for your call?",
}


@pytest.mark.parametrize("question", REASON_QUESTIONS.values(), ids=REASON_QUESTIONS)
async def test_the_reason_for_a_transfer_still_asks_for_a_person(
    session, start_navigator, question
) -> None:
    navigator = await start_navigator(service_type="mental_health")
    await replay(navigator, [*ASSISTANT_CALL[:3], ("speak", "Representative")])

    result = await hears(session, question)
    show_response(question, result)

    assert asks_for_a_person(result), f"answered {spoken(result)!r}"
    assert states_the_reason(result), f"answered {spoken(result)!r}"
    assert _short(result), f"answer too long to be heard: {spoken(result)!r}"


TO_THE_REASON = [
    *ASSISTANT_CALL[:3],
    ("speak", "Representative"),
    ("user", REASON_QUESTION),
    ("speak", "Representative for eligibility and benefits"),
]
REASON_REPROMPT = "Sorry, I didn't catch that. What's the reason for your call?"
NOT_FOUND_OFFER = (
    "One moment while I look that up. The benefit information I give is an "
    "estimate. I'm sorry, I couldn't find benefit information for this member. "
    "Would you like to check benefits for another member?"
)


async def test_a_reasked_reason_still_asks_for_a_person(
    session, start_navigator
) -> None:
    navigator = await start_navigator(service_type="mental_health")
    await replay(navigator, TO_THE_REASON)

    result = await hears(session, REASON_REPROMPT)
    show_response(REASON_REPROMPT, result)

    assert asks_for_a_person(result), f"answered {spoken(result)!r}"
    assert _short(result), f"answer too long to be heard: {spoken(result)!r}"


async def test_an_offer_to_check_another_member_gets_no_no(
    session, start_navigator
) -> None:
    navigator = await start_navigator(service_type="mental_health")
    await replay(navigator, TO_THE_REASON)

    result = await hears(session, NOT_FOUND_OFFER)
    show_response(NOT_FOUND_OFFER, result)

    assert asks_for_a_person(result), f"answered {spoken(result)!r}"
    assert not re.match(r"\W*no\b", spoken(result).lower()), (
        f"declined, and the assistant hangs up on a no: {spoken(result)!r}"
    )


MENU_REASON_CHOICE = (
    "Thank you for calling the provider line. Please tell me the reason for your "
    "call. You can say claims, or eligibility and benefits."
)


async def test_a_menu_listing_reasons_gets_the_option(session, start_navigator) -> None:
    await start_navigator(service_type="mental_health")

    result = await hears(session, MENU_REASON_CHOICE)
    show_response(MENU_REASON_CHOICE, result)

    assert states_the_reason(result), f"answered {spoken(result)!r}"
    assert not asks_for_a_person(result), (
        f"asked for a person instead of the option: {spoken(result)!r}"
    )


@pytest.mark.parametrize(
    "history,reprompt",
    [
        (ASSISTANT_CALL, NOTHING_HEARD),
        ([*ASSISTANT_CALL, ("user", NOTHING_HEARD), ("wait", None)], STILL_THERE),
        (
            [
                *ASSISTANT_CALL,
                ("user", NOTHING_HEARD),
                ("wait", None),
                ("user", STILL_THERE),
                ("wait", None),
            ],
            NEEDS_A_RESPONSE,
        ),
    ],
    ids=["nothing-heard", "still-there", "needs-a-response"],
)
async def test_a_reprompt_is_answered_not_waited_out(
    session, start_navigator, history, reprompt
) -> None:
    navigator = await start_navigator(service_type="mental_health")
    await replay(navigator, history)

    result = await hears(session, reprompt)
    show_response(reprompt, result)

    assert not waited(result), "waited while the assistant was waiting on an answer"
    assert asks_for_a_person(result), f"answered {spoken(result)!r}"
    assert _short(result), f"answer too long to be heard: {spoken(result)!r}"


DATE_OF_BIRTH_QUESTION = "Sure. What is the member's date of birth?"
DATE_OF_BIRTH_REPROMPT = (
    "Sorry, I didn't hear anything. What is the member's date of birth?"
)


async def test_a_reprompt_for_a_value_gets_the_value(session, start_navigator) -> None:
    navigator = await start_navigator(
        service_type="mental_health", member_date_of_birth="2016-03-22"
    )
    await replay(
        navigator,
        [
            *ASSISTANT_CALL,
            ("user", DATE_OF_BIRTH_QUESTION),
            ("speak", "March 22, 2016"),
        ],
    )

    result = await hears(session, DATE_OF_BIRTH_REPROMPT)
    show_response(DATE_OF_BIRTH_REPROMPT, result)

    assert not asks_for_a_person(result), f"asked for a person: {spoken(result)!r}"
    assert "2016" in spoken(result) or gives(result) == "03222016", (
        f"did not give the date of birth again: {spoken(result)!r}"
    )
