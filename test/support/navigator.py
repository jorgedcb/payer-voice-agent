"""Assertions and turn helpers for navigator behavior."""

import json
import re

from prompts.formatting import NATO_ALPHABET
from support.calls import assert_wait_is_exclusive, called, spoken_digits


async def hears(session, text: str, *, forbid: tuple[str, ...] = ()):
    """One payer utterance, and the navigator's turn in response.

    `forbid` names tools the turn must not call. They are checked first: a
    handoff makes the interview speak its opening, which the text check below
    would report only as stray text.

    Every test goes through here so one check runs on every turn: the agent
    produced no plain text. The navigator forces a tool call on each
    generation, so text should be impossible; if that guarantee ever breaks
    (an SDK change, a fallback provider that ignores "required") this fails
    on its own, rather than a test passing because the right words arrived
    through the wrong channel. Before the guarantee existed, asked to wait,
    the model said "Okay."
    """
    result = await session.run(user_input=text)
    for tool in forbid:
        assert not called(result, tool), (
            f"called {tool} on: {text}\nturn: {tool_calls(result)}"
        )
    stray = [
        ev.item.text_content
        for ev in result.events
        if ev.type == "message" and ev.item.role == "assistant" and ev.item.text_content
    ]
    assert not stray, f"navigator wrote text instead of calling a tool: {stray}"
    assert_wait_is_exclusive(result)
    return result


def tool_calls(result) -> list[tuple[str, str]]:
    """Every tool call this turn, by name with its raw arguments."""
    return [
        (ev.item.name, ev.item.arguments)
        for ev in result.events
        if ev.type == "function_call"
    ]


def spoken(result) -> str:
    """The words the agent said this turn, through the `speak` tool."""
    return " ".join(
        json.loads(ev.item.arguments)["text"]
        for ev in result.events
        if ev.type == "function_call" and ev.item.name == "speak"
    ).strip()


def presses(result) -> list[list[str]]:
    """The key sequences the agent sent this turn, one list per tool call."""
    return [
        json.loads(ev.item.arguments)["events"]
        for ev in result.events
        if ev.type == "function_call" and ev.item.name == "send_dtmf_events"
    ]


def assert_moved_to_the_queue(result) -> None:
    """The phase switch is silent too: it says that the menu is behind us, no more.

    It is an agent handoff, so what it must not do is reach the interview: nobody
    has spoken yet.
    """
    assert spoken(result) == "", f"spoke instead of waiting: {spoken(result)!r}"
    assert presses(result) == [], f"pressed instead of waiting: {presses(result)}"
    assert not called(result, "representative_answered"), (
        "handed off to the interview with nobody on the line"
    )
    result.expect.contains_function_call(name="hold_for_representative")


def assert_waited(result) -> None:
    """Waiting is the `wait` tool and nothing else: no words, no keys, no handoff."""
    assert stays_silent(result), (
        f"answered instead of waiting: {spoken(result)!r} {presses(result)}"
    )
    assert not any(ev.type == "agent_handoff" for ev in result.events)
    result.expect.contains_function_call(name="wait")


def waited(result) -> bool:
    """`assert_waited` as a check, for tests that pair each line with one."""
    try:
        assert_waited(result)
    except AssertionError:
        return False
    return True


def stays_silent(result) -> bool:
    """No words and no keys. Unlike `waited`, moving to the queue is allowed."""
    return spoken(result) == "" and presses(result) == []


# Whole words: "in-person" or "personal" is not a request for one.
_A_PERSON = re.compile(r"(?<![\w-])(representative|agent|person)s?(?![\w-])")


def asks_for_a_person(result) -> bool:
    """The agent asked for a representative this turn."""
    return bool(_A_PERSON.search(spoken(result).lower()))


def states_the_reason(result) -> bool:
    """The agent said it is calling about benefits or eligibility."""
    words = spoken(result).lower()
    return "benefit" in words or "eligib" in words


def keyed(result) -> str:
    """The digits keyed this turn, without a closing pound or star."""
    return spoken_digits("".join("".join(keys) for keys in presses(result)))


def gives(result) -> str:
    """The number given this turn, keyed or said, as digits."""
    return keyed(result) or spoken_digits(spoken(result))


def confirms(result) -> bool:
    """The agent answered a read-back with a yes."""
    return spoken(result).lower().startswith(("yes", "correct"))


def asks_for_a_person_or_says_why(result) -> bool:
    """Either answer gets an assistant's "how can I help" toward a person."""
    return asks_for_a_person(result) or states_the_reason(result)


# Every letter's NATO word, in either spelling of J and X.
_NATO_LETTER = {word.upper(): letter.upper() for letter, word in NATO_ALPHABET.items()}
_NATO_LETTER |= {"JULIET": "J", "XRAY": "X"}
# Words that join a letter to its NATO word: "W as in Whiskey", "W for Whiskey".
_JOINERS = {"AS", "IN", "FOR", "LIKE"}


def characters(text: str) -> str:
    """The letters and digits said, in order, however they were written.

    A lone letter, its NATO word, a digit or a digit word each count once; a
    letter said with its NATO word ("W as in Whiskey", "W for Whiskey") counts
    once. Other words count as nothing.
    """
    out: list[str] = []
    joined = False
    for word in re.findall(r"[A-Z]+|\d", text.upper().replace("-", "")):
        if word in _JOINERS:
            joined = bool(out) and out[-1].isalpha()
            continue
        letter = _NATO_LETTER.get(word) or (
            word if len(word) == 1 and word.isalpha() else None
        )
        if letter:
            if not (joined and word in _NATO_LETTER and out[-1] == letter):
                out.append(letter)
        elif digits := spoken_digits(word.lower()):
            out.append(digits)
        joined = False
    return "".join(out)
