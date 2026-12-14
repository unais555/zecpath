import logging
import time
from urllib.parse import urlencode

from django.conf import settings
from twilio.base.exceptions import TwilioRestException
from twilio.rest import Client

logger = logging.getLogger(__name__)


class AIVoiceAPIError(Exception):
    """Raised when the voice provider fails with a non-retryable or exhausted error."""


class AIVoiceRateLimitError(AIVoiceAPIError):
    """Raised when the voice provider returns HTTP 429."""


class AIVoiceBridgeService:
    """Central bridge between Django, Twilio telephony, and async AI interview tasks."""

    DEFAULT_VOICES = {
        "en-IN": "Polly.Raveena",
        "en-US": "Polly.Joanna",
    }
    DEAD_AIR_PROMPT = "I'm sorry, I didn't catch that. Can you repeat?"

    def __init__(self):
        self.twilio_client = Client(
            settings.TWILIO_ACCOUNT_SID,
            settings.TWILIO_AUTH_TOKEN,
        )
        self.from_number = settings.TWILIO_PHONE_NUMBER
        self.max_retries = 3

    def get_base_url(self) -> str:
        base_url = getattr(settings, "PUBLIC_BASE_URL", "").rstrip("/")
        if not base_url:
            raise AIVoiceAPIError("PUBLIC_BASE_URL is not configured for voice webhooks.")
        return base_url

    def select_voice(self, language: str = "en-IN", voice: str | None = None) -> str:
        if voice:
            return voice
        return self.DEFAULT_VOICES.get(language, "Polly.Raveena")

    def build_webhook_url(self, call_log_id: int, language: str = "en-IN", voice: str | None = None) -> str:
        selected_voice = self.select_voice(language=language, voice=voice)
        query = urlencode({"language": language, "voice": selected_voice})
        return f"{self.get_base_url()}/api/voice/webhook/{call_log_id}/?{query}"

    def build_status_callback_url(self, call_log_id: int) -> str:
        return f"{self.get_base_url()}/api/voice/status/{call_log_id}/"

    def trigger_outbound_call(
        self,
        to_number: str,
        call_log_id: int,
        language: str = "en-IN",
        voice: str | None = None,
    ) -> str:
        """Initiates an outbound call with AMD enabled and exponential backoff on transient errors."""
        webhook_url = self.build_webhook_url(call_log_id=call_log_id, language=language, voice=voice)
        status_callback_url = self.build_status_callback_url(call_log_id=call_log_id)

        for attempt in range(self.max_retries):
            try:
                # call = self.twilio_client.calls.create(
                #     to=to_number,
                #     from_=self.from_number,
                #     url=webhook_url,
                #     method="POST",
                #     status_callback=status_callback_url,
                #     status_callback_method="POST",
                #     status_callback_event=[
                #         "initiated",
                #         "ringing",
                #         "answered",
                #         "completed",
                #     ],
                #     timeout=30,
                # )



                #We are temporarily removing status_callback_event to investigate the trial-account parameter error.
                call = self.twilio_client.calls.create(
                    to=to_number,
                    from_=self.from_number,
                    url=webhook_url,
                )
                
                
                logger.info("Outbound call initiated: call_log_id=%s sid=%s", call_log_id, call.sid)
                return call.sid
            except TwilioRestException as exc:
                self._handle_twilio_exception(exc, attempt)

        raise AIVoiceAPIError(f"Failed to initiate call for call_log_id={call_log_id} after retries.")

    def _handle_twilio_exception(self, exc: TwilioRestException, attempt: int) -> None:
        status = getattr(exc, "status", None)
        is_last_attempt = attempt >= self.max_retries - 1

        if status == 429 and not is_last_attempt:
            backoff_seconds = 2**attempt
            logger.warning("Twilio rate limited (429). Retrying in %ss...", backoff_seconds)
            time.sleep(backoff_seconds)
            return

        if status is not None and status >= 500 and not is_last_attempt:
            backoff_seconds = 2**attempt
            logger.warning("Twilio server error (%s). Retrying in %ss...", status, backoff_seconds)
            time.sleep(backoff_seconds)
            return

        if status == 429:
            raise AIVoiceRateLimitError(f"Twilio rate limit exceeded: {exc}") from exc

        raise AIVoiceAPIError(f"Twilio call error ({status}): {exc}") from exc

    @staticmethod
    def is_valid_transcript(transcript: str | None) -> bool:
        if not transcript:
            return False
        cleaned = transcript.strip()
        # Reject empty strings or single-word noise/garble
        return len(cleaned) >= 2 and any(ch.isalpha() for ch in cleaned)

    @classmethod
    def build_say_gather_twiml(
        cls,
        prompt_text: str,
        action_url: str,
        language: str = "en-IN",
        voice: str = "Polly.Raveena",
        hangup: bool = False,
    ) -> str:
        safe_text = (
            prompt_text.replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace('"', "&quot;")
        )
        if hangup:
            return (
                '<?xml version="1.0" encoding="UTF-8"?>'
                "<Response>"
                f'<Say voice="{voice}" language="{language}">{safe_text}</Say>'
                "<Hangup/>"
                "</Response>"
            )
        return (
            '<?xml version="1.0" encoding="UTF-8"?>'
            "<Response>"
            f'<Gather input="speech" language="{language}" speechTimeout="auto" action="{action_url}" method="POST">'
            f'<Say voice="{voice}" language="{language}">{safe_text}</Say>'
            "</Gather>"
            "</Response>"
        )