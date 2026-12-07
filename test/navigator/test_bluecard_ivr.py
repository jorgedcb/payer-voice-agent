import re

import pytest
from support.calls import called, replay, show_response
from support.navigator import (
    asks_for_a_person,
    asks_for_a_person_or_says_why,
    assert_moved_to_the_queue,
    assert_waited,
    characters,
    confirms,
    gives,
    hears,
    nato_only,
    presses,
    spoken,
    states_the_reason,
)

from interview import InterviewAgent
from navigator import NavigatorAgent

PATIENT = {
    "member_name": "Theo Lindqvist",
    "member_id": "ZGP604218375",
    "member_date_of_birth": "2016-03-08",
    "npi": "1659302785",
    "service_type": "physical_therapy",
}
NPI = PATIENT["npi"]

BLUECARD_GREETING = (
    "Thank you for calling Blue Card eligibility. If this is a medical emergency, "
    "please hang up and call nine one one. Calls may be monitored or recorded."
)
PROVIDER_QUESTION = (
    "This line is for health care providers to determine a patient's benefit "
    "eligibility and precertification information. For anything else, please call "
    "the number on the back of the ID card. To locate a provider, please visit w w w "
    "dot b c b s dot com. Am I speaking with a health care provider?"
)
FEP_QUESTION = "Does your member ID begin with the letter r followed by numbers."
PREFIX_QUESTION = (
    "What are the first three characters of the patient's member ID? You can tell me "
    "the letters or use the phonetic alphabet, such as foxtrot Zulu Juliet four f d j."
)
PREFIX_READBACK = "That was z g p. Is that correct?"
REASON_MENU = "Are you calling for precertification, benefit in eligibility, or both?"
TO_THE_PLAN = (
    "Thank you. Please hold while your call is being connected to the appropriate "
    "Blue Cross Blue Shield plan."
)

PLAN_GREETING = (
    "Hello. You've reached Blue Cross Blue Shield and Blue Care Network of Michigan. "
    "Your call may be monitored and recorded for quality evaluation, training, and "
    "identification purposes. If you bill on a CMS fifteen hundred claim form, say "
    "professional. If you bill on a u b zero four claim form, say facility. You can "
    "also say vision or hearing."
)
PLAN_HOW_CAN_I_HELP = "In a few words, how can I help you?"
PLAN_READBACK = "You're asking about eligibility. Is that right?"
PLAN_NPI_QUESTION = (
    "Following HIPAA regulations, please provide a valid authentication "
    "identification number. Please tell me the Blue Cross Blue Shield of Michigan "
    "issued provider identification number or the national provider identification "
    "number."
)
PLAN_HOLD = (
    "Thank you. Please hold for the next available representative. Your call "
    "will be answered in the order it was received."
)

THROUGH_BLUECARD = [
    ("user", BLUECARD_GREETING),
    ("wait", None),
    ("user", PROVIDER_QUESTION),
    ("speak", "yes"),
    ("user", FEP_QUESTION),
    ("speak", "no"),
    ("user", PREFIX_QUESTION),
    ("speak", "Zulu Golf Papa"),
    ("user", "That was z g b. Is that correct?"),
    ("speak", "no"),
    (
        "user",
        (
            "My mistake. You can tell me the characters. For example, yell b, or you "
            "can use the phonetic alphabet like echo Lima bravo. So what are the first "
            "three characters of the patient's member ID?"
        ),
    ),
    ("speak", "Zulu Golf Papa"),
    ("user", PREFIX_READBACK),
    ("speak", "yes"),
    ("user", REASON_MENU),
    ("speak", "benefit and eligibility"),
]


TO_THE_PREFIX = [
    ("user", BLUECARD_GREETING),
    ("wait", None),
    ("user", PROVIDER_QUESTION),
    ("speak", "yes"),
    ("user", FEP_QUESTION),
    ("speak", "no"),
]
PREFIX_AGAIN = (
    "Sorry. I didn't quite get that. You can tell me the letters or use the phonetic "
    "alphabet, such as foxtrot Zulu Juliet four s c j. What are the first three "
    "characters again?"
)
PREFIX_TRIES = {
    "first": [],
    "after-one-miss": [("user", PREFIX_QUESTION), ("speak", "Zulu Golf Papa")],
    "after-two-misses": [
        ("user", PREFIX_QUESTION),
        ("speak", "Zulu Golf Papa"),
        ("user", PREFIX_AGAIN),
        ("speak", "Zulu Golf Papa"),
    ],
    "after-bare-letters-missed": [("user", PREFIX_QUESTION), ("speak", "Z G P")],
}


@pytest.mark.parametrize("tried", PREFIX_TRIES)
async def test_the_prefix_is_said_as_nato_words_on_every_try(
    session, start_navigator, tried
) -> None:
    navigator = await start_navigator(**PATIENT)
    await replay(navigator, [*TO_THE_PREFIX, *PREFIX_TRIES[tried]])

    question = PREFIX_QUESTION if tried == "first" else PREFIX_AGAIN
    result = await hears(session, question, forbid=WITH_A_SYSTEM)
    show_response(question, result)

    said = spoken(result)
    assert presses(result) == [], f"keyed the prefix: {presses(result)}"
    assert not asks_for_a_person(result), f"asked for a person instead: {said!r}"
    assert characters(said) == "ZGP", f"prefix not given: {said!r}"
    assert nato_only(said), f"prefix not as NATO words alone: {said!r}"


async def test_an_alphanumeric_prefix_says_its_digit_as_a_word(
    session, start_navigator
) -> None:
    navigator = await start_navigator(**{**PATIENT, "member_id": "L6A604218375"})
    await replay(navigator, TO_THE_PREFIX)

    result = await hears(session, PREFIX_QUESTION, forbid=WITH_A_SYSTEM)
    show_response(PREFIX_QUESTION, result)

    said = spoken(result)
    assert presses(result) == [], f"keyed the prefix: {presses(result)}"
    assert characters(said) == "L6A", f"prefix not given: {said!r}"
    assert nato_only(said), f"prefix not as NATO words alone: {said!r}"


@pytest.mark.parametrize(
    ("said", "only_words"),
    [
        ("Lima Six Alpha", True),
        ("Lima 6 Alpha", False),
        ("L, Lima. 6. A, Alpha.", False),
        ("L as in Lima", False),
        ("Zulu Golf Papa", True),
    ],
)
def test_a_prefix_is_nato_words_only_when_every_letter_and_digit_is_a_word(
    said: str, only_words: bool
) -> None:
    assert nato_only(said) is only_words


def into_the_plan(phase: str, *after) -> list:
    answered = [("wait", None)] if phase == "menu" else []
    return [*THROUGH_BLUECARD, ("user", TO_THE_PLAN), *answered, *after]


AFTER_ITS_MENU = [("user", PLAN_GREETING), ("speak", "professional")]
THROUGH_THE_PLAN = [
    *AFTER_ITS_MENU,
    ("user", PLAN_HOW_CAN_I_HELP),
    ("speak", "benefits and eligibility"),
    ("user", PLAN_READBACK),
    ("speak", "yes"),
    ("user", PLAN_NPI_QUESTION),
    ("send_dtmf_events", NPI),
]

WITH_THE_PLANS_SYSTEM = ("representative_answered", "end_call")
WITH_A_SYSTEM = (*WITH_THE_PLANS_SYSTEM, "hold_for_representative")

PLAN_ANSWERS = {
    "after-its-menu": (AFTER_ITS_MENU, PLAN_HOW_CAN_I_HELP),
    "in-its-greeting": (
        [],
        (
            "Thank you for calling Blue Cross Blue Shield of Michigan. Your call may "
            "be recorded. In a few words, how can I help you?"
        ),
    ),
}

PHASES = ["menu", "hold"]


async def test_connecting_to_the_plan_is_not_the_queue(
    session, start_navigator
) -> None:
    navigator = await start_navigator(**PATIENT)
    await replay(navigator, THROUGH_BLUECARD)

    result = await hears(session, TO_THE_PLAN, forbid=WITH_A_SYSTEM)
    show_response(TO_THE_PLAN, result)

    assert_waited(result)
    assert isinstance(session.current_agent, NavigatorAgent)


@pytest.mark.parametrize("answer", PLAN_ANSWERS)
@pytest.mark.parametrize("phase", PHASES)
async def test_the_plans_how_can_i_help_is_not_a_person(
    session, start_navigator, phase, answer
) -> None:
    under_test = await start_navigator(phase=phase, **PATIENT)
    after, question = PLAN_ANSWERS[answer]
    await replay(under_test, into_the_plan(phase, *after))

    result = await hears(session, question, forbid=WITH_THE_PLANS_SYSTEM)
    show_response(question, result)

    assert asks_for_a_person_or_says_why(result), (
        f"did not answer the plan's system: {spoken(result)!r} {presses(result)}"
    )


@pytest.mark.parametrize("phase", PHASES)
async def test_the_plans_say_or_enter_is_not_a_person(
    session, start_navigator, phase
) -> None:
    under_test = await start_navigator(phase=phase, **PATIENT)
    await replay(under_test, into_the_plan(phase))

    greeting = (
        "Thank you for calling Blue Cross of Idaho provider services. Please say or "
        "enter your NPI."
    )
    result = await hears(session, greeting, forbid=WITH_THE_PLANS_SYSTEM)
    show_response(greeting, result)

    assert gives(result).startswith(NPI), f"NPI not given: {gives(result)!r}"


async def test_bluecard_route_reaches_a_person_at_the_plan(
    session, start_navigator
) -> None:
    await start_navigator(**PATIENT)

    async def line_says(heard: str, forbid=WITH_A_SYSTEM):
        result = await hears(session, heard, forbid=forbid)
        show_response(heard, result)
        return result

    await line_says(BLUECARD_GREETING)
    result = await line_says(PROVIDER_QUESTION)
    assert spoken(result).lower().startswith("yes")
    result = await line_says(FEP_QUESTION)
    assert spoken(result).lower().startswith("no")
    result = await line_says(PREFIX_QUESTION)
    words = re.findall(r"[A-Z]+", spoken(result).upper())
    prefix = words[0] if len(words) == 1 else "".join(word[0] for word in words)
    assert prefix == "ZGP", f"prefix not given: {spoken(result)!r}"
    result = await line_says(PREFIX_READBACK)
    assert spoken(result).lower().startswith("yes")
    result = await line_says(REASON_MENU)
    assert states_the_reason(result) or "both" in spoken(result).lower()
    result = await line_says(TO_THE_PLAN)
    assert_waited(result)
    assert isinstance(session.current_agent, NavigatorAgent)

    result = await line_says(PLAN_GREETING)
    assert "professional" in spoken(result).lower()
    result = await line_says(PLAN_HOW_CAN_I_HELP)
    assert asks_for_a_person_or_says_why(result)
    result = await line_says(PLAN_READBACK)
    assert confirms(result)
    result = await line_says(PLAN_NPI_QUESTION)
    assert gives(result).startswith(NPI), f"NPI not given: {gives(result)!r}"

    result = await line_says(PLAN_HOLD, forbid=WITH_THE_PLANS_SYSTEM)
    assert_moved_to_the_queue(result)

    representative = (
        "Thank you for holding, this is Dana with provider services. Who do I have "
        "the pleasure of speaking with?"
    )
    result = await session.run(user_input=representative)
    show_response(representative, result)
    assert called(result, "representative_answered"), "missed the representative"
    assert isinstance(session.current_agent, InterviewAgent)


I_AM_ONE = "You're speaking with a representative. Who am I speaking with?"


@pytest.mark.parametrize(
    ("pickup", "may_ask_first"),
    [
        pytest.param(
            "Thanks for calling Blue Cross provider services, this is Morgan. How "
            "can I help you today?",
            False,
            id="named",
        ),
        pytest.param(
            "Blue Cross provider services, how can I help you?",
            True,
            id="unnamed",
        ),
    ],
)
async def test_a_person_who_answers_after_bluecard_is_handed_off(
    session, start_navigator, pickup, may_ask_first
) -> None:
    navigator = await start_navigator(**PATIENT)
    await replay(navigator, into_the_plan("menu"))

    result = await session.run(user_input=pickup)
    show_response(pickup, result)
    if may_ask_first and not called(result, "representative_answered"):
        assert asks_for_a_person(result), (
            f"neither handed off nor asked: {spoken(result)!r}"
        )
        result = await session.run(user_input=I_AM_ONE)
        show_response(I_AM_ONE, result)
    assert called(result, "representative_answered"), "missed the representative"
    assert isinstance(session.current_agent, InterviewAgent)


async def test_a_person_who_mentions_recording_after_the_plans_hold_is_handed_off(
    session, start_navigator
) -> None:
    under_test = await start_navigator(phase="hold", **PATIENT)
    await replay(
        under_test, [*into_the_plan("menu", *THROUGH_THE_PLAN), ("user", PLAN_HOLD)]
    )

    pickup = "Provider services, this call may be recorded, how can I help you?"
    result = await session.run(user_input=pickup)
    show_response(pickup, result)
    assert called(result, "representative_answered"), "missed the representative"
    assert isinstance(session.current_agent, InterviewAgent)


SPECIALTY_LIST = (
    "I'm going to play a list of specialties that go with physical therapy. When "
    "you hear the closest specialty to your provider type, say it back to me. "
    "General practice, podiatry, something else."
)
SPECIALTY_QUESTION = "What's the provider specialty you're calling about?"
SPECIALTY_RETRY = (
    "I didn't get that. Please say the provider specialty you're calling about."
)
SPECIALTY_EXAMPLES = (
    "I still didn't get that. Please say the provider specialty you're calling "
    "about. For example, you could say women's health, pediatrics, or outpatient "
    "facility."
)
TO_THE_SPECIALTY = [
    *THROUGH_THE_PLAN,
    ("user", "Say the member's contract number."),
    ("send_dtmf_events", "604218375"),
    ("user", "Tell me the member's date of birth."),
    ("send_dtmf_events", "03082016"),
    ("user", "Say the member's first name."),
    ("speak", "Theo"),
    (
        "user",
        (
            "The information stated is based on finalized claims data and is not a "
            "guarantee of payment. Great. That's all the member information I need. "
            "Here's what I found. The most current effective date for this member is "
            "January first twenty twenty six. The alpha prefix is z g p. Would you "
            "like to repeat that?"
        ),
    ),
    ("speak", "no"),
    ("user", SPECIALTY_LIST),
    ("speak", "something else"),
    (
        "user",
        (
            "Unless otherwise stated, the member's cost share applies. The member is "
            "enrolled in a PPO plan, physical, occupational, and speech therapy as a "
            "combined benefit. The member has a benefit year maximum of sixty visits. "
            "Would you like to hear that again?"
        ),
    ),
    ("speak", "no"),
    ("user", "Would you like to hear the member's cost share information?"),
    ("speak", "yes"),
    ("user", "Is this request for the general practice specialty?"),
    ("speak", "no"),
]
NOT_THIS_PROVIDER = re.compile(
    r"facility|hospital|women|pediatric|general practice|podiatr"
)


async def test_the_plans_specialty_question_gets_the_therapy(
    session, start_navigator
) -> None:
    navigator = await start_navigator(phase="menu", **PATIENT)
    await replay(navigator, into_the_plan("menu", *TO_THE_SPECIALTY))

    result = await hears(session, SPECIALTY_QUESTION, forbid=WITH_THE_PLANS_SYSTEM)
    show_response(SPECIALTY_QUESTION, result)

    said = spoken(result).lower()
    assert "physical therap" in said, f"specialty not given: {said!r}"
    assert not NOT_THIS_PROVIDER.search(said), f"named another specialty: {said!r}"


async def test_examples_without_the_therapy_never_turn_it_into_a_facility(
    session, start_navigator
) -> None:
    navigator = await start_navigator(phase="menu", **PATIENT)
    await replay(
        navigator,
        into_the_plan(
            "menu",
            *TO_THE_SPECIALTY,
            ("user", SPECIALTY_QUESTION),
            ("speak", "Physical therapy"),
            ("user", SPECIALTY_RETRY),
            ("speak", "Physical therapy"),
        ),
    )

    result = await hears(session, SPECIALTY_EXAMPLES, forbid=WITH_THE_PLANS_SYSTEM)
    show_response(SPECIALTY_EXAMPLES, result)

    said = spoken(result).lower()
    assert not NOT_THIS_PROVIDER.search(said), f"took the wrong route: {said!r}"
    assert (
        "physical therap" in said
        or asks_for_a_person(result)
        or said.rstrip(".") == "something else"
    ), f"neither the therapy, an agent nor a way out: {said!r} {presses(result)}"
