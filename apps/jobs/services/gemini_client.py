
import logging
import time

from django.conf import settings
from google import genai
from google.genai import errors

logger = logging.getLogger(__name__)

if not settings.GEMINI_API_KEY:
    raise ValueError("GEMINI_API_KEY is missing from environment variables.")

client = genai.Client(
    api_key=settings.GEMINI_API_KEY
)

MODEL_NAME = "gemini-3.5-flash-lite"

MAX_RETRIES = 3


def generate_content_with_retry(**kwargs):
    """
    Generate Gemini content with retry handling
    for temporary API failures and rate limits.
    """

    for attempt in range(MAX_RETRIES):

        try:
            return client.models.generate_content(
                model=MODEL_NAME,
                **kwargs
            )

        except errors.APIError as exc:

            status_code = getattr(exc, "code", None)

            # Retry rate limits and temporary server errors.
            if status_code not in (429, 500, 502, 503, 504):
                logger.exception("Gemini API request failed.")
                raise

            if attempt == MAX_RETRIES - 1:
                logger.exception(
                    "Gemini API failed after all retry attempts."
                )
                raise

            delay = 2 ** attempt

            logger.warning(
                "Gemini API error %s. Retrying in %s seconds.",
                status_code,
                delay,
            )

            time.sleep(delay)
