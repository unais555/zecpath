import json
import os
import tempfile
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from apps.jobs.models import (
    AIAnswer,
    AIInterviewSession,
    AudioProcessingRequest,
    AIQuestion,
    Application,
    CandidateProfile,
    EmployerProfile,
    Job,
    NotificationLog,
    QuestionCategory,
)
from apps.jobs.services.ai_bridge_service import AIBridgeService
from apps.jobs.services.ai_flow_manager import AIFlowManager
from apps.jobs.services.ai_question_generator import AIQuestionGenerator
from apps.jobs.services.answer_scoring_engine import AnswerScoringEngine

User = get_user_model()


class BaseInterviewTestCase(TestCase):
    """Shared test fixtures for Candidate, Employer, Job, and Application."""

    @classmethod
    def setUpTestData(cls):
        cls.candidate_user = User.objects.create_user(
            email="candidate@example.com",
            password="StrongPassword123!",
            first_name="Aarav",
            last_name="Nair",
        )
        cls.employer_user = User.objects.create_user(
            email="hr@zecpath.example.com",
            password="StrongPassword123!",
            first_name="Hiring",
            last_name="Manager",
        )

        # Adjust fields below if your Candidate / Employer / Job models use different required fields
        cls.employer = EmployerProfile.objects.create(
            user=cls.employer_user,
            company_name="Zecpath Labs",
        )
        cls.candidate = CandidateProfile.objects.create(
            user=cls.candidate_user,
            skills="Python, Django, PostgreSQL, Celery, React",
            experience=2,
            education="B.Tech in Computer Science",
            structured_resume_data={
                "projects": ["AI Screening Platform", "Distributed Task Queue"],
            },
        )
        cls.job = Job.objects.create(
            employer=cls.employer,
            title="Backend Python Developer",
            description="Build scalable Django backend services and async workers.",
            location="Remote",
            skills="Python, Django, Redis, Celery, Docker",
            experience=2,
        )
        cls.application = Application.objects.create(
            candidate=cls.candidate,
            job=cls.job,
            status=Application.ApplicationStatus.APPLIED,
            applied_at=timezone.now(),
        )


class ShortlistingAutoTriggerTests(BaseInterviewTestCase):
    """Tests signal/workflow behavior when an Application transitions to SHORTLISTED."""

    @patch("apps.jobs.signals.send_async_email.delay")
    def test_creating_application_does_not_mark_shortlisted(self, mock_email_delay):
        new_job = Job.objects.create(
            employer=self.employer,
            title="Python Developer Intern",
            description="Develop Django applications.",
            location="Remote",
            skills="Python, Django",
            experience=0,
        )
        new_app = Application.objects.create(
            candidate=self.candidate,
            job=new_job,
            status=Application.ApplicationStatus.APPLIED,
            applied_at=timezone.now(),
        )
        self.assertEqual(new_app.status, Application.ApplicationStatus.APPLIED)
        self.assertEqual(NotificationLog.objects.filter(event_type="APPLIED").count(), 2)
        self.assertEqual(AIInterviewSession.objects.filter(application=new_app).count(), 0)
        mock_email_delay.assert_called()

    @patch("apps.jobs.signals.start_ai_screening_call_task.delay")
    @patch("apps.jobs.signals.send_async_email.delay")
    def test_shortlisting_application_triggers_email_and_screening_task_once(
        self,
        mock_email_delay,
        mock_screening_delay,
    ):
        with self.captureOnCommitCallbacks(execute=True):
            self.application.status = Application.ApplicationStatus.SHORTLISTED
            self.application.save(update_fields=["status"])

        # Saving a second time without changing status should not re-trigger
        with self.captureOnCommitCallbacks(execute=True):
            self.application.save(update_fields=["status"])

        self.assertEqual(mock_email_delay.call_count, 1)
        self.assertEqual(mock_screening_delay.call_count, 1)

    @patch("apps.jobs.signals.start_ai_screening_call_task.delay")
    @patch("apps.jobs.signals.send_async_email.delay")
    def test_rejecting_application_does_not_trigger_screening_task(
        self,
        mock_email_delay,
        mock_screening_delay,
    ):
        with self.captureOnCommitCallbacks(execute=True):
            self.application.status = Application.ApplicationStatus.REJECTED
            self.application.save(update_fields=["status"])

        self.assertEqual(mock_email_delay.call_count, 1)
        mock_screening_delay.assert_not_called()


class AIQuestionGeneratorTests(BaseInterviewTestCase):
    """Tests dynamic + fixed question generation via AIQuestionGenerator."""

    @patch("apps.jobs.services.ai_question_generator.client.models.generate_content")
    def test_generate_questions_parses_experience_and_technical_questions(self, mock_generate):
        mock_response = MagicMock()
        mock_response.text = json.dumps(
            {
                "experience_questions": [
                    "Walk me through a backend system you built with Django and Celery."
                ],
                "technical_questions": [
                    "How do you handle task retries and idempotency in Celery?",
                    "How do you optimize slow PostgreSQL queries in Django?",
                    "What is your experience with Docker and Redis?",
                ],
            }
        )
        mock_generate.return_value = mock_response

        questions = AIQuestionGenerator.generate_questions(self.application)

        self.assertEqual(len(questions), 4)
        self.assertEqual(questions[0]["category"], QuestionCategory.EXPERIENCE)
        self.assertTrue(all(q["category"] == QuestionCategory.SKILLS for q in questions[1:]))
        self.assertTrue(all(q["question_text"] for q in questions))

    @patch("apps.jobs.services.ai_question_generator.AIQuestionGenerator.generate_questions")
    def test_generate_complete_question_set_orders_intro_dynamic_and_ending(self, mock_gen_q):
        mock_gen_q.return_value = [
            {"category": QuestionCategory.EXPERIENCE, "question_text": "Exp Q1?"},
            {"category": QuestionCategory.SKILLS, "question_text": "Tech Q1?"},
            {"category": QuestionCategory.SKILLS, "question_text": "Tech Q2?"},
            {"category": QuestionCategory.SKILLS, "question_text": "Tech Q3?"},
        ]

        full_set = AIQuestionGenerator.generate_complete_question_set(self.application)

        # 1 intro + 4 dynamic + 2 ending fixed questions (availability, salary) = 7
        self.assertEqual(len(full_set), 7)
        self.assertEqual(full_set[0]["category"], QuestionCategory.INTRODUCTION)
        self.assertEqual(full_set[-2]["category"], QuestionCategory.AVAILABILITY)
        self.assertEqual(full_set[-1]["category"], QuestionCategory.SALARY)

    @patch("apps.jobs.services.ai_question_generator.client.models.generate_content")
    def test_generate_questions_raises_on_empty_response(self, mock_generate):
        mock_generate.return_value = MagicMock(text="")

        with self.assertRaises(ValueError):
            AIQuestionGenerator.generate_questions(self.application)


class CompleteInterviewWorkflowTests(BaseInterviewTestCase):
    """Tests AIFlowManager state transitions, scoring, and AIBridgeService audio pipeline."""

    def setUp(self):
        self.session = AIInterviewSession.objects.create(application=self.application)
        self.question_set = [
            {"category": QuestionCategory.INTRODUCTION, "question_text": "Tell me about yourself."},
            {"category": QuestionCategory.SKILLS, "question_text": "Explain Django ORM select_related."},
        ]
        AIQuestion.objects.bulk_create(
            [
                AIQuestion(
                    session=self.session,
                    question_text=item["question_text"],
                    category=item["category"],
                    order=idx,
                )
                for idx, item in enumerate(self.question_set, start=1)
            ]
        )

    def test_initialize_interview_creates_questions_once(self):
        fresh_session = AIInterviewSession.objects.create(application=self.application)
        sample_questions = [
            {
                "category": QuestionCategory.INTRODUCTION,
                "question_text": "Intro question?",
            },
            {
                "category": QuestionCategory.AVAILABILITY,
                "question_text": "When can you join?",
            },
        ]

        with patch.object(
            AIQuestionGenerator,
            "generate_complete_question_set",
            return_value=sample_questions,
        ) as mock_gen:
            flow = AIFlowManager(fresh_session.id)

            first_q = flow.initialize_interview()
            second_q = flow.initialize_interview()

        self.assertEqual(mock_gen.call_count, 1)
        self.assertEqual(first_q.question_text, "Intro question?")
        self.assertEqual(second_q.question_text, "Intro question?")
        self.assertEqual(fresh_session.questions.count(), 2)


    @patch.object(AnswerScoringEngine, "evaluate_and_score")
    @patch("apps.jobs.services.ai_flow_manager.generate_content_with_retry")
    def test_incomplete_then_complete_answer_flow_and_session_completion(
        self,
        mock_gemini_retry,
        mock_score,
    ):
        mock_score.side_effect = lambda ans: ans

        # Turn 1 on Q1: incomplete -> follow-up
        mock_gemini_retry.return_value = MagicMock(
            text=json.dumps(
                {
                    "is_complete": False,
                    "follow_up_question": "Can you share your recent role briefly?",
                }
            )
        )

        flow = AIFlowManager(self.session.id)
        reply_1, complete_1 = flow.process_candidate_answer("I am Aarav.")

        self.assertFalse(complete_1)
        self.assertEqual(reply_1, "Can you share your recent role briefly?")
        self.session.refresh_from_db()
        self.assertTrue(self.session.awaiting_follow_up)
        self.assertEqual(self.session.current_question_index, 0)

        # Turn 2 on Q1: complete -> saves combined AIAnswer, scores, moves to Q2
        mock_gemini_retry.return_value = MagicMock(
            text=json.dumps({"is_complete": True, "follow_up_question": ""})
        )
        reply_2, complete_2 = flow.process_candidate_answer("I worked as a Django backend intern.")

        self.assertFalse(complete_2)
        self.assertEqual(reply_2, "Explain Django ORM select_related.")
        self.session.refresh_from_db()
        self.assertEqual(self.session.current_question_index, 1)
        self.assertFalse(self.session.awaiting_follow_up)

        q1 = self.session.questions.order_by("order").first()
        saved_answer = AIAnswer.objects.get(question=q1)
        self.assertIn("I am Aarav.", saved_answer.answer_text)
        self.assertIn("Django backend intern", saved_answer.answer_text)
        mock_score.assert_called_once_with(saved_answer)

        # Turn 3 on Q2: complete -> finishes entire interview session
        reply_3, complete_3 = flow.process_candidate_answer(
            "select_related uses SQL JOINs to fetch foreign key objects in one query."
        )

        self.assertTrue(complete_3)
        self.assertIn("Thank you", reply_3)
        self.session.refresh_from_db()
        self.assertTrue(self.session.is_completed)
        self.assertIsNotNone(self.session.ended_at)

    @patch("apps.jobs.services.answer_scoring_engine.client.models.generate_content")
    def test_answer_scoring_engine_updates_scores_and_feedback(self, mock_generate):
        question = self.session.questions.order_by("order").first()
        answer = AIAnswer.objects.create(
            question=question,
            answer_text="I built Django REST APIs and Celery tasks for two years.",
        )

        mock_generate.return_value = MagicMock(
            text=json.dumps(
                {
                    "relevance": 90,
                    "completeness": 80,
                    "feedback": "Clear summary with relevant backend stack details.",
                }
            )
        )

        # Ensure calculate_normalized_score exists on AIAnswer or mock if needed
        if not hasattr(answer, "calculate_normalized_score"):
            answer.calculate_normalized_score = lambda: setattr(
                answer, "final_score", Decimal("85.00")
            )

        scored = AnswerScoringEngine.evaluate_and_score(answer)

        self.assertEqual(scored.relevance_score, Decimal("90.0"))
        self.assertEqual(scored.completeness_score, Decimal("80.0"))
        self.assertEqual(scored.feedback, "Clear summary with relevant backend stack details.")

    
    def test_ai_bridge_service_process_audio_end_to_end(self):
        mock_whisper = MagicMock()
        mock_whisper.transcribe.return_value = (
            "I have experience with Python and Django."
        )

        mock_kokoro = MagicMock()

        def fake_generate_speech(text, output_path, voice="af_heart"):
            with open(output_path, "wb") as audio_file:
                audio_file.write(b"RIFF____WAVEfmt ")
            return output_path

        mock_kokoro.generate_speech.side_effect = fake_generate_speech

        with tempfile.TemporaryDirectory() as tmpdir:
            input_audio = os.path.join(tmpdir, "candidate.wav")
            output_audio = os.path.join(tmpdir, "reply.wav")

            with open(input_audio, "wb") as audio_file:
                audio_file.write(b"fake-audio-bytes")

            with (
                patch(
                    "apps.jobs.services.ai_bridge_service.get_whisper_service",
                    return_value=mock_whisper,
                ),
                patch(
                    "apps.jobs.services.ai_bridge_service.get_kokoro_service",
                    return_value=mock_kokoro,
                ),
                patch.object(
                    AIFlowManager,
                    "process_candidate_answer",
                    return_value=(
                        "How do you optimize database queries?",
                        False,
                    ),
                ) as mock_process_answer,
            ):
                bridge = AIBridgeService(session_id=self.session.id)

                result = bridge.process_audio(input_audio, output_audio)

            self.assertEqual(
                result["transcript"],
                "I have experience with Python and Django.",
            )
            self.assertEqual(
                result["response_text"],
                "How do you optimize database queries?",
            )
            self.assertEqual(result["audio_path"], output_audio)
            self.assertFalse(result["is_complete"])
            self.assertTrue(os.path.exists(output_audio))

            mock_whisper.transcribe.assert_called_once_with(input_audio)
            mock_process_answer.assert_called_once_with(
                "I have experience with Python and Django."
            )
            mock_kokoro.generate_speech.assert_called_once_with(
                text="How do you optimize database queries?",
                output_path=output_audio,
                voice="af_heart",
            )
