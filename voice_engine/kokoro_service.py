
import logging
import os
import time

import numpy as np
import soundfile as sf
from kokoro import KPipeline

logger = logging.getLogger(__name__)


class KokoroService:

    def __init__(self, language="a"):
        self.pipeline = KPipeline(lang_code=language)
        self.max_retries = 2

    def generate_speech(self, text, output_path, voice="af_heart"):

        if not text or not text.strip():
            raise ValueError("Text cannot be empty.")

        if not output_path:
            raise ValueError("Output path cannot be empty.")

        output_directory = os.path.dirname(output_path)

        if output_directory:
            os.makedirs(output_directory, exist_ok=True)

        for attempt in range(self.max_retries + 1):

            try:
                logger.info(
                    "Generating speech using Kokoro. Attempt %s",
                    attempt + 1,
                )

                generator = self.pipeline(
                    text,
                    voice=voice,
                    speed=1,
                )

                audio_chunks = []

                for _, _, audio in generator:
                    audio_chunks.append(audio)

                if not audio_chunks:
                    raise RuntimeError("Kokoro generated no audio.")

                audio = np.concatenate(audio_chunks)

                if audio.size == 0:
                    raise RuntimeError("Generated audio is empty.")

                sf.write(output_path, audio, 24000)

                logger.info("Speech generated successfully: %s", output_path)

                return output_path

            except Exception:

                if attempt == self.max_retries:
                    logger.exception(
                        "Kokoro speech generation failed after retries."
                    )
                    raise

                delay = 2 ** attempt

                logger.warning(
                    "Kokoro failed. Retrying in %s seconds.",
                    delay,
                    exc_info=True,
                )

                time.sleep(delay)
