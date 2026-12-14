
import io
import logging
import time

from faster_whisper import WhisperModel

logger = logging.getLogger(__name__)


class WhisperService:

    def __init__(self):
        self.model = WhisperModel(
            "tiny",
            device="cpu",
            compute_type="int8",
        )

        self.max_retries = 2

    def _transcribe_with_retry(self, audio_source):

        for attempt in range(self.max_retries + 1):

            try:
                # Reset audio stream before every retry.
                if hasattr(audio_source, "seek"):
                    audio_source.seek(0)

                segments, info = self.model.transcribe(
                    audio_source,
                    beam_size=1,
                    vad_filter=True,
                )

                transcript = " ".join(
                    segment.text.strip()
                    for segment in segments
                ).strip()

                if not transcript:
                    logger.warning("Whisper detected no speech.")

                return transcript

            except Exception:

                if attempt == self.max_retries:
                    logger.exception(
                        "Whisper transcription failed after retries."
                    )
                    raise

                delay = 2 ** attempt

                logger.warning(
                    "Whisper transcription failed. "
                    "Retrying in %s seconds (attempt %s).",
                    delay,
                    attempt + 1,
                    exc_info=True,
                )

                time.sleep(delay)

    def transcribe(self, audio_path):

        if not audio_path:
            raise ValueError("Audio path cannot be empty.")

        return self._transcribe_with_retry(audio_path)

    def transcribe_bytes(self, audio_bytes):

        if not audio_bytes:
            raise ValueError("Audio data cannot be empty.")

        audio_stream = io.BytesIO(audio_bytes)

        return self._transcribe_with_retry(audio_stream)
