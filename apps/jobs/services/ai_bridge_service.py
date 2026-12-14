# apps/jobs/services/ai_bridge_service.py

import logging
import os
import threading
from functools import lru_cache

from voice_engine.whisper_service import WhisperService
from voice_engine.kokoro_service import KokoroService
from apps.jobs.services.ai_flow_manager import AIFlowManager

logger = logging.getLogger(__name__)

# The models are shared by every interview in this process. Serialize access
# so two candidates talking at once don't call the same model concurrently.
_WHISPER_LOCK = threading.Lock()
_KOKORO_LOCK = threading.Lock()

REPEAT_PROMPT = (
    "I couldn't hear your answer clearly. Could you please repeat that?"
)


@lru_cache(maxsize=1)
def get_whisper_service():
    logger.info("Loading Whisper model...")
    return WhisperService()


@lru_cache(maxsize=1)
def get_kokoro_service():
    logger.info("Loading Kokoro model...")
    return KokoroService(language="a")


class AIBridgeService:

    VOICE = "af_heart"

    def __init__(self, session_id):
        self.session_id = session_id
        self.whisper = get_whisper_service()
        self.kokoro = get_kokoro_service()
        self.ai_flow = AIFlowManager(session_id)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def process_audio(self, audio_path, output_path):
        """Audio file -> Whisper -> Gemini -> Kokoro -> speech audio."""
        if not audio_path or not os.path.isfile(audio_path):
            raise FileNotFoundError(f"Audio file does not exist: {audio_path}")

        return self._run(
            lambda: self.whisper.transcribe(audio_path), output_path
        )

    def process_audio_bytes(self, audio_bytes, output_path):
        """Audio bytes (from the browser) -> Whisper -> Gemini -> Kokoro."""
        if not audio_bytes:
            raise ValueError("Audio data cannot be empty.")

        return self._run(
            lambda: self.whisper.transcribe_bytes(audio_bytes), output_path
        )

    def speak(self, text, output_path):
        """Turn text into speech (used for the first question)."""
        if not text or not text.strip():
            raise ValueError("Text cannot be empty.")
        if not output_path:
            raise ValueError("Output audio path cannot be empty.")

        return self._synthesize(text, output_path)

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _run(self, transcribe, output_path):
        if not output_path:
            raise ValueError("Output audio path cannot be empty.")

        try:
            with _WHISPER_LOCK:
                candidate_text = (transcribe() or "").strip()

            if candidate_text:
                response_text, is_complete = (
                    self.ai_flow.process_candidate_answer(candidate_text)
                )
            else:
                # Silence / unintelligible: ask again instead of raising an
                # error, and don't advance the interview.
                logger.info("No speech detected for session %s", self.session_id)
                response_text, is_complete = REPEAT_PROMPT, False

            if not response_text or not response_text.strip():
                raise RuntimeError("AI returned an empty response.")

            generated_audio = self._synthesize(response_text, output_path)

            return {
                "transcript": candidate_text,
                "response_text": response_text,
                "audio_path": generated_audio,
                "is_complete": is_complete,
            }

        except Exception:
            logger.exception(
                "AI bridge processing failed for session %s", self.session_id
            )
            raise

    def _synthesize(self, text, output_path):
        output_directory = os.path.dirname(output_path)
        if output_directory:
            os.makedirs(output_directory, exist_ok=True)

        with _KOKORO_LOCK:
            return self.kokoro.generate_speech(
                text=text,
                output_path=output_path,
                voice=self.VOICE,
            )
