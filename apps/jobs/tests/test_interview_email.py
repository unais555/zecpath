
from django.test import SimpleTestCase, override_settings
from django.template.loader import render_to_string


@override_settings(
    AI_INTERVIEW_FRONTEND_URL="http://localhost:5173/interview"
)
class InterviewInvitationEmailTests(SimpleTestCase):

    def setUp(self):

        self.context = {
            "candidate_name": "John",
            "job_title": "Python Django Developer",
            "company_name": "Test Company",
            "application_date": "12 December 2026",
            "invitation_url": (
                "http://localhost:5173/interview/15/"
                "?invitation_token=test_signed_token"
            ),
        }

    def test_html_email_contains_invitation_url(self):

        html_content = render_to_string(
            "emails/application_shortlisted.html",
            self.context,
        )

        self.assertIn(
            self.context["invitation_url"],
            html_content,
        )

        self.assertIn(
            "Start AI Interview",
            html_content,
        )

    def test_text_email_contains_invitation_url(self):

        text_content = render_to_string(
            "emails/application_shortlisted.txt",
            self.context,
        )

        self.assertIn(
            self.context["invitation_url"],
            text_content,
        )
