
from django.core import mail
from django.test import TestCase, override_settings

from apps.jobs.models import NotificationLog
from apps.jobs.tasks import send_async_email


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
)
class InterviewEmailTaskTests(TestCase):

    def setUp(self):

        self.recipient = "candidate@example.com"

        self.subject = "You've been shortlisted!"

        self.invitation_url = (
            "http://localhost:5173/interview/15/"
            "?invitation_token=test_signed_token"
        )

        self.context = {
            "candidate_name": "John",
            "job_title": "Python Django Developer",
            "company_name": "Test Company",
            "application_date": "12 December 2026",
            "invitation_url": self.invitation_url,
        }

        self.notification = NotificationLog.objects.create(
            recipient=self.recipient,
            subject=self.subject,
            event_type="SHORTLISTED",
            status="PENDING",
        )

    def test_email_task_sends_invitation_successfully(self):

        send_async_email.run(
            log_id=self.notification.id,
            recipient_email=self.recipient,
            subject=self.subject,
            template_name="application_shortlisted",
            context=self.context,
            event_type="SHORTLISTED",
        )

        # Verify email was sent to the in-memory backend.
        self.assertEqual(len(mail.outbox), 1)

        sent_email = mail.outbox[0]

        self.assertEqual(
            sent_email.to,
            [self.recipient],
        )

        self.assertEqual(
            sent_email.subject,
            self.subject,
        )

        # Verify invitation URL in plain-text content.
        self.assertIn(
            self.invitation_url,
            sent_email.body,
        )

        # Verify HTML alternative exists.
        self.assertEqual(
            len(sent_email.alternatives),
            1,
        )

        html_content = sent_email.alternatives[0][0]

        self.assertIn(
            self.invitation_url,
            html_content,
        )

        # Verify notification status changed to SUCCESS.
        self.notification.refresh_from_db()

        self.assertEqual(
            self.notification.status,
            "SUCCESS",
        )
