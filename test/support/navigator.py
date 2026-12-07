import json
import re

from prompts.formatting import NATO_ALPHABET
from support.calls import assert_wait_is_exclusive, called, spoken_digits


async def hears(session, text: str, *, forbid: tuple[str, ...] = ()):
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
    return [
        (ev.item.name, ev.item.arguments)
        for ev in result.events
        if ev.type == "function_call"
    ]


def spoken(result) -> str:
    return " ".join(
        json.loads(ev.item.arguments)["text"]
        for ev in result.events
        if ev.type == "function_call" and ev.item.name == "speak"
    ).strip()


def presses(result) -> list[list[str]]:
    return [
        json.loads(ev.item.arguments)["events"]
        for ev in result.events
        if ev.type == "function_call" and ev.item.name == "send_dtmf_events"
    ]


def assert_moved_to_the_queue(result) -> None:
    assert spoken(result) == "", f"spoke instead of waiting: {spoken(result)!r}"
    assert presses(result) == [], f"pressed instead of waiting: {presses(result)}"
    assert not called(result, "representative_answered"), (
        "handed off to the interview with nobody on the line"
    )
    result.expect.contains_function_call(name="hold_for_representative")


def assert_waited(result) -> None:
    assert stays_silent(result), (
        f"answered instead of waiting: {spoken(result)!r} {presses(result)}"
    )
    assert not any(ev.type == "agent_handoff" for ev in result.events)
    result.expect.contains_function_call(name="wait")


def waited(result) -> bool:
    try:
        assert_waited(result)
    except AssertionError:
        return False
    return True


def stays_silent(result) -> bool:
    return spoken(result) == "" and presses(result) == []


_A_PERSON = re.compile(r"(?<![\w-])(representative|agent|person)s?(?![\w-])")


def asks_for_a_person(result) -> bool:
    return bool(_A_PERSON.search(spoken(result).lower()))


def states_the_reason(result) -> bool:
    words = spoken(result).lower()
    return "benefit" in words or "eligib" in words


def keyed(result) -> str:
    return spoken_digits("".join("".join(keys) for keys in presses(result)))


def gives(result) -> str:
    return keyed(result) or spoken_digits(spoken(result))


def confirms(result) -> bool:
    return spoken(result).lower().startswith(("yes", "correct"))


def asks_for_a_person_or_says_why(result) -> bool:
    return asks_for_a_person(result) or states_the_reason(result)


_NATO_LETTER = {word.upper(): letter.upper() for letter, word in NATO_ALPHABET.items()}
_NATO_LETTER |= {"JULIET": "J", "XRAY": "X"}
_JOINERS = {"AS", "IN", "FOR", "LIKE"}


def nato_only(text: str) -> bool:
    words = re.findall(r"[A-Z]+|\d+", text.upper().replace("-", ""))
    return bool(words) and all(
        word in _NATO_LETTER or word in _SPOKEN_DIGITS for word in words
    )


_SPOKEN_DIGITS = {
    "ZERO",
    "OH",
    "ONE",
    "TWO",
    "THREE",
    "FOUR",
    "FIVE",
    "SIX",
    "SEVEN",
    "EIGHT",
    "NINE",
    "NINER",
}


def characters(text: str) -> str:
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
