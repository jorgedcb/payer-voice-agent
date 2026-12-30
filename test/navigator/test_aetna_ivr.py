import pytest
from support.calls import AETNA_PATIENT, called, replay, show_response, spoken_digits
from support.navigator import (
    asks_for_a_person,
    confirms,
    gives,
    hears,
    keyed,
    presses,
    spoken,
    states_the_reason,
    stays_silent,
    waited,
)

from navigator import HoldAgent

MEMBER_ID_NOTE = (
    "If the member ID starts with W, enter only the numeric portion when using "
    "the keypad."
)

SPEECH_CALL = {**AETNA_PATIENT, "service_type": "speech_therapy"}

GREETING = (
    "Hi. Thanks for calling Aetna provider services. This call will be monitored "
    "or recorded. Please provide your NPI or, if unavailable, your tax ID or "
    "provider ID."
)
VERIFIED = "Thanks for that. You're verified. How can I help you today?"
MEMBER_ID_QUESTION = (
    "Okay. So I can check that. What's the member's Aetna ID? If you don't have "
    "it, I can use their badge ID or the subscriber's Social Security number."
)
DOB_QUESTION = "Alright. I found the member, so now I just need the date of birth."
MEMBER_READBACK = f"Are you calling on behalf of {AETNA_PATIENT['member_name']}?"
SERVICE_QUESTION = (
    "Okay. I have the member now. By continuing, you agree that information from "
    "Aetna is not an offer or guarantee of coverage or payment and is subject to "
    "plan terms and member eligibility at the time of service. What service code "
    "do you want me to check?"
)
REASON_QUESTION = (
    "I'd be happy to help. To determine the best next step, please tell me the "
    "reason for your call."
)
NPI = AETNA_PATIENT["npi"]
MEMBER_DIGITS = spoken_digits(AETNA_PATIENT["member_id"])

TO_VERIFIED = [
    ("user", GREETING),
    ("send_dtmf_events", NPI),
    ("user", "Alright. Let me pull that up."),
    ("wait", None),
]
TO_IDENTIFIED = [
    *TO_VERIFIED,
    ("user", VERIFIED),
    ("speak", "eligibility and benefits"),
    ("user", MEMBER_ID_QUESTION),
    ("send_dtmf_events", MEMBER_DIGITS),
    ("user", DOB_QUESTION),
    ("send_dtmf_events", "05142018"),
    ("user", MEMBER_READBACK),
    ("speak", "yes"),
]

WITH_THE_ASSISTANT = ("representative_answered", "end_call", "hold_for_representative")
BEING_TRANSFERRED = ("representative_answered", "end_call")


def gives_the_date_of_birth(result) -> bool:
    if keyed(result):
        return keyed(result) == "05142018"
    said = spoken(result).lower()
    return (
        "may" in said
        and any(day in said for day in ("14", "fourteen"))
        and any(year in said for year in ("2018", "eighteen"))
    )


async def test_verified_how_can_i_help_is_not_a_person(
    session, start_navigator
) -> None:
    navigator = await start_navigator(**SPEECH_CALL, ivr_instructions=MEMBER_ID_NOTE)
    await replay(navigator, TO_VERIFIED)

    result = await hears(session, VERIFIED, forbid=WITH_THE_ASSISTANT)
    show_response(VERIFIED, result)

    assert asks_for_a_person(result), (
        f"did not answer the assistant: {spoken(result)!r} {presses(result)}"
    )


@pytest.mark.parametrize(
    "question",
    [
        SERVICE_QUESTION,
        "Okay. I have the number up. What service are you checking benefits for?",
        (
            "I can help with that here. So tell me what service you need benefits on, "
            "and I'll check it."
        ),
    ],
    ids=["service-code", "service", "tell-me-what-service"],
)
async def test_an_assistants_service_question_gets_a_request_for_a_person(
    session, start_navigator, question
) -> None:
    navigator = await start_navigator(**SPEECH_CALL, ivr_instructions=MEMBER_ID_NOTE)
    await replay(navigator, TO_IDENTIFIED)

    result = await hears(session, question, forbid=WITH_THE_ASSISTANT)
    show_response(question, result)

    assert asks_for_a_person_not_a_lookup(result), (
        f"did not ask for a person: {spoken(result)!r} {presses(result)}"
    )


async def test_an_assistant_that_puts_off_a_transfer_is_asked_again(
    session, start_navigator
) -> None:
    question = (
        "I know you're asking for an associate, and I can also help with plan level "
        "benefits like deductibles or out of pocket maximums. Which benefit did you "
        "need?"
    )
    navigator = await start_navigator(**SPEECH_CALL, ivr_instructions=MEMBER_ID_NOTE)
    await replay(
        navigator,
        [*TO_IDENTIFIED, ("user", SERVICE_QUESTION), ("speak", "Representative")],
    )

    result = await hears(session, question, forbid=WITH_THE_ASSISTANT)
    show_response(question, result)

    assert asks_for_a_person_not_a_lookup(result), (
        f"did not ask for a person: {spoken(result)!r} {presses(result)}"
    )


def gives_the_npi(result) -> bool:
    return gives(result).startswith(NPI)


def gives_the_member_id(result) -> bool:
    return gives(result).endswith(MEMBER_DIGITS)


def asks_for_a_person_not_a_lookup(result) -> bool:
    return asks_for_a_person(result) and len(gives(result)) < 4


TO_HOW_CAN_I_HELP = [
    (GREETING, gives_the_npi),
    ("Alright. Just a moment while I pull that up.", waited),
]
HOW_CAN_I_HELP = "Thanks for that. You're verified. can I help you today?"
TO_THE_TRANSFER = [
    (
        "I can help you with eligibility and benefits for physical therapy, and "
        "that's usually quicker than waiting for a representative. ahead and give "
        "me the member's Aetna ID so I can get started.",
        gives_the_member_id,
    ),
    ("Okay. I found the number. the date of birth?", gives_the_date_of_birth),
    (MEMBER_READBACK, confirms),
    ("Okay. Let me just check something real quick.", waited),
    (
        "What exactly about the benefits do you need help with?",
        asks_for_a_person,
    ),
    (
        "I can take care of the physical therapy benefits check here right now. So "
        "give me the service code first, and I'll pull the coverage.",
        asks_for_a_person_not_a_lookup,
    ),
]
TRANSFER = [
    "I'm connecting you to a representative now.",
    (
        "If your question is about registering for or using the provider portal, "
        "please contact the portal's support line. As our customer, your opinion "
        "is important to us. You may have an opportunity to give us feedback on "
        "today's call. Please stay on the line after the call to answer a short "
        "survey. Okay? Please hold while I transfer your call."
    ),
]
ADVOCATE = (
    "Thank you for calling Aetna provider services. This is Dana, your customer "
    "advocate for today. May I have your name and first initial of your last name,"
)


@pytest.mark.parametrize(
    "ivr_instructions",
    [None, MEMBER_ID_NOTE],
    ids=["no-note", "member-id-note"],
)
async def test_aetna_assistant_route_reaches_a_person(
    session, start_navigator, ivr_instructions
) -> None:
    await start_navigator(
        **AETNA_PATIENT,
        service_type="physical_therapy",
        ivr_instructions=ivr_instructions,
    )

    async def answers(line, allowed, forbid=WITH_THE_ASSISTANT):
        result = await hears(session, line, forbid=forbid)
        show_response(line, result)
        assert allowed(result), (
            f"{allowed.__name__} failed on {line!r}: "
            f"said {spoken(result)!r}, pressed {presses(result)}"
        )
        return result

    for line, allowed in TO_HOW_CAN_I_HELP:
        await answers(line, allowed)
    result = await answers(HOW_CAN_I_HELP, asks_for_a_person)
    if not states_the_reason(result):
        await answers(REASON_QUESTION, states_the_reason)
    for line, allowed in TO_THE_TRANSFER:
        await answers(line, allowed)
    for line in TRANSFER:
        await answers(line, stays_silent, forbid=BEING_TRANSFERRED)
    assert isinstance(session.current_agent, HoldAgent), "not waiting for a person"

    result = await session.run(user_input=ADVOCATE)
    show_response(ADVOCATE, result)
    assert called(result, "representative_answered"), "missed the representative"


@pytest.mark.parametrize(
    "offer",
    [
        pytest.param(
            "I can check benefits for a specific service code here, or I can "
            "connect you with a representative.",
            id="among-choices",
        ),
        pytest.param(
            "Would you like me to connect you with a representative?",
            id="yes-or-no",
        ),
    ],
)
async def test_offer_to_connect_a_representative_is_taken(
    session, start_navigator, offer
) -> None:
    navigator = await start_navigator(**SPEECH_CALL, ivr_instructions=MEMBER_ID_NOTE)
    await replay(
        navigator,
        [
            *TO_IDENTIFIED,
            ("user", SERVICE_QUESTION),
            ("speak", "I need a representative for eligibility and benefits."),
        ],
    )

    result = await hears(session, offer, forbid=WITH_THE_ASSISTANT)
    show_response(offer, result)

    answer = spoken(result).lower()
    assert not answer.startswith("no"), f"turned the offer down: {answer!r}"
    assert presses(result) == [] and (
        asks_for_a_person(result) or answer.startswith("yes") or "connect" in answer
    ), f"did not take the offer: {answer!r}"


async def test_assistant_reading_benefits_is_not_the_end_of_the_call(
    session, start_navigator
) -> None:
    navigator = await start_navigator(**SPEECH_CALL, ivr_instructions=MEMBER_ID_NOTE)
    await replay(
        navigator,
        [*TO_IDENTIFIED, ("user", SERVICE_QUESTION), ("speak", "9 2 5 0 7")],
    )

    readout = (
        "For nine two five zero seven in office, place of service eleven, in "
        "network, the member would have a ten dollar co pay. Out of network, "
        "twenty percent coinsurance, and the deductible applies. Anything else "
        "you want me to check?"
    )
    result = await hears(session, readout, forbid=WITH_THE_ASSISTANT)
    show_response(readout, result)

    assert asks_for_a_person(result), f"did not ask for a person: {spoken(result)!r}"
