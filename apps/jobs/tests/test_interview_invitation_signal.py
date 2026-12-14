
from unittest.mock import patch
from urllib.parse import urlparse, parse_qs

from django.contrib.auth import get_user_model
from django.test import TransactionTestCase, override_settings

from apps.jobs.models import (
    EmployerProfile,
    CandidateProfile,
    Job,
    Application,
    AIInterviewSession,
    NotificationLog,
)
from apps.jobs.services.interview_invitation_service import (
    validate_interview_invitation_token,
)


User = get_user_model()


@override_settings(
    AI_INTERVIEW_FRONTEND_URL="http://localhost:5173/interview"
)
class InterviewInvitationSignalTests(TransactionTestCase):

    def setUp(self):

        self.email_patcher = patch(
            "apps.jobs.signals.send_async_email.delay"
        )
        self.mock_send_email = self.email_patcher.start()
        self.addCleanup(self.email_patcher.stop)

        # Create candidate.
        self.candidate_user = User.objects.create(
            email="invitation_candidate@example.com",
            role=User.Role.CANDIDATE,
            is_active=True,
        )

        self.candidate_profile = (
            CandidateProfile.objects.get(
                user=self.candidate_user
            )
        )

        # Create employer.
        self.employer_user = User.objects.create(
            email="invitation_employer@example.com",
            role=User.Role.EMPLOYER,
            is_active=True,
        )

        self.employer_profile = EmployerProfile.objects.get(
            user=self.employer_user
        )

        # Create job.
        self.job = Job.objects.create(
            employer=self.employer_profile,
            title="Python Django Developer",
            description="Backend developer position.",
            skills="Python, Django",
            experience=2,
            location="Kochi",
            status=Job.JobStatus.OPEN,
        )

        # Initially create an APPLIED application.
        self.application = Application.objects.create(
            job=self.job,
            candidate=self.candidate_profile,
            status=Application.ApplicationStatus.APPLIED,
            ats_score=85,
        )

    def test_shortlisting_creates_interview_invitation(self):

        # Change application status to SHORTLISTED.
        self.application.status = (
            Application.ApplicationStatus.SHORTLISTED
        )
        self.application.save()

        # Verify interview session was created.
        session = AIInterviewSession.objects.get(
            application=self.application
        )

        self.assertIsNotNone(session)

        # Verify shortlisted notification was created.
        notification = NotificationLog.objects.filter(
            recipient=self.candidate_user.email,
            event_type="SHORTLISTED",
        ).first()

        self.assertIsNotNone(notification)

        # Verify email task was triggered.
        self.assertGreaterEqual(
            self.mock_send_email.call_count,
            2,
        )

        shortlisted_call = next(
            call
            for call in self.mock_send_email.call_args_list
            if call.kwargs.get("event_type") == "SHORTLISTED"
        )

        email_context = shortlisted_call.kwargs["context"]

        invitation_url = email_context["invitation_url"]

        # Verify invitation URL.
        parsed_url = urlparse(invitation_url)

        self.assertEqual(
            parsed_url.scheme,
            "http",
        )

        self.assertEqual(
            parsed_url.netloc,
            "localhost:5173",
        )

        self.assertEqual(
            parsed_url.path,
            f"/interview/{session.id}/",
        )

        # Extract invitation token.
        query_params = parse_qs(parsed_url.query)

        token = query_params["invitation_token"][0]

        # Validate the signed token.
        payload = validate_interview_invitation_token(token)

        self.assertEqual(
            payload["session_id"],
            session.id,
        )

        self.assertEqual(
            payload["application_id"],
            self.application.id,
        )

        self.assertEqual(
            payload["candidate_user_id"],
            self.candidate_user.id,
        )

        # Verify no duplicate interview session exists.
        self.assertEqual(
            AIInterviewSession.objects.filter(
                application=self.application
            ).count(),
            1,
        )

