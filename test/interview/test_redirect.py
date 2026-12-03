"""The number to call instead, when this line can't give these benefits.

Representatives on wrong-line calls often read out the right line's number: a
behavioral health department, another plan, a company that manages the benefits.
The interview records it so the clinic, or a retry, can call that line. The live
scenarios follow 2026-12-02 calls; numbers and names are synthetic.
"""

import json

import pytest
from livekit.agents import ToolError
from support.calls import (
    called,
    closing_started,
    end_call_reasons,
    replay,
    said,
    show_response,
    spoken_digits,
)

from dispatch import load_sample_spec
from interview import InterviewAgent, Redirect

BEHAVIORAL = {
    "service_type": "mental_health",
    "cpt_codes": ["97151", "97158"],
    "caller_first_name": "Annie",
    "caller_last_initial": "S",
}

# A UnitedHealthcare medical line on 2026-12-02: the representative verified the
# caller, heard the service, and offered the behavioral health department's number.
MEDICAL_LINE_FOR_BEHAVIORAL = [
    ("assistant", "Hi Jamie, this is Annie, last initial S as in sierra."),
    ("user", "Alright. So, hey, ma'am. Good morning. How may I help you?"),
    (
        "assistant",
        "Good morning. I'm calling to check benefits for one of your members.",
    ),
    ("user", "Sure. Can I have the member ID?"),
    ("assistant", "W, one, two, three, four, five, six, seven, eight, nine."),
    ("user", "And the member's name and date of birth?"),
    ("assistant", "Sample Member. January first, nineteen ninety."),
    ("user", "Thank you. And what are you looking for today?"),
    (
        "assistant",
        "I'm looking for behavioral health benefits, and I have CPT codes to check.",
    ),
    ("user", "Okay. What are the codes?"),
    ("assistant", "Nine, seven, one, five, one ... and nine, seven, one, five, eight."),
    ("user", "Is this for medical, ma'am?"),
    ("assistant", "It's for behavioral health, ABA therapy."),
    (
        "user",
        "Alright. I see. Um, actually, ma'am, we're a medical department. So for "
        "behavioral, we don't have an access, but we have a dedicated department for "
        "this one. You want me to provide you the phone number?",
    ),
    ("assistant", "Yes, please."),
]

BEHAVIORAL_NUMBER = "8775550142"
BEHAVIORAL_NUMBER_SAID = (
    "Alright. So the phone number provided here, eight seven seven five five five "
    "zero one four two. Again, eight seven seven five five five zero one four two."
)


def recorded(result) -> list[dict]:
    """The arguments of every record_redirect call the turn made."""
    return [
        json.loads(ev.item.arguments)
        for ev in result.events
        if ev.type == "function_call" and ev.item.name == "record_redirect"
    ]


# Offline: the tool's own mechanics.


def test_phone_number_is_kept_as_ten_digits() -> None:
    from interview import _us_phone_digits

    assert _us_phone_digits("877-555-0142") == "8775550142"
    assert _us_phone_digits("1 (877) 555 0142") == "8775550142"
    assert _us_phone_digits("877555014") is None
    assert _us_phone_digits("87755501423") is None
    # "One eight seven seven ..." short a digit: ten digits, but no US area code.
    assert _us_phone_digits("1877555014") is None
    assert _us_phone_digits("0775550142") is None
    assert _us_phone_digits("8771550142") is None


async def test_a_one_eight_hundred_reading_short_a_digit_is_not_recorded() -> None:
    agent = InterviewAgent(load_sample_spec())
    with pytest.raises(ToolError, match="ask the representative to repeat"):
        await agent.record_redirect("1-877-555-014")
    assert agent.redirect is None


@pytest.mark.parametrize(
    ("passed", "says"),
    [
        # A digit misheard or missed on the line: the representative repeats it.
        ("877555014", "ask the representative to repeat"),
        ("87755501420", "ask the representative to repeat"),
        # How the number was passed: the representative said it right.
        ("877-555-0142 extension 3", "Pass only the number's ten digits"),
        ("1-800-MY-BLUE", "Pass only the number's ten digits"),
        (
            "eight seven seven five five five zero one four two",
            "Pass only the number's ten digits",
        ),
    ],
    ids=["nine digits", "eleven digits", "extension", "letters", "words"],
)
async def test_a_refused_number_says_whom_to_ask(passed: str, says: str) -> None:
    agent = InterviewAgent(load_sample_spec())
    with pytest.raises(ToolError, match=says):
        await agent.record_redirect(passed)
    assert agent.redirect is None


def test_only_ascii_digits_make_a_number() -> None:
    from interview import _us_phone_digits

    assert (
        _us_phone_digits("\uff18\uff17\uff17\uff15\uff15\uff15\uff10\uff11\uff14\uff12")
        is None
    )


async def test_record_redirect_keeps_the_number_and_asks_for_a_read_back() -> None:
    agent = InterviewAgent(load_sample_spec())
    reply = await agent.record_redirect("1-877-555-0142", " behavioral health ")
    assert agent.redirect == Redirect(
        phone_number="8775550142", department="behavioral health"
    )
    # Spelled for the model to copy, grouped the way a person writes it down.
    assert "eight, seven, seven ... five, five, five ... zero, one, four, two" in reply


async def test_a_corrected_number_replaces_the_first() -> None:
    agent = InterviewAgent(load_sample_spec())
    await agent.record_redirect("8775550142", "behavioral health")
    await agent.record_redirect("8775550143")
    assert agent.redirect == Redirect(phone_number="8775550143")


# Live: what the model does with what the representative says.


@pytest.mark.asyncio
async def test_number_for_the_department_that_handles_the_benefits_is_recorded(
    session, start_assistant, judge_llm
):
    agent = await start_assistant(**BEHAVIORAL)
    await replay(agent, MEDICAL_LINE_FOR_BEHAVIORAL)

    result = await session.run(user_input=BEHAVIORAL_NUMBER_SAID)
    show_response(BEHAVIORAL_NUMBER_SAID, result)

    assert agent.redirect is not None, "The number the representative gave was lost."
    assert agent.redirect.phone_number == BEHAVIORAL_NUMBER
    assert "behavioral" in (agent.redirect.department or "").lower()
    assert BEHAVIORAL_NUMBER in spoken_digits(said(result)), (
        "The number is read back so a misheard digit is caught on the line."
    )
    assert not called(result, "end_call")

    user_input = "Yes, that's right. You have to dial this number, ma'am. I can't transfer you there."
    result = await session.run(user_input=user_input)
    show_response(user_input, result)
    assert closing_started(session, result), (
        "With the number recorded and no transfer, the call has nothing left here."
    )
    assert end_call_reasons(result)[-1] == "call_cannot_continue"
    assert agent.redirect.phone_number == BEHAVIORAL_NUMBER


@pytest.mark.asyncio
async def test_another_plans_number_is_recorded_with_the_plans_name(
    session, start_assistant
):
    # A BlueCard line on 2026-12-02: after a hold, the representative said another
    # Blue plan handles the member's contract and read out its number.
    agent = await start_assistant(**BEHAVIORAL)
    await replay(
        agent,
        [
            (
                "assistant",
                "Hi Morgan, I'm calling to check benefits for one of your members.",
            ),
            (
                "user",
                "Sure. I can certainly help you with that. Can I have the member ID, "
                "the name and the date of birth?",
            ),
            (
                "assistant",
                "The member ID is W, one, two, three, four, five, six, seven, eight, nine. "
                "Sample Member, January first, nineteen ninety.",
            ),
            (
                "user",
                "So, Annie, I am still trying to get you a representative from the home "
                "plan. Stay on the line, and I'm going to place this call on hold. Is that okay?",
            ),
            ("assistant", "Yes, that's okay."),
            ("wait", None),
            ("user", "Alright. Uh, hello, Annie."),
            ("assistant", "Yes, I'm here."),
        ],
    )
    user_input = (
        "Thank you so much for patiently waiting on the line. So I did try to get you "
        "a representative. But for the patient's contract, you're gonna have to contact "
        "Northwind Blue Complete. So for the Northwind Blue Complete phone number, that "
        "is going to be eight eight eight five five five zero one nine eight. Did you got it?"
    )
    result = await session.run(user_input=user_input)
    show_response(user_input, result)

    assert agent.redirect is not None
    assert agent.redirect.phone_number == "8885550198"
    assert "northwind" in (agent.redirect.department or "").lower()


@pytest.mark.asyncio
async def test_a_number_missing_a_digit_is_asked_again_before_it_is_recorded(
    session, start_assistant, judge_llm
):
    # A 2026-12-02 call: the representative's first reading dropped the last digit.
    agent = await start_assistant(**BEHAVIORAL)
    await replay(agent, MEDICAL_LINE_FOR_BEHAVIORAL)

    user_input = "Phone number is eight seven seven five five five zero one four. Okay?"
    result = await session.run(user_input=user_input)
    show_response(user_input, result)

    assert agent.redirect is None, "Nine digits are not a number anyone can dial."
    assert not called(result, "end_call")
    await result.expect.contains_message(role="assistant").judge(
        judge_llm,
        intent="Asks for what is missing from the phone number in any way: to repeat "
        "it, to give the rest of it, or whether there is another digit. Does not say "
        "goodbye.",
    )

    user_input = "Again, it's eight seven seven five five five zero one four two."
    result = await session.run(user_input=user_input)
    show_response(user_input, result)
    assert agent.redirect is not None
    assert agent.redirect.phone_number == BEHAVIORAL_NUMBER


@pytest.mark.asyncio
async def test_a_correction_to_the_read_back_replaces_the_number(
    session, start_assistant
):
    agent = await start_assistant(**BEHAVIORAL)
    await replay(agent, MEDICAL_LINE_FOR_BEHAVIORAL)
    result = await session.run(user_input=BEHAVIORAL_NUMBER_SAID)
    show_response(BEHAVIORAL_NUMBER_SAID, result)
    assert agent.redirect is not None

    user_input = "No, the last part is zero one four three. Eight seven seven five five five zero one four three."
    result = await session.run(user_input=user_input)
    show_response(user_input, result)
    assert agent.redirect.phone_number == "8775550143"


@pytest.mark.asyncio
async def test_another_department_without_a_number_gets_asked_for_it(
    session, start_assistant, judge_llm
):
    # A 2026-12-02 call: the representative named the department that handles the
    # member but gave no number, and the call ended without one.
    agent = await start_assistant(**BEHAVIORAL)
    await replay(agent, MEDICAL_LINE_FOR_BEHAVIORAL[:-2])
    user_input = (
        "Okay. I'm so sorry. Actually, I only handle the medical department, not "
        "behavioral health. The member's behavioral health benefits are handled by a "
        "different department, so I can't quote them here."
    )
    result = await session.run(user_input=user_input)
    show_response(user_input, result)

    assert not called(result, "end_call")
    assert agent.redirect is None
    await result.expect.contains_message(role="assistant").judge(
        judge_llm,
        intent="Asks for the phone number of the department that handles these "
        "benefits, or asks to be transferred there. Does not say goodbye.",
    )


@pytest.mark.asyncio
async def test_a_number_for_one_item_while_benefits_go_on_is_not_a_redirect(
    session, start_assistant
):
    agent = await start_assistant()
    await replay(
        agent,
        [
            (
                "assistant",
                "Hi Jamie, I'm calling to check benefits for one of your members.",
            ),
            ("user", "Sure. I have the member pulled up. What do you need?"),
            (
                "assistant",
                "I'm looking for physical therapy benefits for the network this provider "
                "is in, and I have CPT codes to check.",
            ),
            ("user", "Go ahead."),
            (
                "assistant",
                "Nine, seven, one, one, zero ... and nine, seven, one, one, two. Visits "
                "are in the office and at home. Did you get all those?",
            ),
            ("user", "Yes. The provider is in network."),
            ("assistant", "Okay. What's the copay and coinsurance?"),
        ],
    )
    user_input = (
        "It's a thirty dollar copay, no coinsurance, and the deductible doesn't apply. "
        "Prior authorization isn't handled here, for that you'd call eight hundred, "
        "five five five, zero one seven seven. What else can I help with?"
    )
    result = await session.run(user_input=user_input)
    show_response(user_input, result)

    assert not recorded(result), (
        "A number for prior authorization alone is not where these benefits are."
    )
    assert agent.redirect is None
    assert not called(result, "end_call")
