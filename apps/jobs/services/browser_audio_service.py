
import logging
import uuid

from django.conf import settings

logger = logging.getLogger(__name__)


class BrowserAudioService:

    def __init__(self, session_id):
        self.session_id = session_id

        self.base_directory = (
            settings.AI_INTERVIEW_AUDIO_DIR
        )

        self.output_directory = (
            self.base_directory / "output"
        )

        self.output_directory.mkdir(
            parents=True,
            exist_ok=True,
        )

    def get_output_path(self):
        """
        Generate a unique WAV output path for Kokoro.
        """

        filename = (
            f"session_{self.session_id}_"
            f"{uuid.uuid4().hex}.wav"
        )

        return str(self.output_directory / filename)
