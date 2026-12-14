
import json
import logging

from django.db import transaction
from django.utils import timezone

from apps.jobs.models import (
    AIInterviewSession,
    AIQuestion,
    AIAnswer,
)

from apps.jobs.services.gemini_client import generate_content_with_retry
from apps.jobs.services.ai_question_generator import AIQuestionGenerator
from apps.jobs.services.answer_scoring_engine import AnswerScoringEngine


logger = logging.getLogger(__name__)


class AIFlowManager:

    def __init__(self, session_id):
        self.session_id = session_id

        self.session = AIInterviewSession.objects.select_related(
            "application",
            "application__job",
            "application__candidate",
        ).get(id=session_id)

        self.application = self.session.application

    # --------------------------------------------------
    # 1. INITIALIZE INTERVIEW
    # --------------------------------------------------

    def initialize_interview(self):

        if self.session.is_completed:
            return None

        if not self.session.questions.exists():

            question_data = (
                AIQuestionGenerator.generate_complete_question_set(
                    self.application
                )
            )

            question_objects = [
                AIQuestion(
                    session=self.session,
                    question_text=item["question_text"],
                    category=item["category"],
                    order=index,
                )
                for index, item in enumerate(question_data, start=1)
            ]

            AIQuestion.objects.bulk_create(question_objects)

        self.session.refresh_from_db()

        return self.get_current_question()

    # --------------------------------------------------
    # 2. GET CURRENT QUESTION
    # --------------------------------------------------

    def get_current_question(self):

        questions = list(
            self.session.questions.order_by("order")
        )

        index = self.session.current_question_index

        if index >= len(questions):
            return None

        return questions[index]

    # --------------------------------------------------
    # 3. PROCESS CANDIDATE ANSWER
    # --------------------------------------------------

    def process_candidate_answer(self, candidate_text):

        candidate_text = candidate_text.strip()

        if not candidate_text:
            return (
                "I couldn't hear your answer clearly. "
                "Could you please repeat that?",
                False,
            )

        with transaction.atomic():

            self.session = (
                AIInterviewSession.objects
                .select_for_update()
                .get(id=self.session_id)
            )

            if self.session.is_completed:
                return (
                    "The interview is already complete.",
                    True,
                )

            questions = list(
                self.session.questions.order_by("order")
            )

            index = self.session.current_question_index

            if index >= len(questions):

                self._complete_interview()

                return (
                    "Thank you for your time. "
                    "Our team will get back to you shortly.",
                    True,
                )

            current_question = questions[index]

            if self.session.pending_question_id != current_question.id:

                self.session.pending_question = current_question
                self.session.pending_answer_text = ""

            previous_answer = (
                self.session.pending_answer_text.strip()
            )

            if previous_answer:
                combined_answer = (
                    previous_answer + "\n" + candidate_text
                )
            else:
                combined_answer = candidate_text

            evaluation = self._evaluate_completeness(
                question=current_question,
                candidate_answer=combined_answer,
            )

            # --------------------------------------------------
            # ANSWER IS INCOMPLETE
            # --------------------------------------------------

            if not evaluation["is_complete"]:

                follow_up = evaluation["follow_up_question"]

                self.session.pending_answer_text = combined_answer
                self.session.awaiting_follow_up = True

                self.session.save(
                    update_fields=[
                        "pending_question",
                        "pending_answer_text",
                        "awaiting_follow_up",
                    ]
                )

                return follow_up, False

            # --------------------------------------------------
            # ANSWER IS COMPLETE
            # --------------------------------------------------

            answer, created = AIAnswer.objects.get_or_create(
                question=current_question,
                defaults={
                    "answer_text": combined_answer,
                },
            )

            if not created:

                logger.warning(
                    "Answer already exists for AIQuestion %s",
                    current_question.id,
                )

            else:

                AnswerScoringEngine.evaluate_and_score(answer)

            # Clear temporary answer data.
            self.session.pending_question = None
            self.session.pending_answer_text = ""
            self.session.awaiting_follow_up = False

            # Move to the next question.
            self.session.current_question_index += 1

            self.session.save(
                update_fields=[
                    "pending_question",
                    "pending_answer_text",
                    "awaiting_follow_up",
                    "current_question_index",
                ]
            )

            # Check whether all questions have been answered.
            if self.session.current_question_index >= len(questions):

                self._complete_interview()

                return (
                    "Thank you so much for your time. "
                    "We have all the information we need. "
                    "Our team will get back to you shortly.",
                    True,
                )

            next_question = questions[
                self.session.current_question_index
            ]

            return next_question.question_text, False

    # --------------------------------------------------
    # 4. EVALUATE ANSWER COMPLETENESS USING GEMINI
    # --------------------------------------------------

    def _evaluate_completeness(self, question, candidate_answer):

        prompt = f"""
You are an AI interviewer conducting a job screening interview.

Evaluate whether the candidate has provided a sufficiently complete
answer to the interview question.

Interview question:
{question.question_text}

Question category:
{question.category}

Candidate answer:
{candidate_answer}

Rules:
1. Consider the question category when evaluating the answer.
2. Do not demand unnecessary details.
3. Accept short answers when they adequately answer the question.
4. If the answer is incomplete, ask ONE relevant follow-up question.
5. Do not ask the original question again.
6. Do not assume skills or experience the candidate has not mentioned.
7. If the candidate says they do not know, accept that as an answer
   rather than repeatedly pressuring them.

Return valid JSON with exactly these keys:

{{
    "is_complete": true,
    "follow_up_question": ""
}}

If incomplete, use false and provide one follow-up question.
If complete, use true and an empty follow_up_question.
"""

        try:

            response = generate_content_with_retry(
                contents=prompt,
                config={
                    "response_mime_type": "application/json",
                    "temperature": 0.2,
                    "max_output_tokens": 200,
                },
            )

            if not response.text:
                raise ValueError(
                    "Gemini returned an empty completeness response."
                )

            result = json.loads(response.text)

            is_complete = result.get("is_complete")

            if not isinstance(is_complete, bool):
                raise ValueError(
                    "Invalid completeness response from Gemini."
                )

            follow_up = result.get("follow_up_question", "")

            if not isinstance(follow_up, str):
                raise ValueError(
                    "Invalid follow-up question from Gemini."
                )

            if not is_complete and not follow_up.strip():
                raise ValueError(
                    "Gemini did not provide a follow-up question."
                )

            return {
                "is_complete": is_complete,
                "follow_up_question": follow_up.strip(),
            }

        except Exception:

            logger.exception(
                "Gemini completeness evaluation failed for "
                "AIQuestion %s",
                question.id,
            )

            raise

    # --------------------------------------------------
    # 5. COMPLETE INTERVIEW
    # --------------------------------------------------

    def _complete_interview(self):

        self.session.is_completed = True
        self.session.ended_at = timezone.now()

        self.session.pending_question = None
        self.session.pending_answer_text = ""
        self.session.awaiting_follow_up = False

        self.session.save(
            update_fields=[
                "is_completed",
                "ended_at",
                "pending_question",
                "pending_answer_text",
                "awaiting_follow_up",
            ]
        )
