from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from asgiref.sync import async_to_sync
from channels.testing import WebsocketCommunicator
from django.contrib.auth import get_user_model
from django.test import TransactionTestCase

from apps.jobs.models import (
    EmployerProfile,
    CandidateProfile,
    Job,
    Application,
    AIInterviewSession,
)
from apps.jobs.consumers import CandidateInterviewConsumer
from apps.jobs.services.interview_invitation_service import (
    generate_interview_invitation_token,
)
from zecpath.asgi import application as asgi_application


User = get_user_model()


class CandidateInterviewWebSocketTests(TransactionTestCase):

    def setUp(self):

        # Prevent Celery tasks from connecting to Redis during tests.
        self.email_patcher = patch(
            "apps.jobs.signals.send_async_email.delay"
        )
        self.email_patcher.start()
        self.addCleanup(self.email_patcher.stop)


        # Create candidate user.
        self.candidate_user = User.objects.create(
            email="websocket_candidate@example.com",
            role=User.Role.CANDIDATE,
            is_active=True,
        )

        self.candidate_profile, created = (
            CandidateProfile.objects.get_or_create(
                user=self.candidate_user,
                defaults={
                    "skills": "Python, Django, PostgreSQL",
                    "experience": 2,
                },
            )
        )

        # Create another candidate.
        self.other_candidate_user = User.objects.create(
            email="other_candidate@example.com",
            role=User.Role.CANDIDATE,
            is_active=True,
        )

        self.other_candidate_profile, created = (
            CandidateProfile.objects.get_or_create(
                user=self.other_candidate_user,
                defaults={
                    "skills": "JavaScript, React",
                    "experience": 1,
                },
            )
        )

        # Create employer.
        self.employer_user = User.objects.create(
            email="websocket_employer@example.com",
            role=User.Role.EMPLOYER,
            is_active=True,
        )

        self.employer_profile, created = (
            EmployerProfile.objects.get_or_create(
                user=self.employer_user,
                defaults={
                    "company_name": "WebSocket Test Company",
                },
            )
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

        # Create first candidate application.
        self.application = Application.objects.create(
            job=self.job,
            candidate=self.candidate_profile,
            status=Application.ApplicationStatus.SHORTLISTED,
            ats_score=85,
        )

        # Create first interview session.
        self.session = AIInterviewSession.objects.create(
            application=self.application,
        )

        # Generate valid invitation token.
        self.token = generate_interview_invitation_token(
            self.session
        )

        # Create second candidate application.
        self.other_application = Application.objects.create(
            job=self.job,
            candidate=self.other_candidate_profile,
            status=Application.ApplicationStatus.SHORTLISTED,
            ats_score=85,
        )

        # Create second interview session.
        self.other_session = AIInterviewSession.objects.create(
            application=self.other_application,
        )

    def test_valid_invitation_connects_successfully(self):

        with patch.object(
            CandidateInterviewConsumer,
            "initialize_interview",
            new_callable=AsyncMock,
            return_value="Tell me about yourself.",
        ):

            connected, response = async_to_sync(
                self.connect_with_invitation
            )(
                self.session.id,
                self.token,
            )

        self.assertTrue(connected)

        self.assertEqual(
            response["event"],
            "interview_started",
        )

        self.assertEqual(
            response["question"],
            "Tell me about yourself.",
        )

    def test_interview_initialization_sends_first_question(self):

        expected_question = "Tell me about yourself."

        mock_question = SimpleNamespace(
            question_text=expected_question,
        )

        with patch(
            "apps.jobs.services.ai_flow_manager.AIFlowManager.initialize_interview",
            return_value=mock_question,
        ) as initialize_mock:

            connected, response = async_to_sync(
                self.connect_with_invitation
            )(
                self.session.id,
                self.token,
            )

        # Verify WebSocket connection.
        self.assertTrue(connected)

        # Verify the first interview question was sent.
        self.assertEqual(
            response["event"],
            "interview_started",
        )

        self.assertEqual(
            response["question"],
            expected_question,
        )

        # Verify AIFlowManager initialization was triggered.
        initialize_mock.assert_called_once()
    
    def test_invalid_invitation_is_rejected(self):

        connected, close_code = async_to_sync(
            self.connect_without_interview_initialization
        )(
            self.session.id,
            "invalid-token",
        )

        self.assertFalse(connected)
        self.assertEqual(close_code, 4001)

    def test_candidate_cannot_access_another_candidate_session(self):

        # Token belongs to the first candidate.
        # Attempting to use it with the second candidate's session
        # must be rejected.
        connected, close_code = async_to_sync(
            self.connect_without_interview_initialization
        )(
            self.other_session.id,
            self.token,
        )

        self.assertFalse(connected)
        self.assertEqual(close_code, 4001)

    async def connect_with_invitation(self, session_id, token):

        url = (
            f"/ws/interview/{session_id}/"
            f"?invitation_token={token}"
        )

        communicator = WebsocketCommunicator(
            asgi_application,
            url,
        )

        connected, response = await communicator.connect()

        if connected:
            response = await communicator.receive_json_from()
            await communicator.disconnect()

        return connected, response

    async def connect_without_interview_initialization(
        self,
        session_id,
        token,
    ):

        url = (
            f"/ws/interview/{session_id}/"
            f"?invitation_token={token}"
        )

        communicator = WebsocketCommunicator(
            asgi_application,
            url,
        )

        connected, response = await communicator.connect()

        if connected:
            await communicator.disconnect()

        return connected, response



    def test_audio_upload_returns_ai_response(self):

        audio_bytes = b"fake-browser-audio-data"

        mock_result = {
            "transcript": "I have two years of Python experience.",
            "response_text": "Can you describe a project you developed?",
            "audio_path": (
                "media/ai_interviews/output/"
                "session_1_test.wav"
            ),
            "is_complete": False,
        }

        with patch.object(
            CandidateInterviewConsumer,
            "initialize_interview",
            new_callable=AsyncMock,
            return_value="Tell me about yourself.",
        ), patch.object(
            CandidateInterviewConsumer,
            "process_audio_sync",
            return_value=mock_result,
        ) as process_mock, patch(
            "apps.jobs.consumers.BrowserAudioService.get_output_path",
            return_value="media/ai_interviews/output/session_1_test.wav",
        ):

            connected, response = async_to_sync(
                self.send_audio_through_websocket
            )(
                self.session.id,
                self.token,
                audio_bytes,
            )

        self.assertTrue(connected)

        self.assertEqual(
            response["event"],
            "ai_response",
        )

        self.assertEqual(
            response["transcript"],
            mock_result["transcript"],
        )

        self.assertEqual(
            response["response_text"],
            mock_result["response_text"],
        )

        self.assertFalse(response["is_complete"])

        self.assertEqual(
            response["audio_filename"],
            "session_1_test.wav",
        )

        process_mock.assert_called_once()


    def test_end_audio_without_audio_returns_error(self):
        with patch.object(
            CandidateInterviewConsumer,
            "initialize_interview",
            new_callable=AsyncMock,
            return_value="Tell me about yourself.",
        ):
            connected, response = async_to_sync(
                self.send_empty_audio_recording
            )(
                self.session.id,
                self.token,
            )

        self.assertTrue(connected)

        self.assertEqual(
            response["event"],
            "error",
        )

        self.assertEqual(
            response["message"],
            "No audio received.",
        )

    def test_audio_larger_than_limit_is_rejected(self):

        oversized_audio = b"x" * (10 * 1024 * 1024 + 1)

        connected, response = async_to_sync(
            self.send_oversized_audio
        )(
            self.session.id,
            self.token,
            oversized_audio,
        )

        self.assertTrue(connected)

        self.assertEqual(
            response["event"],
            "error",
        )

        self.assertEqual(
            response["message"],
            "Audio exceeds the maximum allowed size of 10 MB.",
        )


    def test_invalid_json_message_returns_error(self):

        connected, response = async_to_sync(
            self.send_invalid_json
        )(
            self.session.id,
            self.token,
        )

        self.assertTrue(connected)

        self.assertEqual(
            response["event"],
            "error",
        )

        self.assertEqual(
            response["message"],
            "Invalid JSON message.",
        )

    def test_audio_without_start_recording_is_rejected(self):

        with patch.object(
            CandidateInterviewConsumer,
            "initialize_interview",
            new_callable=AsyncMock,
            return_value="Tell me about yourself.",
        ):

            connected, response = async_to_sync(
                self.send_audio_without_start
            )(
                self.session.id,
                self.token,
            )

        self.assertTrue(connected)

        self.assertEqual(
            response["event"],
            "error",
        )

        self.assertEqual(
            response["message"],
            "Please start audio recording before sending audio.",
        )

    async def send_audio_through_websocket(
        self,
        session_id,
        token,
        audio_bytes,
    ):

        url = (
            f"/ws/interview/{session_id}/"
            f"?invitation_token={token}"
        )

        communicator = WebsocketCommunicator(
            asgi_application,
            url,
        )

        connected, response = await communicator.connect()

        if not connected:
            return connected, response

        # Receive initial interview question.
        await communicator.receive_json_from()

        # Start audio recording.
        await communicator.send_json_to({
            "event": "start_audio",
        })

        recording_response = await communicator.receive_json_from()

        # Send binary audio.
        await communicator.send_to(bytes_data=audio_bytes)

        # End audio recording.
        await communicator.send_json_to({
            "event": "end_audio",
        })

        # Receive processing_started.
        await communicator.receive_json_from()

        # Receive AI response.
        response = await communicator.receive_json_from()

        await communicator.disconnect()

        return connected, response



    async def send_invalid_audio_event(
        self,
        session_id,
        token,
        event,
    ):

        url = (
            f"/ws/interview/{session_id}/"
            f"?invitation_token={token}"
        )

        communicator = WebsocketCommunicator(
            asgi_application,
            url,
        )

        with patch.object(
            CandidateInterviewConsumer,
            "initialize_interview",
            new_callable=AsyncMock,
            return_value="Tell me about yourself.",
        ):

            connected, response = await communicator.connect()

            if not connected:
                return connected, response

            await communicator.receive_json_from()

        await communicator.send_json_to({
            "event": event,
        })

        response = await communicator.receive_json_from()

        await communicator.disconnect()

        return connected, response


    async def send_oversized_audio(
        self,
        session_id,
        token,
        audio_bytes,
    ):

        url = (
            f"/ws/interview/{session_id}/"
            f"?invitation_token={token}"
        )

        communicator = WebsocketCommunicator(
            asgi_application,
            url,
        )

        with patch.object(
            CandidateInterviewConsumer,
            "initialize_interview",
            new_callable=AsyncMock,
            return_value="Tell me about yourself.",
        ):

            connected, response = await communicator.connect()

            if not connected:
                return connected, response

            await communicator.receive_json_from()

        await communicator.send_json_to({
            "event": "start_audio",
        })

        await communicator.receive_json_from()

        await communicator.send_to(bytes_data=audio_bytes)

        response = await communicator.receive_json_from()

        await communicator.disconnect()

        return connected, response


    async def send_invalid_json(
        self,
        session_id,
        token,
    ):

        url = (
            f"/ws/interview/{session_id}/"
            f"?invitation_token={token}"
        )

        communicator = WebsocketCommunicator(
            asgi_application,
            url,
        )

        with patch.object(
            CandidateInterviewConsumer,
            "initialize_interview",
            new_callable=AsyncMock,
            return_value="Tell me about yourself.",
        ):

            connected, response = await communicator.connect()

            if not connected:
                return connected, response

            await communicator.receive_json_from()

        await communicator.send_to(text_data="{invalid-json")

        response = await communicator.receive_json_from()

        await communicator.disconnect()

        return connected, response


    async def send_audio_without_start(self, session_id, token):

        url = (
            f"/ws/interview/{session_id}/"
            f"?invitation_token={token}"
        )

        communicator = WebsocketCommunicator(
            asgi_application,
            url,
        )

        connected, response = await communicator.connect()

        if not connected:
            return connected, response

        await communicator.receive_json_from()

        # Send audio without starting recording.
        await communicator.send_to(
            bytes_data=b"test audio data"
        )

        response = await communicator.receive_json_from()

        await communicator.disconnect()

        return connected, response



    async def send_end_audio_without_audio(self, session_id, token):
        url = (
            f"/ws/interview/{session_id}/"
            f"?invitation_token={token}"
        )

        communicator = WebsocketCommunicator(asgi_application, url)

        connected, response = await communicator.connect()

        if not connected:
            return connected, response

        await communicator.receive_json_from()

        await communicator.send_json_to({
            "event": "start_audio",
        })

        await communicator.receive_json_from()

        await communicator.send_json_to({
            "event": "end_audio",
        })

        response = await communicator.receive_json_from()

        await communicator.disconnect()

        return connected, response


    async def send_empty_audio_recording(self, session_id, token):
        url = (
            f"/ws/interview/{session_id}/"
            f"?invitation_token={token}"
        )

        communicator = WebsocketCommunicator(asgi_application, url)

        connected, response = await communicator.connect()

        if not connected:
            return connected, response

        await communicator.receive_json_from()

        await communicator.send_json_to({
            "event": "start_audio",
        })

        await communicator.receive_json_from()

        await communicator.send_json_to({
            "event": "end_audio",
        })

        response = await communicator.receive_json_from()

        await communicator.disconnect()

        return connected, response


    def test_start_audio_twice_is_rejected(self):
        with patch.object(
            CandidateInterviewConsumer,
            "initialize_interview",
            new_callable=AsyncMock,
            return_value="Tell me about yourself.",
        ):
            connected, response = async_to_sync(
                self.send_start_audio_twice
            )(
                self.session.id,
                self.token,
            )

        self.assertTrue(connected)

        self.assertEqual(
            response["event"],
            "error",
        )

        self.assertEqual(
            response["message"],
            "Audio recording is already in progress.",
        )

    async def send_start_audio_twice(self, session_id, token):
        url = (
            f"/ws/interview/{session_id}/"
            f"?invitation_token={token}"
        )

        communicator = WebsocketCommunicator(asgi_application, url)

        connected, response = await communicator.connect()

        if not connected:
            return connected, response

        await communicator.receive_json_from()

        await communicator.send_json_to({
            "event": "start_audio",
        })

        await communicator.receive_json_from()

        await communicator.send_json_to({
            "event": "start_audio",
        })

        response = await communicator.receive_json_from()

        await communicator.disconnect()

        return connected, response