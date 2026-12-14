
import json
import logging

from apps.jobs.models import (
    AIAnswer,
    Application,
    AuditLog,
    CandidateReport,
)

from apps.jobs.services.gemini_client import client, MODEL_NAME


logger = logging.getLogger("zecpath.ai")
error_logger = logging.getLogger("django")


class CandidateReportService:

    @staticmethod
    def generate_report(application_id, requested_by_user):

        logger.info(
            "Initiating AI report generation for Application ID: %s",
            application_id,
        )

        application = Application.objects.get(id=application_id)

        # 1. Return existing report if already generated.
        if hasattr(application, "report"):
            return application.report

        # 2. Gather application data.
        ats_score = getattr(application, "ats_score", 0) or 0

        if not hasattr(application, "interview_session"):
            raise ValueError(
                "Cannot generate report: No interview session found."
            )

        answers = AIAnswer.objects.filter(
            question__session=application.interview_session
        ).select_related("question")

        if not answers.exists():
            raise ValueError(
                "Cannot generate report: Interview transcript is empty."
            )

        try:

            # 3. Calculate average interview score.
            scored_answers = [
                answer for answer in answers
                if answer.final_score is not None
            ]

            if not scored_answers:
                raise ValueError(
                    "Cannot generate report: No scored answers available."
                )

            interview_score = (
                sum(float(answer.final_score) for answer in scored_answers)
                / len(scored_answers)
            )

            # 4. Combine interview answers for AI context.
            transcript_text = "\n".join(
                [
                    f"Q: {answer.question.question_text}\n"
                    f"A: {answer.answer_text}"
                    for answer in answers
                ]
            )

            # 5. Calculate overall score.
            overall_score = (
                (float(ats_score) * 0.3)
                + (float(interview_score) * 0.7)
            )

            # 6. Generate report insights using Gemini.
            prompt = f"""
You are an expert technical recruiter evaluating a candidate
for the {application.job.title} role.

Resume ATS Score: {ats_score}/100
AI Interview Score: {interview_score}/100

Interview Transcript:
{transcript_text}

Generate a fair and evidence-based candidate evaluation.

Return valid JSON with exactly these keys:

{{
    "summary": "A 3-sentence executive summary of the candidate's fit.",
    "strengths": [
        "Specific technical or soft-skill strength",
        "Specific technical or soft-skill strength",
        "Specific technical or soft-skill strength"
    ],
    "risks": [
        "Potential risk, weakness, or area for concern"
    ]
}}

Rules:
- Generate exactly 3 strengths.
- Generate 1 or 2 risks.
- Base the evaluation on the supplied scores and transcript.
- Do not invent experience, qualifications, or skills.
- Use professional and objective language.
"""

            response = client.models.generate_content(
                model=MODEL_NAME,
                contents=prompt,
                config={
                    "response_mime_type": "application/json",
                    "temperature": 0.3,
                    "max_output_tokens": 600,
                },
            )

            if not response.text:
                raise ValueError(
                    "Gemini returned an empty report response."
                )

            insights = json.loads(response.text)

            # 7. Validate Gemini output.
            summary = insights.get("summary")
            strengths = insights.get("strengths")
            risks = insights.get("risks")

            if not isinstance(summary, str) or not summary.strip():
                raise ValueError("Invalid report summary.")

            if (
                not isinstance(strengths, list)
                or len(strengths) != 3
                or not all(
                    isinstance(item, str) and item.strip()
                    for item in strengths
                )
            ):
                raise ValueError("Invalid report strengths.")

            if (
                not isinstance(risks, list)
                or not 1 <= len(risks) <= 2
                or not all(
                    isinstance(item, str) and item.strip()
                    for item in risks
                )
            ):
                raise ValueError("Invalid report risks.")

            # 8. Save report.
            report = CandidateReport.objects.create(
                application=application,
                overall_score=round(overall_score, 2),
                summary=summary.strip(),
                strengths=strengths,
                risks=risks,
            )

            # 9. Create audit log.
            AuditLog.objects.create(
                user=requested_by_user,
                action="GENERATED_AI_REPORT",
                target_object_id=str(application_id),
                details={
                    "overall_score": round(overall_score, 2)
                },
            )

            logger.info(
                "Successfully generated AI report for Application %s",
                application_id,
            )

            return report

        except Exception:

            error_logger.exception(
                "Failed to generate AI report for Application %s",
                application_id,
            )

            raise
