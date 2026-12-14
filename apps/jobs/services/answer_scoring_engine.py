
import json
import logging
from decimal import Decimal

from apps.jobs.services.gemini_client import client, MODEL_NAME

logger = logging.getLogger(__name__)


class AnswerScoringEngine:

    @classmethod
    def evaluate_and_score(cls, answer_instance):

        question_text = answer_instance.question.question_text
        candidate_text = answer_instance.answer_text

        prompt = f"""
You are an experienced technical interviewer.

Evaluate the candidate's answer based on the question.

Question:
{question_text}

Candidate's Answer:
{candidate_text}

Evaluate these two criteria:

1. Relevance: How relevant and accurate is the answer?
2. Completeness: How well does the answer cover the important points?

Scoring rules:
- Relevance: 0 to 100
- Completeness: 0 to 100
- Give fair scores based on the actual answer.
- Do not assume information that the candidate did not provide.
- Feedback must be one short, constructive sentence.

Return ONLY valid JSON in this format:

{{
    "relevance": 85,
    "completeness": 75,
    "feedback": "The answer is relevant but could include more practical examples."
}}
"""

        try:
            response = client.models.generate_content(
                model=MODEL_NAME,
                contents=prompt,
                config={
                    "response_mime_type": "application/json",
                    "temperature": 0.2,
                    "max_output_tokens": 200,
                },
            )

            if not response.text:
                raise ValueError("Gemini returned an empty scoring response.")

            result = json.loads(response.text)

            relevance = float(result["relevance"])
            completeness = float(result["completeness"])
            feedback = str(result["feedback"])

            if not 0 <= relevance <= 100:
                raise ValueError("Relevance score must be between 0 and 100.")

            if not 0 <= completeness <= 100:
                raise ValueError("Completeness score must be between 0 and 100.")

            answer_instance.relevance_score = Decimal(str(relevance))
            answer_instance.completeness_score = Decimal(str(completeness))
            answer_instance.feedback = feedback

            answer_instance.calculate_normalized_score()

            answer_instance.save(
                update_fields=[
                    "relevance_score",
                    "completeness_score",
                    "final_score",
                    "feedback",
                ]
            )

            return answer_instance

        except Exception:
            logger.exception(
                "Gemini answer evaluation failed for AIAnswer %s",
                answer_instance.id,
            )
            raise
