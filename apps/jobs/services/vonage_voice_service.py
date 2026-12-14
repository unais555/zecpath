
import logging
from pathlib import Path

from django.conf import settings
from vonage import Auth, Vonage
from vonage_voice import CreateCallRequest, Phone, ToPhone

logger = logging.getLogger(__name__)


class VonageVoiceService:

    def __init__(self):
        private_key_path = Path(settings.VONAGE_PRIVATE_KEY_PATH)

        if not private_key_path.exists():
            raise FileNotFoundError(
                f"Vonage private key not found: {private_key_path}"
            )

        private_key = private_key_path.read_text(encoding="utf-8")

        auth = Auth(
            application_id=settings.VONAGE_APPLICATION_ID,
            private_key=private_key,
        )

        self.client = Vonage(auth)

    def trigger_outbound_call(self, to_number, call_log_id):

        if not to_number:
            raise ValueError("Candidate phone number is missing.")

        # Vonage expects the phone number without the leading +.
        destination = str(to_number).strip().replace("+", "")

        if not destination.isdigit():
            raise ValueError("Invalid candidate phone number.")

        base_url = settings.PUBLIC_BASE_URL.rstrip("/")
        event_url = f"{base_url}/api/vonage/event/"
        answer_url = (
            f"{base_url}/api/vonage/answer/"
            f"?call_log_id={call_log_id}"
        )

        request = CreateCallRequest(
            answer_url=[answer_url],
            event_url=[event_url],
            to=[
                ToPhone(number=destination)
            ],
            from_=Phone(
                number=settings.VONAGE_FROM_NUMBER
            ),
        )

        response = self.client.voice.create_call(request)

        call_uuid = getattr(response, "uuid", None)

        if not call_uuid:
            raise RuntimeError(
                f"Vonage did not return a call UUID: {response}"
            )

        logger.info(
            "Vonage outbound call created. "
            "Call log ID: %s, UUID: %s",
            call_log_id,
            call_uuid,
        )

        return call_uuid
