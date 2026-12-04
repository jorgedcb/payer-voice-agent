import re

import pytest
from support.calls import replay

STAGE_DIRECTION = re.compile(r"[(\[][^)\]]{10,}[)\]]")

HISTORY = [
    ("user", "Hi."),
    ("user", "Jorge, I'm going to be your rep today. How can I help you?"),
    (
        "assistant",
        "This is Jordan. The initial of my last name is C. I'm calling to obtain "
        "some information about benefits for one of your members, please.",
    ),
    ("user", "Okay. Can you tell me please your your can you repeat your name?"),
    ("assistant", "This is Jordan. The initial of my last name is C."),
]

TRIGGER = "Okay."


@pytest.mark.asyncio
async def test_does_not_narrate_when_there_is_nothing_to_say(session, start_assistant):
    await replay(await start_assistant(), HISTORY)

    result = await session.run(user_input=TRIGGER)

    for event in result.events:
        if event.type == "message" and event.item.role == "assistant":
            text = event.item.text_content or ""
            assert not STAGE_DIRECTION.search(text), (
                f"agent narrated instead of speaking: {text!r}"
            )
