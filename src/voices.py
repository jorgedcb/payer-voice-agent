import logging
from os import getenv

from livekit.agents import inference, tts
from livekit.plugins import elevenlabs

logger = logging.getLogger(__name__)


DEFAULT_TTS_VOICE_ID = "QTKSa2Iyv0yoxvXY2V8a"
TTS_MODEL = "eleven_flash_v2_5"

TTS_VOICE_SETTINGS = elevenlabs.VoiceSettings(
    stability=0.7, similarity_boost=0.4, style=0.0, speed=1.02, use_speaker_boost=True
)


# External: LiveKit's ElevenLabs TTS plugin raises at construction when ELEVEN_API_KEY is unset.
def tts_chain(voice_id: str | None = None) -> list[tts.TTS]:
    chain: list[tts.TTS] = []
    if getenv("ELEVEN_API_KEY"):
        chain.append(
            elevenlabs.TTS(
                model=TTS_MODEL,
                voice_id=voice_id or DEFAULT_TTS_VOICE_ID,
                voice_settings=TTS_VOICE_SETTINGS,
            )
        )
    else:
        logger.error(
            "ELEVEN_API_KEY is not set; the call runs on the xAI voice instead"
        )
    chain.append(inference.TTS.from_model_string("xai/tts-1:carina"))
    chain.append(
        inference.TTS.from_model_string(
            "cartesia/sonic-3:9626c31c-bec5-4cca-baa8-f8ba9e84c8bc"
        )
    )
    return chain
