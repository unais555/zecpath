
import logging
from functools import wraps

from django.conf import settings
from django.http import HttpResponseForbidden

from twilio.request_validator import RequestValidator

logger = logging.getLogger(__name__)


def twilio_signature_required(view_func):
    """
    Allow requests only when their Twilio signature is valid.
    """

    @wraps(view_func)
    def wrapper(request, *args, **kwargs):

        auth_token = getattr(
            settings,
            "TWILIO_AUTH_TOKEN",
            None
        )

        public_base_url = getattr(
            settings,
            "PUBLIC_BASE_URL",
            ""
        ).rstrip("/")

        signature = request.META.get(
            "HTTP_X_TWILIO_SIGNATURE",
            ""
        )

        # Fail closed if configuration is missing
        if not auth_token or not public_base_url:
            logger.error(
                "Twilio signature validation is not configured."
            )
            return HttpResponseForbidden(
                "Webhook validation unavailable."
            )

        # Reject requests without Twilio signature
        if not signature:
            logger.warning(
                "Rejected webhook: missing Twilio signature."
            )
            return HttpResponseForbidden(
                "Missing Twilio signature."
            )

        # Reconstruct the exact externally accessible URL
        webhook_url = (
            public_base_url + request.get_full_path()
        )

        validator = RequestValidator(auth_token)

        # Validate URL, POST parameters and signature
        is_valid = validator.validate(
            webhook_url,
            request.POST,
            signature
        )

        if not is_valid:
            logger.warning(
                "Rejected webhook: invalid Twilio signature."
            )
            return HttpResponseForbidden(
                "Invalid Twilio signature."
            )

        return view_func(request, *args, **kwargs)

    return wrapper
