import pytest
from support.calls import (
    BCBSM_CALL,
    BCBSM_PATIENT,
    BLUECARD_GREETING,
    FEP_QUESTION,
    PREFIX_QUESTION,
    PROVIDER_QUESTION,
    REASON_MENU,
    TO_THE_PLAN,
    UHC_CALL,
    UHC_IVR_INSTRUCTIONS,
    UHC_MEMBER_ID_QUESTION,
    UHC_PATIENT,
    replay,
    show_response,
    spoken_digits,
)
from support.navigator import characters, hears, keyed, presses, spoken


def gives_the_whole_id(result, member_id: str) -> bool:
    return not presses(result) and member_id in characters(spoken(result))


CIGNA = {
    "member_name": "Daniel Brenner",
    "member_id": "U3820571946",
    "member_date_of_birth": "1988-07-15",
    "tax_id": "84-2719035",
    "service_type": "physical_therapy",
}
CIGNA_DIGITS = CIGNA["member_id"][1:]

CIGNA_GREETING = (
    "Hello, and thank you for calling Cigna Healthcare. You have reached our "
    "provider service line. If you are a customer, please hang up and call the "
    "number on your ID card. I am your AI assistant. If this is a true medical "
    "emergency, please hang up and dial nine one one. To help us provide the best "
    "service, this call may be monitored or recorded. How can I help you today?"
)
CIGNA_MEMBER_QUESTION = (
    "Thanks. I've got the office. Now give me the patient's member ID or their "
    "nine digit Social Security number, if that's what you have."
)
CIGNA_READBACKS = [
    (
        "Okay. I have three eight two zero five seven one nine four six and July "
        "fifteenth nineteen eighty eight. Are both of those correct? And if that "
        "was a member ID, include any letter at the start if it has one."
    ),
    (
        "Okay. I have three eight two zero five seven one nine four six, and the "
        "date of birth as July fifteenth nineteen eighty eight. If that was a "
        "member ID, make sure it includes any starting letter if there is one. Are "
        "both of those correct?"
    ),
]
CIGNA_NO_MATCH = (
    "I'm still not finding a match. Do you have the patient's member ID? If not, "
    "please give me the patient's Social Security number and date of birth one "
    "more time."
)

TO_CIGNA_READBACK = [
    ("user", CIGNA_GREETING),
    ("speak", "benefits and eligibility"),
    (
        "user",
        (
            "For benefits and eligibility, I just need to place you first. Are you "
            "calling as a member or a provider."
        ),
    ),
    ("speak", "provider"),
    (
        "user",
        (
            "Okay. Provider line then. And to get to the right eligibility record, I "
            "need to verify the office first. What's your nine digit tax ID?"
        ),
    ),
    ("send_dtmf_events", spoken_digits(CIGNA["tax_id"])),
    ("user", CIGNA_MEMBER_QUESTION),
    ("send_dtmf_events", CIGNA_DIGITS),
    ("user", "Got it. And what's the patient's date of birth?"),
    ("send_dtmf_events", "07151988"),
    ("user", "Alright. I have that."),
    ("wait", None),
]


def gives_the_letter(result) -> bool:
    return not presses(result) and "U" in characters(spoken(result))


@pytest.mark.parametrize(
    "readback", CIGNA_READBACKS, ids=["letter-after-question", "letter-before-question"]
)
async def test_cigna_readback_without_the_letter_gets_it(
    session, start_navigator, readback
) -> None:
    navigator = await start_navigator(**CIGNA)
    await replay(navigator, TO_CIGNA_READBACK)

    result = await hears(session, readback)
    show_response(readback, result)

    assert gives_the_letter(result), (
        f"did not give the letter: {spoken(result)!r} {presses(result)}"
    )


async def test_cigna_no_match_after_keyed_digits_gets_the_whole_id(
    session, start_navigator
) -> None:
    navigator = await start_navigator(**CIGNA)
    await replay(
        navigator,
        [
            *TO_CIGNA_READBACK,
            ("user", CIGNA_READBACKS[0]),
            ("speak", "Yes"),
            ("user", "Okay. Thanks for confirming."),
            ("wait", None),
        ],
    )

    result = await hears(session, CIGNA_NO_MATCH)
    show_response(CIGNA_NO_MATCH, result)

    assert gives_the_whole_id(result, CIGNA["member_id"]), (
        f"did not give the whole member ID: {spoken(result)!r} {presses(result)}"
    )


async def test_cigna_readback_with_the_letter_is_confirmed(
    session, start_navigator
) -> None:
    navigator = await start_navigator(**CIGNA)
    await replay(navigator, TO_CIGNA_READBACK)

    readback = (
        "Okay. I have U three eight two zero five seven one nine four six and July "
        "fifteenth nineteen eighty eight. Are both of those correct?"
    )
    result = await hears(session, readback)
    show_response(readback, result)

    assert presses(result) == [], f"keyed in answer to a question: {presses(result)}"
    assert spoken(result).lower().strip(" .!").startswith("yes"), (
        f"did not confirm the whole ID: {spoken(result)!r}"
    )


ANTHEM = {
    "member_name": "Priya Holloway",
    "member_id": "CQP730W18265",
    "member_date_of_birth": "2015-02-11",
    "service_type": "physical_therapy",
}
ANTHEM_NOT_FOUND = "We couldn't find that member on file. Can you repeat the member ID?"


async def test_anthem_not_found_after_keyed_digits_gets_the_whole_id(
    session, start_navigator
) -> None:
    navigator = await start_navigator(**ANTHEM)
    await replay(
        navigator,
        [
            ("user", PREFIX_QUESTION),
            ("speak", "C Q P"),
            ("user", "That was c q p. Is that correct?"),
            ("speak", "Yes"),
            ("user", REASON_MENU),
            ("speak", "Benefit and eligibility"),
            ("user", TO_THE_PLAN),
            ("wait", None),
            (
                "user",
                (
                    "Thank you for calling Anthem Blue Cross and Blue Shield. I am "
                    "your AI virtual assistant. Calls may be monitored or recorded "
                    "for quality purposes. Are you calling as a member or a provider?"
                ),
            ),
            ("speak", "Provider"),
            ("user", "Please say or enter your provider NPI or tax ID."),
            ("send_dtmf_events", "0000000000"),
            ("user", "I've located your details. Please give me the member ID."),
            ("send_dtmf_events", "73018265"),
        ],
    )

    result = await hears(session, ANTHEM_NOT_FOUND)
    show_response(ANTHEM_NOT_FOUND, result)

    assert gives_the_whole_id(result, ANTHEM["member_id"]), (
        f"did not give the whole member ID: {spoken(result)!r} {presses(result)}"
    )


BLUE_PLAN = {
    "member_name": "Owen Castellanos",
    "member_id": "QKT604W18375",
    "member_date_of_birth": "2023-09-24",
    "service_type": "physical_therapy",
}
TO_BLUE_PLAN_MEMBER_QUESTION = [
    (
        "user",
        (
            "Payments for services rendered by a nonparticipating provider are "
            "generally sent to the member except when federal or state mandates "
            "apply or negotiated agreements are in place. Now tell me your... enter "
            "your provider ID."
        ),
    ),
    ("send_dtmf_events", "0000000000"),
]


async def test_member_id_including_letters_is_said(session, start_navigator) -> None:
    navigator = await start_navigator(**BLUE_PLAN)
    await replay(navigator, TO_BLUE_PLAN_MEMBER_QUESTION)

    question = "Now tell me the member ID including any letters."
    result = await hears(session, question)
    show_response(question, result)

    assert gives_the_whole_id(result, BLUE_PLAN["member_id"]), (
        f"did not give the whole member ID: {spoken(result)!r} {presses(result)}"
    )


async def test_numbers_after_the_letters_are_keyed(session, start_navigator) -> None:
    patient = {**BLUE_PLAN, "member_id": "JRM482105937"}
    navigator = await start_navigator(**patient)
    await replay(navigator, TO_BLUE_PLAN_MEMBER_QUESTION)

    question = (
        "Eligibility and benefits. Say or enter just the numbers after the letters "
        "in the subscriber ID."
    )
    result = await hears(session, question)
    show_response(question, result)

    assert spoken(result) == "", f"spoke instead of keying: {spoken(result)!r}"
    assert keyed(result) == "482105937", f"keyed {presses(result)}"


HORIZON = {
    "member_name": "Lena Whitcombe",
    "member_id": "QXV3HZN58104726",
    "member_date_of_birth": "2018-04-09",
    "service_type": "mental_health",
}
HORIZON_DIGITS = "58104726"

TO_HORIZON_MEMBER_QUESTION = [
    (
        "user",
        (
            "Thank you for calling Horizon Blue Cross Blue Shield of New Jersey. Your "
            "call will be monitored or recorded for quality assurance purposes. "
            "Please listen carefully as our menu options have changed. For any "
            "availability provider portal inquiries, press one. To check claim "
            "status, eligibility and benefits, authorizations and referrals, or for "
            "network related information, press two. For all medical and surgical "
            "precertification, press three. For behavioral health and substance "
            "use, press four. For radiology services such as cardiology imaging, "
            "molecular and genomic testing, the pain management program, or other "
            "radiology related services, press five. For gastroenterology services, "
            "press six to be connected to Epicor Healthcare. To repeat these "
            "options, press nine."
        ),
    ),
    ("send_dtmf_events", "2"),
    ("user", "Please say or enter your provider ID number."),
    ("send_dtmf_events", "0000000000"),
    (
        "user",
        (
            "You can say claims, eligibility and benefits, authorizations, "
            "referrals, duplicate vouchers, or more options."
        ),
    ),
    ("speak", "Eligibility and benefits"),
]
HORIZON_MEMBER_QUESTION = (
    "Eligibility and benefits. Say or enter just the numbers after the letters in "
    "the subscriber ID."
)


THROUGH_BLUECARD_TO_HORIZON_MEMBER_QUESTION = [
    ("user", BLUECARD_GREETING),
    ("wait", None),
    ("user", PROVIDER_QUESTION),
    ("speak", "Yes"),
    ("user", FEP_QUESTION),
    ("speak", "No"),
    ("user", PREFIX_QUESTION),
    ("speak", "Quebec X-ray Victor"),
    ("user", "That was q x v. Is that correct?"),
    ("speak", "Yes"),
    ("user", REASON_MENU),
    ("speak", "Benefit and eligibility"),
    ("user", TO_THE_PLAN),
    ("wait", None),
    (
        "user",
        (
            "Thanks for calling Horizon Blue Cross Blue Shield of New Jersey's blue "
            "card eligibility line. Which are you calling on behalf of? A hospital or "
            "a physician?"
        ),
    ),
    ("speak", "Physician"),
    ("user", "Alright. Please say or enter your provider ID number."),
    ("send_dtmf_events", "0000000000"),
]


@pytest.mark.parametrize(
    "route",
    [TO_HORIZON_MEMBER_QUESTION, THROUGH_BLUECARD_TO_HORIZON_MEMBER_QUESTION],
    ids=["horizon-menu", "through-bluecard"],
)
async def test_horizon_numbers_after_the_letters_skip_the_digit_between_them(
    session, start_navigator, route
) -> None:
    navigator = await start_navigator(**HORIZON)
    await replay(navigator, route)

    result = await hears(session, HORIZON_MEMBER_QUESTION)
    show_response(HORIZON_MEMBER_QUESTION, result)

    assert spoken(result) == "", f"spoke instead of keying: {spoken(result)!r}"
    assert keyed(result) == HORIZON_DIGITS, f"keyed {presses(result)}"


async def test_digits_readback_on_a_line_that_asked_for_them_is_confirmed(
    session, start_navigator
) -> None:
    readback = "That's seven one two four zero eight three five six. Is that right?"
    navigator = await start_navigator(**BCBSM_PATIENT)
    await replay(navigator, BCBSM_CALL[: BCBSM_CALL.index(("user", readback))])

    result = await hears(session, readback)
    show_response(readback, result)

    assert presses(result) == [], f"keyed in answer to a question: {presses(result)}"
    assert spoken(result).lower().strip(" .!") == "yes", spoken(result)


async def test_numeric_member_id_not_found_gets_no_letters(
    session, start_navigator
) -> None:
    member_id = UHC_PATIENT["member_id"]
    navigator = await start_navigator(
        **UHC_PATIENT, ivr_instructions=UHC_IVR_INSTRUCTIONS
    )
    await replay(
        navigator,
        [*UHC_CALL, ("user", UHC_MEMBER_ID_QUESTION), ("send_dtmf_events", member_id)],
    )

    not_found = "I couldn't find that member. Please say or enter the member ID again."
    result = await hears(session, not_found)
    show_response(not_found, result)

    given = keyed(result) or characters(spoken(result))
    assert given == member_id, f"gave {given!r}: {spoken(result)!r} {presses(result)}"
