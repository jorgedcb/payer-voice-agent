import logging
from os import getenv

from livekit.agents import inference, tts
from livekit.plugins import elevenlabs

logger = logging.getLogger(__name__)


DEFAULT_TTS_VOICE_ID = "0muxiGNHAVvmM1qWRtyV"
TTS_MODEL = "eleven_v4_turbo"


# External: LiveKit's ElevenLabs TTS plugin raises at construction when ELEVEN_API_KEY is unset.
def tts_chain(voice_id: str | None = None) -> list[tts.TTS]:
    chain: list[tts.TTS] = []
    if getenv("ELEVEN_API_KEY"):
        chain.append(
            elevenlabs.TTS(
                model=TTS_MODEL,
                voice_id=voice_id or DEFAULT_TTS_VOICE_ID,
            )
        )
    else:
        logger.error(
            "ELEVEN_API_KEY is not set; the call runs on the xAI voice instead"
        )
    chain.append(inference.TTS.from_model_string("xai/tts-1:rigel"))
    chain.append(
        inference.TTS.from_model_string(
            "cartesia/sonic-3:a167e0f3-df7e-4d52-a9c3-f949145efdab"
        )
    )
    return chain
