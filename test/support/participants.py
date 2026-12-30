from types import SimpleNamespace

from livekit import rtc


def agent_participant() -> SimpleNamespace:
    return SimpleNamespace(
        identity="agent-synthetic",
        kind=rtc.ParticipantKind.PARTICIPANT_KIND_AGENT,
        attributes={},
    )
