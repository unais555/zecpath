
from asgiref.sync import async_to_sync
from django.contrib.auth import get_user_model
from django.test import TransactionTestCase, override_settings

from apps.jobs.models import (
    EmployerProfile,
    CandidateProfile,
    Job,
    Application,
    AIInterviewSession,
)

from apps.jobs.middleware import get_user_from_invitation_token

from apps.jobs.services.interview_invitation_service import (
    generate_interview_invitation_token,
)

User = get_user_model()


class InterviewInvitationMiddlewareTests(TransactionTestCase):

    def setUp(self):

        # Create candidate user.
        self.candidate_user = User.objects.create(
            email="candidate_test@example.com",
            role=User.Role.CANDIDATE,
            is_active=True,
        )

        # Create candidate profile.
        self.candidate_profile, created = CandidateProfile.objects.get_or_create(
            user=self.candidate_user,
            defaults={
                "skills": "Python, Django, PostgreSQL",
                "experience": 2,
            },
        )
        # Create employer user.
        self.employer_user = User.objects.create(
            email="employer_test@example.com",
            role=User.Role.EMPLOYER,
            is_active=True,
        )

        # Create employer profile.
        self.employer_profile, created = EmployerProfile.objects.get_or_create(
            user=self.employer_user,
            defaults={
                "company_name": "Test Company",
            },
        )

        # Create job.
        self.job = Job.objects.create(
            employer=self.employer_profile,
            title="Python Django Developer",
            description="Test job description",
            skills="Python, Django",
            experience=2,
            location="Kochi",
            status=Job.JobStatus.OPEN,
        )

        # Create application.
        self.application = Application.objects.create(
            job=self.job,
            candidate=self.candidate_profile,
            status=Application.ApplicationStatus.SHORTLISTED,
            ats_score=85,
        )

        # Create interview session.
        self.session = AIInterviewSession.objects.create(
            application=self.application,
        )

        # Generate invitation token.
        self.token = generate_interview_invitation_token(
            self.session
        )

    def test_valid_invitation_token(self):

        authenticated_user = async_to_sync(
            get_user_from_invitation_token
        )(
            self.token,
            self.session.id,
        )

        self.assertIsNotNone(authenticated_user)

        self.assertEqual(
            authenticated_user.id,
            self.candidate_user.id,
        )

    def test_wrong_session_id(self):

        authenticated_user = async_to_sync(
            get_user_from_invitation_token
        )(
            self.token,
            self.session.id + 999,
        )

        self.assertIsNone(authenticated_user)

    def test_invalid_invitation_token(self):

        authenticated_user = async_to_sync(
            get_user_from_invitation_token
        )(
            "invalid-token",
            self.session.id,
        )

        self.assertIsNone(authenticated_user)

    @override_settings(
        AI_INTERVIEW_INVITATION_MAX_AGE=-1
    )
    def test_expired_invitation_token(self):

        authenticated_user = async_to_sync(
            get_user_from_invitation_token
        )(
            self.token,
            self.session.id,
        )

        self.assertIsNone(authenticated_user)

    def test_inactive_candidate_cannot_authenticate(self):

        self.candidate_user.is_active = False
        self.candidate_user.save(update_fields=["is_active"])

        authenticated_user = async_to_sync(
            get_user_from_invitation_token
        )(
            self.token,
            self.session.id,
        )

        self.assertIsNone(authenticated_user)
