from unittest.mock import MagicMock, PropertyMock, patch

import pytest
from livekit.agents import llm
from pydantic import ValidationError

from dispatch import sample_spec as spec
from interview import InterviewAgent
from prompts import instructions

NAMED_PROMPTS = ["navigator", "verification"]


@pytest.mark.parametrize(
    ("prompt", "initial_phrase"),
    [("navigator", "last initial R,"), ("verification", "an initial: R.")],
)
def test_prompt_gives_the_name_and_initial(prompt: str, initial_phrase: str) -> None:
    text = instructions(
        prompt, spec(caller_first_name="Megan", caller_last_initial="R")
    )
    assert "Megan" in text
    assert initial_phrase in text


@pytest.mark.parametrize("prompt", NAMED_PROMPTS)
def test_prompt_without_last_initial_asks_for_no_initial(prompt: str) -> None:
    text = instructions(
        prompt, spec(caller_first_name="Megan", caller_last_initial=None)
    )
    assert "Megan" in text
    assert "last initial" not in text.lower()


@pytest.mark.parametrize("initial", ["Ñ", "Sm", "3", "."])
def test_unspellable_last_initial_is_rejected_at_dispatch(initial: str) -> None:
    with pytest.raises(ValidationError):
        spec(caller_last_initial=initial)


def test_blank_last_initial_means_none() -> None:
    assert spec(caller_last_initial="  ").caller_last_initial is None


def _rep_asked_name() -> llm.ChatContext:
    ctx = llm.ChatContext()
    ctx.add_message(
        role="user", content="Thanks for calling, this is Alice. May I have your name?"
    )
    return ctx


async def test_on_enter_speaks_the_handoff_opening_without_a_model_call() -> None:
    agent = InterviewAgent(
        spec=spec(), chat_ctx=_rep_asked_name(), opening="Hi Alice, this is Greta."
    )
    session = MagicMock()
    with patch.object(
        InterviewAgent, "session", new_callable=PropertyMock, return_value=session
    ):
        await agent.on_enter()
    session.say.assert_called_once_with(
        "Hi Alice, this is Greta.", add_to_chat_ctx=True
    )
    session.generate_reply.assert_not_called()


@pytest.mark.parametrize("opening", [None, "", "   "])
async def test_on_enter_stays_silent_without_an_opening(opening) -> None:
    agent = InterviewAgent(spec=spec(), chat_ctx=_rep_asked_name(), opening=opening)
    session = MagicMock()
    with patch.object(
        InterviewAgent, "session", new_callable=PropertyMock, return_value=session
    ):
        await agent.on_enter()
    session.say.assert_not_called()
    session.generate_reply.assert_not_called()


async def test_on_enter_speaks_the_opening_even_before_the_rep_is_on_record() -> None:
    agent = InterviewAgent(spec=spec(), opening="Hi, this is Greta.")
    session = MagicMock()
    with patch.object(
        InterviewAgent, "session", new_callable=PropertyMock, return_value=session
    ):
        await agent.on_enter()
    session.say.assert_called_once_with("Hi, this is Greta.", add_to_chat_ctx=True)
