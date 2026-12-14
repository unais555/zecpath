from django.test import TestCase, RequestFactory, override_settings
from django.http import JsonResponse

from twilio.request_validator import RequestValidator

from apps.jobs.decorators import twilio_signature_required


@twilio_signature_required
def dummy_twilio_view(request):
    return JsonResponse({"message": "Verified"})


@override_settings(
    TWILIO_AUTH_TOKEN="test_auth_token",
    PUBLIC_BASE_URL="https://example.com",
)
class TwilioSecurityTests(TestCase):

    def setUp(self):
        self.factory = RequestFactory()
        self.validator = RequestValidator("test_auth_token")

    def test_valid_signature(self):
        request = self.factory.post(
            "/api/voice/webhook/1/?language=en-IN",
            {"SpeechResult": "Hello"},
        )

        url = (
            "https://example.com"
            + request.get_full_path()
        )

        request.META["HTTP_X_TWILIO_SIGNATURE"] = (
            self.validator.compute_signature(
                url,
                request.POST,
            )
        )

        response = dummy_twilio_view(request)

        self.assertEqual(response.status_code, 200)

    def test_invalid_signature(self):
        request = self.factory.post(
            "/api/voice/webhook/1/",
            {"SpeechResult": "Hello"},
        )

        request.META["HTTP_X_TWILIO_SIGNATURE"] = "invalid"

        response = dummy_twilio_view(request)

        self.assertEqual(response.status_code, 403)

    def test_missing_signature(self):
        request = self.factory.post(
            "/api/voice/webhook/1/",
            {"SpeechResult": "Hello"},
        )

        response = dummy_twilio_view(request)

        self.assertEqual(response.status_code, 403)