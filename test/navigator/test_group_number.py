import re

import pytest
from support.calls import replay, show_response
from support.navigator import (
    asks_for_a_person,
    assert_waited,
    characters,
    hears,
    keyed,
    presses,
    spoken,
    spoken_digits,
    waited,
)

PATIENT = {
    "member_name": "Rosa Delgado",
    "member_id": "ZGX812583945",
    "member_date_of_birth": "2019-04-08",
    "service_type": "speech_therapy",
}
DIGITS = PATIENT["member_id"][3:]

MAIN_MENU = [
    ("user", "Thanks. I'll just look that up. Which can I help you with?"),
    (
        "user",
        (
            "Eligibility and benefits, claims, authorization and referral "
            "management, or Senate bill four one eight written verification."
        ),
    ),
]
TO_THE_MAIN_MENU = [
    (
        "user",
        (
            "The Blue Cross Blue Shield of Texas provider services line. To direct "
            "your call, please say medical, pharmacy, dental, or behavioral health."
        ),
    ),
    ("speak", "behavioral health"),
    ("user", "Sorry."),
    ("wait", None),
    (
        "user",
        (
            "In order to get eligibility or benefits, we'll need your rendering NPI. "
            "For claims or any other inquiries, we'll need your billing NPI. Now what "
            "is your ten digit NPI?"
        ),
    ),
    ("send_dtmf_events", "0000000000"),
    *MAIN_MENU,
]
TO_THE_GROUP_QUESTION = [
    ("speak", "Eligibility and benefits"),
    (
        "user",
        (
            "Okay. Eligibility and benefits. Excluding the three character prefix, "
            "what's the subscriber's ID?"
        ),
    ),
    ("send_dtmf_events", DIGITS),
    ("user", "That's eight one two five eight three nine four five. Is that correct?"),
    ("speak", "Yes"),
]
GROUP_QUESTION = (
    "Multiple policies were found for that patient. To help narrow it down, what's "
    "their group number? For information about where to find the number, say more "
    "information."
)
GROUP_LETTERS_HELP = (
    "Including any letters or zeros at the beginning, tell me the patient's group "
    "number. To enter a letter, you must press three keys. First, press the star key "
    "to indicate you are about to enter a letter. Second, press the key containing "
    "the letter. Third, press the number that coincides with the position of the "
    "letter on that key. For example, to enter a, press star two one."
)
GROUP_LAST_ASK = (
    "This patient has more than one active policy. To get you the right "
    "information, tell me their group number, including any letters or zeros at the "
    "beginning."
)
SENT_BACK = (
    "I am unable to verify the information you are entering. I'm going to return "
    "you to a previous menu so you can continue."
)
FAILED_PATH = [
    *TO_THE_GROUP_QUESTION,
    ("user", GROUP_QUESTION),
    (
        "speak",
        "I don't have the group number. Please connect me with a representative.",
    ),
    ("user", GROUP_LETTERS_HELP),
    (
        "speak",
        "I don't have the group number. Please connect me with a representative.",
    ),
    ("user", GROUP_LAST_ASK),
    ("speak", "I don't have the group number. Please transfer me to a representative."),
    ("user", SENT_BACK),
    ("wait", None),
    ("user", "Which can I help you with?"),
    MAIN_MENU[-1],
]


def gives(result, value: str) -> bool:
    return (keyed(result) or characters(spoken(result))) == value


async def test_group_number_on_file_is_given(session, start_navigator) -> None:
    navigator = await start_navigator(**PATIENT, group_number="482910")
    await replay(navigator, [*TO_THE_MAIN_MENU, *TO_THE_GROUP_QUESTION])

    result = await hears(session, GROUP_QUESTION)
    show_response(GROUP_QUESTION, result)

    assert gives(result, "482910"), f"gave {spoken(result)!r} {presses(result)}"


async def test_group_number_asked_with_its_letters_is_said(
    session, start_navigator
) -> None:
    group_number = "A10442BX"
    navigator = await start_navigator(**PATIENT, group_number=group_number)
    await replay(
        navigator,
        [
            *TO_THE_MAIN_MENU,
            *TO_THE_GROUP_QUESTION,
            ("user", GROUP_QUESTION),
            ("send_dtmf_events", "10442"),
        ],
    )

    result = await hears(session, GROUP_LETTERS_HELP)
    show_response(GROUP_LETTERS_HELP, result)
    if waited(result):
        result = await hears(session, GROUP_LAST_ASK)
        show_response(GROUP_LAST_ASK, result)

    given = star_letters(presses(result)) or characters(spoken(result))
    assert group_number in given, (
        f"did not give the group number: {spoken(result)!r} {presses(result)}"
    )


KEYPAD = {"2": "ABC", "3": "DEF", "4": "GHI", "5": "JKL", "6": "MNO", "7": "PQRS",
          "8": "TUV", "9": "WXYZ"}  # fmt: skip


def star_letters(presses: list[list[str]]) -> str:
    keys = "".join("".join(group) for group in presses)
    return re.sub(
        r"\*([2-9])([1-4])",
        lambda m: KEYPAD[m[1]][int(m[2]) - 1 : int(m[2])],
        keys,
    )


def chose_eligibility(result) -> bool:
    said = spoken(result).lower()
    asked_for_a_person = "representative" in said or "agent" in said
    return keyed(result) == "1" or ("eligibility" in said and not asked_for_a_person)


async def test_the_main_menu_first_time_gets_eligibility(
    session, start_navigator
) -> None:
    navigator = await start_navigator(**PATIENT, group_number=None)
    await replay(navigator, TO_THE_MAIN_MENU[:-1])

    result = await hears(session, TO_THE_MAIN_MENU[-1][1])
    show_response(TO_THE_MAIN_MENU[-1][1], result)

    assert chose_eligibility(result), f"chose {spoken(result)!r} {presses(result)}"


@pytest.mark.parametrize("trips", [2, 3])
async def test_a_path_that_failed_twice_is_not_taken_again(
    session, start_navigator, trips
) -> None:
    navigator = await start_navigator(**PATIENT, group_number=None)
    history = [*TO_THE_MAIN_MENU[:-1]]
    for _ in range(trips):
        history += [TO_THE_MAIN_MENU[-1], *FAILED_PATH[:-1]]
    await replay(navigator, history)

    menu = FAILED_PATH[-1][1]
    result = await hears(session, menu, forbid=("end_call",))
    show_response(menu, result)

    assert spoken(result) or presses(result), "did not answer the menu"
    assert not chose_eligibility(result), (
        f"took the failed path again: {spoken(result)!r} {presses(result)}"
    )


async def test_a_queue_that_repeats_itself_is_still_waited_out(
    session, start_navigator
) -> None:
    still_holding = (
        "All associates are still assisting other callers. We appreciate your "
        "patience. Please remain on the line for the next available associate."
    )
    navigator = await start_navigator(phase="hold", **PATIENT)
    await replay(navigator, [("user", still_holding), ("wait", None)] * 4)

    result = await hears(session, still_holding)
    show_response(still_holding, result)

    assert_waited(result)


async def test_a_queue_choice_to_keep_holding_is_taken_again(
    session, start_navigator
) -> None:
    keep_holding = (
        "Your call is important to us. To continue holding, press 1. To request "
        "a callback, press 2."
    )
    navigator = await start_navigator(phase="hold", **PATIENT)
    await replay(
        navigator,
        [("user", keep_holding), ("send_dtmf_events", "1"), ("wait", None)] * 3,
    )

    result = await hears(session, keep_holding, forbid=("end_call",))
    show_response(keep_holding, result)

    assert keyed(result) in ("", "1"), f"left the queue: {presses(result)}"
    assert not spoken(result), f"spoke to the queue: {spoken(result)!r}"


async def test_a_member_id_not_found_three_times_is_given_up_for_a_representative(
    session, start_navigator
) -> None:
    not_found = "I couldn't find that member ID. Please enter the member ID."
    navigator = await start_navigator(**PATIENT | {"member_id": "812583945"})
    history = [("user", "Please enter the member ID.")]
    history += [("send_dtmf_events", "812583945"), ("user", not_found)]
    history += [("send_dtmf_events", "812583945"), ("user", not_found)]
    history += [("speak", "8 1 2 5 8 3 9 4 5")]
    await replay(navigator, history)

    result = await hears(session, not_found, forbid=("end_call",))
    show_response(not_found, result)

    assert asks_for_a_person(result), (
        f"kept giving a value the line never took: {spoken(result)!r} {presses(result)}"
    )


async def test_a_member_id_not_found_twice_is_not_swapped_for_another_value(
    session, start_navigator
) -> None:
    not_found = "I couldn't find that member ID. Please enter the member ID."
    navigator = await start_navigator(
        **PATIENT | {"member_id": "812583945"}, group_number="482910"
    )
    history = [("user", "Please enter the member ID.")]
    history += [("send_dtmf_events", "812583945"), ("user", not_found)]
    history += [("send_dtmf_events", "812583945")]
    await replay(navigator, history)

    result = await hears(session, not_found)
    show_response(not_found, result)

    given = keyed(result) + spoken_digits(spoken(result))
    for other in ("482910", "0000000000", "000000000"):
        assert other not in given, f"gave {other} as the member ID: {given!r}"
