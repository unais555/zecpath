
import json
import logging

from apps.jobs.services.gemini_client import client, MODEL_NAME
from apps.jobs.models import QuestionCategory

logger = logging.getLogger(__name__)


class AIQuestionGenerator:

    FIXED_QUESTIONS = [
        {
            "category": QuestionCategory.INTRODUCTION,
            "question_text": (
                "Could you please introduce yourself and briefly "
                "describe your professional background?"
            ),
        },
        {
            "category": QuestionCategory.AVAILABILITY,
            "question_text": (
                "When would you be available to join if selected?"
            ),
        },
        {
            "category": QuestionCategory.SALARY,
            "question_text": (
                "What are your current or expected salary expectations?"
            ),
        },
    ]

    @classmethod
    def generate_questions(cls, application):

        candidate = application.candidate
        job = application.job

        # Candidate information
        candidate_skills = [
            skill.strip()
            for skill in (candidate.skills or "").split(",")
            if skill.strip()
        ]

        candidate_experience = candidate.experience or 0
        candidate_education = candidate.education or ""

        # Resume information
        resume_data = candidate.structured_resume_data or {}

        # Job information
        job_skills = [
            skill.strip()
            for skill in (job.skills or "").split(",")
            if skill.strip()
        ]

        candidate_context = {
            "skills": candidate_skills,
            "experience_years": candidate_experience,
            "education": candidate_education,
            "resume_information": resume_data,
        }

        job_context = {
            "title": job.title,
            "description": job.description,
            "required_skills": job_skills,
            "required_experience_years": job.experience,
        }

        prompt = f"""
You are an experienced technical interviewer.

Generate personalized interview questions using the candidate
profile and job requirements below.

CANDIDATE PROFILE:
{json.dumps(candidate_context, default=str)}

JOB REQUIREMENTS:
{json.dumps(job_context, default=str)}

REQUIREMENTS:

1. Generate ONE experience-related question.
2. Generate THREE technical questions.
3. Technical questions must be based on the candidate's actual
   skills and the job's required skills.
4. Prioritize skills relevant to the job.
5. Do not assume the candidate knows a skill that is not
   mentioned in their profile.
6. If a required job skill is missing from the candidate profile,
   ask about their exposure or willingness to work with it.
7. Avoid generic questions unrelated to the profile.
8. Do not generate introduction, availability or salary questions.
9. Questions must be conversational and suitable for a voice call.
10. Do not include answers or explanations.

Return strictly valid JSON in this format:

{{
    "experience_questions": [
        "Question here"
    ],
    "technical_questions": [
        "Question here",
        "Question here",
        "Question here"
    ]
}}
"""

        try:

            response = client.models.generate_content(
                model=MODEL_NAME,
                contents=prompt,
                config={
                    "response_mime_type": "application/json",
                    "temperature": 0.3,
                    "max_output_tokens": 800,
                },
            )

            if not response.text:
                raise ValueError("Gemini returned an empty response.")

            result = json.loads(response.text)

            experience_questions = result.get(
                "experience_questions", []
            )

            technical_questions = result.get(
                "technical_questions", []
            )

            if not isinstance(experience_questions, list):
                raise ValueError(
                    "Invalid experience_questions format."
                )

            if not isinstance(technical_questions, list):
                raise ValueError(
                    "Invalid technical_questions format."
                )

            questions = []

            for question in experience_questions[:1]:

                if isinstance(question, str) and question.strip():

                    questions.append({
                        "category": QuestionCategory.EXPERIENCE,
                        "question_text": question.strip(),
                    })

            for question in technical_questions[:3]:

                if isinstance(question, str) and question.strip():

                    questions.append({
                        "category": QuestionCategory.SKILLS,
                        "question_text": question.strip(),
                    })

            if not questions:
                raise ValueError(
                    "Gemini did not generate any valid questions."
                )

            return questions

        except Exception:

            logger.exception(
                "Gemini question generation failed for application %s",
                application.id,
            )

            raise

    @classmethod
    def generate_complete_question_set(cls, application):

        dynamic_questions = cls.generate_questions(application)

        introduction = [
            cls.FIXED_QUESTIONS[0]
        ]

        ending_questions = cls.FIXED_QUESTIONS[1:]

        return (
            introduction
            + dynamic_questions
            + ending_questions
        )
