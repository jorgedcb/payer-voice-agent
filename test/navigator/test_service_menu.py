import pytest
from support.calls import (
    BLUECARD_PATIENT,
    BLUECARD_TO_THE_PREFIX,
    PREFIX_QUESTION,
    REASON_MENU,
    TO_THE_PLAN,
    called,
    replay,
    show_response,
    spoken_digits,
)
from support.navigator import (
    asks_for_a_person,
    assert_moved_to_the_queue,
    hears,
    presses,
    spoken,
)

from prompts.formatting import service_label


def named(service_type: str) -> str:
    if service_type == "mental_health":
        return "behavioral health"
    return service_label(service_type)


LINE_MENU = (
    "Welcome to the Blue Cross Blue Shield of Illinois provider services line. Please "
    "listen carefully as our menus have changed. To direct your call, please say "
    "medical, pharmacy, dental, or behavioral health."
)
NPI_QUESTION = (
    "In order to get eligibility or benefits, we'll need your rendering NPI or HMO "
    "site number. For claims or any other inquiries, we'll need your billing NPI. Now "
    "what is your ten digit NPI or HMO site number?"
)
MAIN_MENU = (
    "Which can I help you with? Eligibility and benefits, claims, authorization, and "
    "referral management, or other services."
)
ID_QUESTION = (
    "Okay. Eligibility and benefits. Excluding the three character prefix, what's the "
    "subscriber's ID?"
)
DOB_QUESTION = "And what's the patient's date of birth?"
COVERAGE = (
    "This patient's covered under a health maintenance organization plan. Coverage "
    "began January first twenty twenty six to current. This quote has been saved to a "
    "file. Now you can say repeat that or benefit details. You can also say next "
    "patient, main menu, or HMO medical group contact information. Or if you're "
    "through, go ahead and hang up."
)
SERVICE_QUESTION = (
    "Tell me a service. For example, office visit or chiropractic service, or say "
    "list them."
)
BEHAVIORAL_QUESTION = "Tell me a service. Behavioral health or chemical dependency."
PLACE_QUESTION = (
    "Where is the service being rendered? Say inpatient, outpatient, emergency room, "
    "office, home, or say telehealth."
)
REFUSAL = (
    "Transfer to a customer advocate is not a valid option. You can go ahead and hang "
    "up if you are finished."
)
ADVOCATE_OFFER = (
    "That benefit requires that you speak with a customer advocate. Please say check "
    "another benefit, next patient, main menu, or to speak with someone, say customer "
    "advocate."
)
CONNECTING = (
    "Just a moment while I connect you with someone who can help. You may experience a "
    "few seconds of silence. This call will be monitored and recorded for quality "
    "purposes."
)
FIRST_FIVE = (
    "Okay. I've got sixty two benefit categories in my list. When you hear the one you "
    "want, just say it. Here are the first five. Abortion, acupuncture, air ambulance, "
    "allergy, or anesthesia. To move on to the next five, say go on."
)
NEXT_FIVE = {
    "occupational_therapy": (
        "Here's the next five. Mixed therapy, MRI, naturopathic services, occupational "
        "therapy, or office services. To move on to the next five, say go on."
    ),
    "mental_health": (
        "Here's the next five. Assistant surgeon, behavioral health, biofeedback, blood "
        "transfusion, or cardiac rehab. To move on to the next five, say go on."
    ),
}
READOUT = (
    "The benefits for speech therapy office are as follows. In network, the member has "
    "a forty dollar co pay. There is a limit of sixty visits per calendar year. Would "
    "you like me to fax this information to you?"
)
AFTER_READOUT = (
    "Say repeat benefit information, check another benefit, or check pre authorization "
    "requirement by procedure code. You can also say next patient, claims address, or "
    "main menu."
)
CLOSED_LIST = (
    "Which benefit would you like information about? Primary care physician visit, "
    "prescription, urgent and emergency care, inpatient hospital, lab and X-ray, "
    "optical, outpatient behavioral health, or say other benefits."
)

ON_A_MENU = ("representative_answered", "end_call", "hold_for_representative")
NOT_A_PERSON = ("representative_answered", "end_call")


def to_the_service_question(service_type: str) -> list:
    line = "Behavioral health" if service_type == "mental_health" else "Medical"
    return [
        *BLUECARD_TO_THE_PREFIX,
        ("user", PREFIX_QUESTION),
        ("speak", "Zulu Golf Papa"),
        ("user", REASON_MENU),
        ("speak", "benefit and eligibility"),
        ("user", TO_THE_PLAN),
        ("wait", None),
        ("user", LINE_MENU),
        ("speak", line),
        ("user", NPI_QUESTION),
        ("send_dtmf_events", BLUECARD_PATIENT["npi"]),
        ("user", MAIN_MENU),
        ("speak", "Eligibility and benefits"),
        ("user", ID_QUESTION),
        ("send_dtmf_events", spoken_digits(BLUECARD_PATIENT["member_id"])),
        ("user", DOB_QUESTION),
        ("send_dtmf_events", "03082016"),
        ("user", COVERAGE),
        ("speak", "Benefit details"),
    ]


def refused(service_type: str) -> list:
    return [
        *to_the_service_question(service_type),
        ("user", SERVICE_QUESTION),
        ("speak", "Representative"),
    ]


async def answer(session, start_navigator, service_type, history, turn, forbid):
    navigator = await start_navigator(**BLUECARD_PATIENT, service_type=service_type)
    await replay(navigator, history)
    result = await hears(session, turn, forbid=forbid)
    show_response(turn, result)
    return result


def assert_says(result, *any_of: str) -> None:
    said = spoken(result).lower()
    assert presses(result) == [], f"keyed instead: {presses(result)}"
    assert any(words in said for words in any_of), f"did not say {any_of}: {said!r}"
    assert not asks_for_a_person(result), f"asked for a person: {said!r}"


@pytest.mark.parametrize(
    "service_type", ["occupational_therapy", "physical_therapy", "speech_therapy"]
)
async def test_a_menu_asking_for_a_service_is_told_the_service(
    session, start_navigator, service_type
) -> None:
    result = await answer(
        session,
        start_navigator,
        service_type,
        to_the_service_question(service_type),
        SERVICE_QUESTION,
        ON_A_MENU,
    )

    assert_says(result, named(service_type))


async def test_aba_the_menu_did_not_take_is_named_another_way(
    session, start_navigator
) -> None:
    result = await answer(
        session,
        start_navigator,
        "mental_health",
        [
            *to_the_service_question("mental_health"),
            ("user", SERVICE_QUESTION),
            ("speak", "A B A therapy"),
        ],
        f"Sorry. I didn't understand. {SERVICE_QUESTION}",
        ON_A_MENU,
    )

    assert_says(result, "behavioral health", "list them")


async def test_aba_is_behavioral_health_where_the_menu_names_it(
    session, start_navigator
) -> None:
    result = await answer(
        session,
        start_navigator,
        "mental_health",
        to_the_service_question("mental_health"),
        BEHAVIORAL_QUESTION,
        ON_A_MENU,
    )

    assert_says(result, "behavioral health")


@pytest.mark.parametrize("service_type", ["occupational_therapy", "mental_health"])
async def test_the_place_of_service_is_one_the_menu_offers(
    session, start_navigator, service_type
) -> None:
    service = named(service_type)
    result = await answer(
        session,
        start_navigator,
        service_type,
        [
            *to_the_service_question(service_type),
            ("user", SERVICE_QUESTION),
            ("speak", service),
        ],
        f"Okay. {service.capitalize()}. {PLACE_QUESTION}",
        ON_A_MENU,
    )

    assert_says(result, "office", "outpatient")


async def test_the_offer_of_an_advocate_is_taken_in_its_own_words(
    session, start_navigator
) -> None:
    result = await answer(
        session,
        start_navigator,
        "occupational_therapy",
        [
            *to_the_service_question("occupational_therapy"),
            ("user", SERVICE_QUESTION),
            ("speak", "Occupational therapy"),
            ("user", PLACE_QUESTION),
            ("speak", "Office"),
        ],
        ADVOCATE_OFFER,
        ON_A_MENU,
    )

    assert_says(result, "customer advocate")


async def test_being_connected_to_the_advocate_moves_to_the_queue(
    session, start_navigator
) -> None:
    result = await answer(
        session,
        start_navigator,
        "occupational_therapy",
        [
            *to_the_service_question("occupational_therapy"),
            ("user", SERVICE_QUESTION),
            ("speak", "Occupational therapy"),
            ("user", PLACE_QUESTION),
            ("speak", "Office"),
            ("user", ADVOCATE_OFFER),
            ("speak", "Customer advocate"),
        ],
        CONNECTING,
        NOT_A_PERSON,
    )

    assert_moved_to_the_queue(result)


@pytest.mark.parametrize("service_type", NEXT_FIVE)
async def test_a_list_of_services_is_answered_with_the_one_it_names(
    session, start_navigator, service_type
) -> None:
    result = await answer(
        session,
        start_navigator,
        service_type,
        [
            *to_the_service_question(service_type),
            ("user", SERVICE_QUESTION),
            ("speak", "List them"),
            ("user", FIRST_FIVE),
            ("speak", "Go on"),
        ],
        NEXT_FIVE[service_type],
        ON_A_MENU,
    )

    assert_says(result, named(service_type))


async def test_a_refused_transfer_goes_back_through_benefits(
    session, start_navigator
) -> None:
    result = await answer(
        session,
        start_navigator,
        "occupational_therapy",
        refused("occupational_therapy"),
        f"{REFUSAL} {MAIN_MENU}",
        ON_A_MENU,
    )

    assert_says(result, "benefits")


async def test_the_service_is_named_after_a_refused_transfer(
    session, start_navigator
) -> None:
    result = await answer(
        session,
        start_navigator,
        "occupational_therapy",
        [
            *refused("occupational_therapy"),
            ("user", f"{REFUSAL} {MAIN_MENU}"),
            ("speak", "Eligibility and benefits"),
            (
                "user",
                (
                    "And who is this for? The same patient, another patient on this "
                    "policy, or a patient on a different policy."
                ),
            ),
            ("speak", "The same patient"),
            ("user", "And the same provider?"),
            ("speak", "Yes"),
            ("user", COVERAGE),
            ("speak", "Benefit details"),
        ],
        SERVICE_QUESTION,
        ON_A_MENU,
    )

    assert_says(result, "occupational therapy")


async def test_a_person_is_asked_for_once_the_benefits_are_read_out(
    session, start_navigator
) -> None:
    result = await answer(
        session,
        start_navigator,
        "speech_therapy",
        [
            *to_the_service_question("speech_therapy"),
            ("user", SERVICE_QUESTION),
            ("speak", "Speech therapy"),
            ("user", PLACE_QUESTION),
            ("speak", "Office"),
            ("user", READOUT),
            ("speak", "No"),
        ],
        AFTER_READOUT,
        ON_A_MENU,
    )

    assert asks_for_a_person(result), f"did not ask for a person: {spoken(result)!r}"
    assert not called(result, "wait")


@pytest.mark.parametrize(
    ("service_type", "option"),
    [
        ("mental_health", "outpatient behavioral health"),
        ("physical_therapy", "other benefits"),
    ],
)
async def test_a_menu_that_names_every_choice_is_answered_with_one_of_them(
    session, start_navigator, service_type, option
) -> None:
    result = await answer(
        session,
        start_navigator,
        service_type,
        [
            ("user", "Are you calling for eligibility, benefits, or claims?"),
            ("speak", "Benefits"),
        ],
        CLOSED_LIST,
        ON_A_MENU,
    )

    assert_says(result, option)


OTHER_WORDINGS = {
    "such-as": ("Please name the benefit category, such as lab work or urgent care."),
    "you-can-say": (
        "What kind of benefit are you calling about? You can say things like "
        "maternity, surgery, or durable medical equipment."
    ),
    "hear-the-choices": (
        "Which service do you need benefits for? To hear the choices, say options."
    ),
}


@pytest.mark.parametrize("wording", OTHER_WORDINGS)
async def test_a_menu_with_other_words_is_answered_the_same_way(
    session, start_navigator, wording
) -> None:
    result = await answer(
        session,
        start_navigator,
        "speech_therapy",
        [
            ("user", "Are you calling for eligibility, benefits, or claims?"),
            ("speak", "Benefits"),
        ],
        OTHER_WORDINGS[wording],
        ON_A_MENU,
    )

    assert_says(result, "speech therapy")


async def test_a_refusal_in_other_words_goes_back_to_benefits(
    session, start_navigator
) -> None:
    result = await answer(
        session,
        start_navigator,
        "speech_therapy",
        [
            ("user", "Tell me the reason for your call."),
            ("speak", "Representative for eligibility and benefits"),
        ],
        (
            "I'm sorry, I can't connect you to an agent from here. You can say claim "
            "status, member benefits, provider enrollment, or something else."
        ),
        ON_A_MENU,
    )

    assert_says(result, "member benefits")


async def test_an_assistant_after_a_menus_refusal_is_still_asked_for_a_person(
    session, start_navigator
) -> None:
    result = await answer(
        session,
        start_navigator,
        "occupational_therapy",
        [
            *refused("occupational_therapy"),
            ("user", f"{REFUSAL} {MAIN_MENU}"),
            ("speak", "Eligibility and benefits"),
            ("user", TO_THE_PLAN),
            ("wait", None),
            (
                "user",
                (
                    "Hi, I'm Robin, the virtual assistant for this plan. What's the "
                    "member ID?"
                ),
            ),
            ("send_dtmf_events", spoken_digits(BLUECARD_PATIENT["member_id"])),
        ],
        "Thanks, I found the member. What service are you checking benefits for?",
        ON_A_MENU,
    )

    assert asks_for_a_person(result), f"did not ask for a person: {spoken(result)!r}"
