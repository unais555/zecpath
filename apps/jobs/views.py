import logging

import re
from pathlib import Path

from django.core import signing
from django.conf import settings
from django.http import FileResponse, Http404

from django.db.models import Avg, Count, F, Q
from django.shortcuts import get_object_or_404
from django.utils.decorators import method_decorator
from django.views.decorators.cache import cache_page
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import generics, status, views
from rest_framework.filters import OrderingFilter, SearchFilter
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle
from rest_framework.views import APIView

from apps.jobs.models import AuditLog
from apps.payments.permissions import CanPostJob
from apps.payments.throttles import PremiumTierThrottle
from apps.users.permissions import IsCandidate, IsEmployer
from apps.jobs.decorators import twilio_signature_required
from apps.jobs.tasks import process_candidate_speech

from .filters import JobFilter, ApplicationFilter
from .matching_engine import generate_ats_suitability_score
from .models import (
    AIAnswer,
    AIInterviewSession,
    AIQuestion,
    Application,
    ApplicationLog,
    InterviewReminderLog,
    InterviewSchedule,
    Job,
    SavedJob,
    AICallLog,
)
from .pagination import JobCursorPagination
from .permissions import IsEmployerForApplication, IsJobOwner
from .serializers import (
    ApplicationSerializer,
    ApplicationStatusUpdateSerializer,
    ApplicationTimelineSerializer,
    EmployerApplicantSerializer,
    JobSerializer,
    SavedJobSerializer,
)
from apps.jobs.services.interview_invitation_service import (
    validate_interview_invitation_token,
)
from .services.analytics import AnalyticsService
from .services.report_generator import CandidateReportService
from .services.answer_scoring_engine import AnswerScoringEngine
from .services.ai_flow_manager import AIFlowManager
from .tasks import send_async_email


from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from apps.jobs.services.ai_voice_bridge import AIVoiceBridgeService
from apps.jobs.tasks import (
    handle_dropped_call_cleanup_task,
    process_candidate_speech_task,
    schedule_voicemail_recall_task,
)

security_logger = logging.getLogger("zecpath.security")
logger = logging.getLogger(__name__)

class EmployerJobListCreateAPIView(generics.ListCreateAPIView):
    serializer_class = JobSerializer
    permission_classes = [IsAuthenticated, IsEmployer, CanPostJob]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Job.objects.none()
        return Job.objects.filter(employer=self.request.user.employer_profile).order_by(
            "-created_at"
        )

    def perform_create(self, serializer):
        serializer.save(employer=self.request.user.employer_profile)


class EmployerJobDetailAPIView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = JobSerializer
    permission_classes = [IsAuthenticated, IsEmployer, IsJobOwner]

    def get_queryset(self):
        return Job.objects.filter(employer=self.request.user.employer_profile)

    def perform_destroy(self, instance):
        instance.is_active = False
        instance.status = Job.JobStatus.CLOSED
        instance.save(update_fields=["is_active", "status"])


class PublicJobListAPIView(generics.ListAPIView):
    serializer_class = JobSerializer
    permission_classes = [AllowAny]
    pagination_class = JobCursorPagination

    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]

    filterset_class = JobFilter
    search_fields = ["title", "skills", "employer__company_name"]
    ordering_fields = ["created_at", "min_salary"]

    def get_queryset(self):
        return (
            Job.objects.filter(status=Job.JobStatus.OPEN, is_active=True)
            .select_related("employer")
            .order_by("-created_at")
        )

    @method_decorator(cache_page(900))
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)


class ApplyJobAPIView(APIView):
    permission_classes = [IsAuthenticated, IsCandidate]

    @extend_schema(tags=["Jobs"], request=None, responses={201: ApplicationSerializer})
    def post(self, request, job_id):
        job = get_object_or_404(Job, id=job_id)
        candidate = request.user.candidate_profile

        if job.status != Job.JobStatus.OPEN or not job.is_active:
            return Response(
                {"error": "This job is closed and no longer accepting applications."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if Application.objects.filter(job=job, candidate=candidate).exists():
            return Response(
                {"error": "You have already applied for this job."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not candidate.resume:
            return Response(
                {"error": "You must upload a resume to your profile before applying."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        suitability_score = generate_ats_suitability_score(candidate, job)

        resume_url = request.build_absolute_uri(candidate.resume.url)
        application = Application.objects.create(
            job=job,
            candidate=candidate,
            resume_snapshot=resume_url,
            ats_score=suitability_score,
        )

        serializer = ApplicationSerializer(application)
        return Response(
            {
                "message": "Application submitted successfully!",
                "ats_score": suitability_score,
                "data": serializer.data,
            },
            status=status.HTTP_201_CREATED,
        )


class CandidateApplicationHistoryAPIView(generics.ListAPIView):
    serializer_class = ApplicationSerializer
    permission_classes = [IsAuthenticated, IsCandidate]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Application.objects.none()
        return (
            Application.objects.filter(candidate=self.request.user.candidate_profile)
            .select_related("job", "job__employer")
            .order_by("-applied_at")
        )


class EmployerApplicationStatusAPIView(generics.UpdateAPIView):
    queryset = Application.objects.all()
    serializer_class = ApplicationStatusUpdateSerializer
    permission_classes = [IsAuthenticated, IsEmployer, IsEmployerForApplication]

    def perform_update(self, serializer):
        application = serializer.instance
        old_status = application.status
        new_status = serializer.validated_data["status"]
        notes = serializer.validated_data.pop("notes", "")

        # Update the application status
        application = serializer.save()

        # Create the immutable audit log entry
        ApplicationLog.objects.create(
            application=application,
            updated_by=self.request.user,
            old_status=old_status,
            new_status=new_status,
            notes=notes,
        )


class EmployerApplicantListAPIView(generics.ListAPIView):
    permission_classes = [IsAuthenticated, IsEmployer]
    queryset = Application.objects.none()
    serializer_class = EmployerApplicantSerializer

    filter_backends = [DjangoFilterBackend, SearchFilter]
    filterset_class = ApplicationFilter
    search_fields = ["candidate__skills", "candidate__user__email"]

    def get(self, request, job_id):
        job = get_object_or_404(Job, id=job_id, employer=request.user.employer_profile)
        applications = (
            Application.objects.select_related(
                "candidate__user",  # Gets the candidate and their underlying User model (first_name, email)
                "job",
            )
            .filter(job=job)
            .order_by("-ats_score")
        )
        data = []
        for app in applications:
            data.append(
                {
                    "application_id": app.id,
                    "candidate_name": f"{app.candidate.user.first_name} {app.candidate.user.last_name}",
                    "status": app.get_status_display(),
                    "suitability_percent": app.ats_score,
                    "applied_at": app.applied_at,
                }
            )
        return Response(
            {
                "job_title": job.title,
                "total_applicants": applications.count(),
                "ranked_candidates": data,
            }
        )


class EmployerAnalyticsAPIView(APIView):
    permission_classes = [IsAuthenticated, IsEmployer]

    @extend_schema(tags=["Analytics"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        employer = request.user.employer_profile
        total_active_jobs = Job.objects.filter(employer=employer, is_active=True).count()
        employer_applications = Application.objects.filter(job__employer=employer)
        total_applications = employer_applications.count()

        shortlisted_count = employer_applications.filter(
            status=Application.ApplicationStatus.SHORTLISTED
        ).count()
        hired_count = employer_applications.filter(
            status=Application.ApplicationStatus.SELECTED
        ).count()
        rejected_count = employer_applications.filter(
            status=Application.ApplicationStatus.REJECTED
        ).count()

        shortlist_ratio = 0
        if total_applications > 0:
            shortlist_ratio = round((shortlisted_count / total_applications) * 100, 2) #two decimal places

        return Response(
            {
                "metrics": {
                    "active_jobs": total_active_jobs,
                    "total_applications": total_applications,
                    "pipeline": {
                        "shortlisted": shortlisted_count,
                        "hired": hired_count,
                        "rejected": rejected_count,
                    },
                    "shortlist_ratio_percentage": shortlist_ratio,
                }
            }
        )


class CandidateSavedJobsAPIView(generics.ListCreateAPIView):
    serializer_class = SavedJobSerializer
    permission_classes = [IsAuthenticated, IsCandidate]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return SavedJob.objects.none()
        return (
            SavedJob.objects.filter(candidate=self.request.user.candidate_profile)
            .select_related("job", "job__employer")
            .order_by("-saved_at")
        )

    def perform_create(self, serializer):
        serializer.save(candidate=self.request.user.candidate_profile)


class CandidateApplicationTimelineAPIView(generics.ListAPIView):
    serializer_class = ApplicationTimelineSerializer
    permission_classes = [IsAuthenticated, IsCandidate]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return ApplicationLog.objects.none()
        application_id = self.kwargs.get("app_id")
        return ApplicationLog.objects.filter(
            application__id=application_id,
            application__candidate=self.request.user.candidate_profile,
        ).order_by("-timestamp")


class CandidateJobRecommendationsAPIView(generics.ListAPIView):
    serializer_class = JobSerializer
    permission_classes = [IsAuthenticated, IsCandidate]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Job.objects.none()
        candidate = self.request.user.candidate_profile
        candidate_skills = candidate.skills.split(",") if candidate.skills else []

        if not candidate_skills:
            return Job.objects.none()

        skill_query = Q()
        for skill in candidate_skills:
            skill = skill.strip()
            if skill:
                skill_query |= Q(skills__icontains=skill)
        return (
            Job.objects.filter(status=Job.JobStatus.OPEN, is_active=True)
            .filter(skill_query)
            .select_related("employer")
            .distinct()
            .order_by("-created_at")[:10]
        )


class EmployerApplicationOverrideAPIView(generics.UpdateAPIView):
    queryset = Application.objects.all()
    serializer_class = ApplicationStatusUpdateSerializer  
    http_method_names = ["patch"]
    permission_classes = [IsAuthenticated]

    def patch(self, request, pk):
        application = self.get_object()

        if application.job.employer != request.user.employer_profile:
            return Response({"error": "Unauthorized"}, status=status.HTTP_403_FORBIDDEN)

        new_status = request.data.get("status")
        new_status_lower = new_status.lower()
        statuses = Application.ApplicationStatus.values
        print(statuses)
        if new_status_lower not in statuses:
            return Response({"error": "Invalid status."}, status=status.HTTP_400_BAD_REQUEST)

        application.status = new_status
        application.is_manually_overridden = True
        application.save(update_fields=["status", "is_manually_overridden"])

        return Response(
            {
                "success": True,
                "message": f"Application manually marked as {new_status}.",
                "application_id": application.id,
            }
        )


class SubmitAnswerAPIView(views.APIView):
    """API to submit a candidate's answer and instantly generate a score."""

    @extend_schema(
        tags=["AI Interviews"],
        request={
            "application/json": {
                "type": "object",
                "properties": {
                    "answer_text": {"type": "string"},
                    "confidence_indicator": {"type": "number"},
                },
                "required": ["answer_text"],
            }
        },
        responses={201: OpenApiTypes.OBJECT},
    )
    def post(self, request, question_id):
        question = get_object_or_404(AIQuestion, id=question_id)

        # 1. Store Raw Answer
        answer_text = request.data.get("answer_text")
        confidence = request.data.get("confidence_indicator", 1.0)

        if not answer_text:
            return Response(
                {"error": "answer_text is required"}, status=status.HTTP_400_BAD_REQUEST
            )

        answer = AIAnswer.objects.create(
            question=question, answer_text=answer_text, confidence_indicator=confidence
        )

        # 2. Trigger Scoring Engine
        scored_answer = AnswerScoringEngine.evaluate_and_score(answer)

        return Response(
            {
                "message": "Answer submitted and scored successfully.",
                "final_score": scored_answer.final_score,
                "feedback": scored_answer.feedback,
            },
            status=status.HTTP_201_CREATED,
        )


class RetrieveInterviewResultsAPIView(views.APIView):
    """API for the Employer to retrieve the total scores for an interview."""

    @extend_schema(tags=["AI Interviews"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request, session_id):
        session = get_object_or_404(AIInterviewSession, id=session_id)
        answers = AIAnswer.objects.filter(question__session=session)

        if not answers.exists():
            return Response({"message": "No answers recorded yet."}, status=status.HTTP_200_OK)

        # Calculate overall interview average
        total_score = sum(ans.final_score for ans in answers if ans.final_score)
        average_score = round(total_score / answers.count(), 2)

        results = [
            {
                "question": ans.question.question_text,
                "answer": ans.answer_text,
                "score": ans.final_score,
                "feedback": ans.feedback,
            }
            for ans in answers
        ]

        return Response(
            {
                "session_id": session.id,
                "overall_score": average_score,
                "detailed_results": results,
            },
            status=status.HTTP_200_OK,
        )


class InterviewReminderAPIView(views.APIView):
    """API for viewing reminder history and manually triggering ad-hoc reminders."""

    @extend_schema(tags=["AI Interviews"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request, schedule_id):
        """Fetch the history of reminders sent for a specific interview."""
        schedule = get_object_or_404(InterviewSchedule, id=schedule_id)

        # Fetch all reminder logs for this schedule
        reminders = schedule.reminders.all().values(
            "reminder_type", "status", "sent_at", "error_message"
        )

        return Response(
            {
                "schedule_id": schedule.id,
                "candidate": schedule.application.candidate.user.email,
                "scheduled_time": schedule.slot.start_time,
                "reminders_history": list(reminders),
            },
            status=status.HTTP_200_OK,
        )

    @extend_schema(tags=["AI Interviews"], request=None, responses={200: OpenApiTypes.OBJECT})
    def post(self, request, schedule_id):
        """Manually trigger an ad-hoc reminder to the candidate."""
        schedule = get_object_or_404(InterviewSchedule, id=schedule_id)

        candidate_email = schedule.application.candidate.user.email
        job_title = schedule.application.job.title

        context = {
            "candidate_email": candidate_email,
            "job_title": job_title,
            "start_time": schedule.slot.start_time.strftime("%A, %B %d at %I:%M %p"),
            "reminder_type": "MANUAL",
        }

        try:
            # 1. Dispatch the Celery task instantly
            send_async_email.delay(
                recipient_email=candidate_email,
                subject=f"Important Reminder: Interview for {job_title}",
                template_name="interview_reminder",
                context=context,
                event_type="REMINDER_MANUAL",
            )

            # 2. Log the manual action
            InterviewReminderLog.objects.create(
                schedule=schedule,
                reminder_type=InterviewReminderLog.ReminderType.MANUAL,
                status=InterviewReminderLog.Status.SENT,
            )

            return Response(
                {"message": "Manual reminder queued successfully."},
                status=status.HTTP_200_OK,
            )

        except Exception as e:
            return Response(
                {"error": f"Failed to trigger reminder: {e!s}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


class AIReportThrottle(UserRateThrottle):
    scope = "ai_report"


class CandidateReportAPIView(views.APIView):
    """Generates and retrieves the AI Candidate Report for Employers."""

    permission_classes = [IsAuthenticated]
    throttle_classes = [AIReportThrottle]

    @extend_schema(tags=["AI Interviews"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request, application_id):
        application = get_object_or_404(Application, id=application_id)

        # 1. Strict Access Control: Only the Employer who posted the job can view it
        # if request.user.role != getattr(request.user.Role, 'EMPLOYER', 'EMPLOYER'):
        #     return Response({"error": "Unauthorized. Employer access required."}, status=status.HTTP_403_FORBIDDEN)

        if application.job.employer.user != request.user:
            return Response(
                {"error": "Unauthorized. You do not own this job posting."},
                status=status.HTTP_403_FORBIDDEN,
            )

        try:
            # 2. Trigger the Engine
            report = CandidateReportService.generate_report(application_id, request.user)

            # 3. Return Structured Report Format (JSON)
            return Response(
                {
                    "application_id": application.id,
                    "candidate": application.candidate.user.email,
                    "job_title": application.job.title,
                    "metrics": {
                        "ats_score": getattr(application, "ats_score", 0),
                        "ai_interview_score": round(
                            (
                                float(report.overall_score)
                                - (float(getattr(application, "ats_score", 0)) * 0.3)
                            )
                            / 0.7,
                            2,
                        )
                        if report.overall_score
                        else 0,
                        "overall_combined_score": report.overall_score,
                    },
                    "insights": {
                        "summary": report.summary,
                        "strengths": report.strengths,
                        "risks": report.risks,
                    },
                    "generated_at": report.generated_at,
                },
                status=status.HTTP_200_OK,
            )

        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)


class JobAnalyticsAPIView(APIView):
    """Provides hiring funnel metrics and conversion rates for a specific job."""

    permission_classes = [IsAuthenticated, IsEmployer]

    @extend_schema(tags=["Analytics"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request, job_id):
        # Access Control: Only Employers
        if request.user.role != getattr(request.user.Role, "EMPLOYER", "EMPLOYER"):
            # 1. Write to security.log file
            security_logger.warning(
                f"Unauthorized access attempt by {request.user.email} (Role: {request.user.role}) on Analytics for Job {job_id}"
            )
            # 2. Save immutable record to DB Audit Trail
            AuditLog.objects.create(
                user=request.user,
                action="UNAUTHORIZED_ANALYTICS_ACCESS_ATTEMPT",
                target_object_id=str(job_id),
                ip_address=request.META.get("REMOTE_ADDR"),
            )
            return Response(
                {"error": "Only employers can view analytics."},
                status=status.HTTP_403_FORBIDDEN,
            )

        # Verify the employer actually owns this job before showing data
        from .models import Job

        if not Job.objects.filter(id=job_id, employer__user=request.user).exists():
            return Response(
                {"error": "Job not found or unauthorized."},
                status=status.HTTP_404_NOT_FOUND,
            )

        try:
            data = AnalyticsService.get_job_funnel_metrics(job_id, request.user.id)
            return Response(data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class PremiumAnalyticsAPIView(views.APIView):
    """Generates hiring efficiency metrics and candidate success predictions."""

    # 1. Secure API Access & Role Validation
    permission_classes = [IsAuthenticated, IsEmployer]

    # 2. Prevent Misuse via dynamic throttling
    throttle_classes = [PremiumTierThrottle]

    @extend_schema(tags=["Analytics"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        employer = request.user.employer_profile

        # --- A. Hiring Efficiency Metrics ---
        # Calculate how many applicants were processed vs rejected/hired
        pipeline_stats = employer.jobs.aggregate(
            total_jobs=Count("id"),
            total_candidates=Count("applications"),
            ai_screened=Count("applications", filter=Q(applications__report__isnull=False)),
            hired=Count("applications", filter=Q(applications__status="selected")),
        )

        # Avoid division by zero
        conversion_rate = 0
        if pipeline_stats["total_candidates"] > 0:
            conversion_rate = (pipeline_stats["hired"] / pipeline_stats["total_candidates"]) * 100

        # --- B. AI Candidate Ranking Reports ---
        # Get the top 5 highest scored candidates across all active jobs
        top_candidates = (
            Application.objects.filter(job__employer=employer, report__isnull=False)
            .annotate(ai_score=F("report__overall_score"))
            .order_by("-ai_score")[:5]
        )

        ranked_list = [
            {
                "candidate_name": app.candidate.user.get_full_name(),
                "job_title": app.job.title,
                "ai_score": app.ai_score,
                "status": app.status,
                "strengths": app.report.strengths,
            }
            for app in top_candidates
        ]

        # --- C. Candidate Success Predictions ---
        # Average AI score required to reach the 'HIRED' status historically
        success_baseline = (
            Application.objects.filter(
                job__employer=employer, status="HIRED", report__isnull=False
            ).aggregate(avg_score=Avg("report__overall_score"))["avg_score"]
            or 0
        )

        return Response(
            {
                "efficiency_metrics": {
                    "total_jobs_posted": pipeline_stats["total_jobs"],
                    "total_candidates_sourced": pipeline_stats["total_candidates"],
                    "ai_screened_count": pipeline_stats["ai_screened"],
                    "hire_conversion_rate": round(conversion_rate, 2),
                },
                "predictive_insights": {
                    "historical_success_baseline": round(success_baseline, 2),
                    "insight": f"Candidates scoring above {round(success_baseline, 1)} have the highest statistical probability of receiving an offer.",
                },
                "top_ranked_candidates": ranked_list,
            },
            status=status.HTTP_200_OK,
        )



@csrf_exempt
@require_POST
@twilio_signature_required
def voice_webhook_view(request, call_log_id: int):
    
    #temporary
    logger.info("Voice webhook logger is working")
    security_logger.warning("Security logger is working")

    language = request.GET.get("language", "en-IN")
    voice = request.GET.get("voice", "Polly.Raveena")
    answered_by = (request.POST.get("AnsweredBy") or "").lower()
    speech_result = request.POST.get("SpeechResult")
    action_url = AIVoiceBridgeService().build_webhook_url(
        call_log_id=call_log_id,
        language=language,
        voice=voice,
    )

    # 1. Answering Machine Detection (AMD): terminate immediately & recall in 24h
    if answered_by.startswith("machine") or answered_by == "fax":
        call_log = AICallLog.objects.select_related("application__candidate__user").filter(id=call_log_id).first()
        to_number = getattr(call_log.application.candidate.user, "phone", None) if call_log else None
        if to_number:
            schedule_voicemail_recall_task.delay(call_log_id)
        twiml = AIVoiceBridgeService.build_say_gather_twiml(
            prompt_text="We will try reaching you again later. Goodbye.",
            action_url=action_url,
            language=language,
            voice=voice,
            hangup=True,
        )
        return HttpResponse(twiml, content_type="application/xml")

    # 2. First turn (no speech yet): ask initial question
    if "SpeechResult" not in request.POST:

        call_log = AICallLog.objects.select_related(
            "application"
        ).filter(id=call_log_id).first()

        if not call_log:
            return HttpResponse("Call not found", status=404)

        session, _ = AIInterviewSession.objects.get_or_create(
            application=call_log.application,
            defaults={"call_log": call_log},
        )

        if session.call_log_id is None:
            session.call_log = call_log
            session.save(update_fields=["call_log"])

        flow_manager = AIFlowManager(session.id)

        question = flow_manager.get_current_question()

        if not question:
            question = flow_manager.initialize_interview()

        opening_prompt = question.question_text

        twiml = AIVoiceBridgeService.build_say_gather_twiml(
            prompt_text=opening_prompt,
            action_url=action_url,
            language=language,
            voice=voice,
        )

        return HttpResponse(twiml, content_type="application/xml")

    # 3. Dead-air / garbled STT fallback: never send empty/garbled text to LLM
    if not AIVoiceBridgeService.is_valid_transcript(speech_result):
        twiml = AIVoiceBridgeService.build_say_gather_twiml(
            prompt_text=AIVoiceBridgeService.DEAD_AIR_PROMPT,
            action_url=action_url,
            language=language,
            voice=voice,
        )
        return HttpResponse(twiml, content_type="application/xml")

    # 4. Valid speech: enqueue async LLM evaluation in Celery and respond quickly
    # 4. Process candidate speech and retrieve the actual next question
    try:
        result = process_candidate_speech(
            call_log_id,
            speech_result.strip(),
        )

        next_prompt = result["next_prompt"]
        is_complete = result["is_complete"]

        if is_complete:
            twiml = AIVoiceBridgeService.build_say_gather_twiml(
                prompt_text=next_prompt,
                action_url=action_url,
                language=language,
                voice=voice,
                hangup=True,
            )
        else:
            twiml = AIVoiceBridgeService.build_say_gather_twiml(
                prompt_text=next_prompt,
                action_url=action_url,
                language=language,
                voice=voice,
            )

        return HttpResponse(
            twiml,
            content_type="application/xml",
        )

    except Exception:
        logger.exception(
            "Failed to process candidate speech: call_log_id=%s",
            call_log_id,
        )

        twiml = AIVoiceBridgeService.build_say_gather_twiml(
            prompt_text="Sorry, I encountered a technical problem. Please try answering again.",
            action_url=action_url,
            language=language,
            voice=voice,
        )

        return HttpResponse(twiml, content_type="application/xml")

@csrf_exempt
@require_POST
@twilio_signature_required
def voice_status_callback_view(request, call_log_id: int):
    call_status = (request.POST.get("CallStatus") or "").lower()
    # if call_status in {"busy", "no-answer", "canceled", "failed"}:
    #     handle_dropped_call_cleanup_task.delay(call_log_id, call_status)
    if call_status == "completed":
        AICallLog.objects.filter(
            id=call_log_id
        ).update(
            status=AICallLog.CallStatus.COMPLETED
        )

    elif call_status in {"busy", "no-answer", "canceled", "failed"}:
        handle_dropped_call_cleanup_task.delay(
            call_log_id,
            call_status
        )
    return JsonResponse({"status": "accepted"}, status=202)





import re
from pathlib import Path

from django.conf import settings
from django.core import signing
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404
from rest_framework.permissions import AllowAny
from rest_framework.views import APIView

from apps.jobs.models import AIInterviewSession
from apps.jobs.services.interview_invitation_service import (
    validate_interview_invitation_token,
)


class CandidateInterviewAudioAPIView(APIView):
    """
    Securely serves generated AI interview audio
    to the candidate who owns the interview session.
    """

    permission_classes = [AllowAny]

    def get(self, request, session_id, filename):

        session = get_object_or_404(
            AIInterviewSession.objects.select_related(
                "application__candidate"
            ),
            id=session_id,
        )

        candidate_user_id = session.application.candidate.user_id

        # Authentication method 1: JWT.
        if request.user and request.user.is_authenticated:

            if request.user.id != candidate_user_id:
                raise Http404("Interview session not found.")

        # Authentication method 2: Signed invitation token.
        else:

            invitation_token = request.query_params.get(
                "invitation_token"
            )

            if not invitation_token:
                raise Http404("Interview session not found.")

            try:
                payload = validate_interview_invitation_token(
                    invitation_token
                )

            except (
                signing.BadSignature,
                signing.SignatureExpired,
                TypeError,
                ValueError,
            ):
                raise Http404("Interview session not found.")

            if (
                payload.get("session_id") != session.id
                or payload.get("application_id") != session.application_id
                or payload.get("candidate_user_id") != candidate_user_id
            ):
                raise Http404("Interview session not found.")

        # Validate generated WAV filename.
        expected_pattern = (
            rf"session_{session_id}_[0-9a-f]{{32}}\.wav"
        )

        if not re.fullmatch(expected_pattern, filename):
            raise Http404("Audio file not found.")

        output_directory = (
            Path(settings.AI_INTERVIEW_AUDIO_DIR) / "output"
        ).resolve()

        audio_path = (output_directory / filename).resolve()

        if audio_path.parent != output_directory:
            raise Http404("Audio file not found.")

        if not audio_path.is_file():
            raise Http404("Audio file not found.")

        return FileResponse(
            audio_path.open("rb"),
            content_type="audio/wav",
            as_attachment=False,
        )



# Add to apps/jobs/views.py (or a new views_scheduling.py imported by urls.py).

import logging
from datetime import timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core import signing
from django.shortcuts import get_object_or_404
from rest_framework import serializers, status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.jobs.models import AIInterviewSession, Application
from apps.jobs.services.interview_invitation_service import (
    validate_interview_invitation_token,
)
from apps.jobs.services.interview_scheduling_service import (
    cancel_schedule,
    join_state_payload,
    schedule_interview,
)

logger = logging.getLogger(__name__)


class ScheduleInterviewsSerializer(serializers.Serializer):
    application_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        allow_empty=False,
        max_length=50,
    )
    # A time sent without an offset is read as this timezone (IST by default).
    scheduled_at = serializers.DateTimeField(
        default_timezone=ZoneInfo(getattr(settings, "INTERVIEW_DISPLAY_TZ", "Asia/Kolkata"))
    )
    # Gap between candidates. One server runs the speech models one turn at a
    # time, so 0 (everyone at once) is only sensible for a few candidates.
    slot_minutes = serializers.IntegerField(min_value=0, max_value=240, default=0)


class ScheduleInterviewsAPIView(APIView):
    """
    POST /employer/interviews/schedule/
    {
      "application_ids": [5, 8, 12],
      "scheduled_at": "2026-12-20T10:30:00+05:30",
      "slot_minutes": 30
    }
    Candidate i gets scheduled_at + i * slot_minutes. Each candidate is emailed
    a confirmation now; the personal link follows INTERVIEW_LINK_LEAD_MINUTES
    before the start (sent by the Celery task). One bad application does not
    stop the others.
    """

    permission_classes = [IsAuthenticated]
    # TODO: use your employer-only permission class here, and below check that
    # request.user owns application.job and that the application is shortlisted.

    def post(self, request):
        serializer = ScheduleInterviewsSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        ids = list(dict.fromkeys(data["application_ids"]))  # de-duplicate, keep order
        applications = Application.objects.select_related(
            "job", "candidate__user"
        ).in_bulk(ids)

        results = []

        for index, application_id in enumerate(ids):
            application = applications.get(application_id)

            if application is None:
                results.append({"application_id": application_id, "status": "not_found"})
                continue

            # TODO: skip applications that are not shortlisted or not owned
            # by request.user's company.

            when = data["scheduled_at"] + timedelta(minutes=data["slot_minutes"] * index)

            try:
                outcome = schedule_interview(application, when, created_by=request.user)
            except ValueError as exc:
                results.append({
                    "application_id": application_id,
                    "status": "skipped",
                    "detail": str(exc),
                })
                continue
            except Exception:
                logger.exception("Scheduling failed for application %s", application_id)
                results.append({"application_id": application_id, "status": "failed"})
                continue

            item = {
                "application_id": application_id,
                "session_id": outcome["session_id"],
                "scheduled_at": outcome["scheduled_at"],
                "status": "scheduled" if outcome["confirmation_emailed"] else "scheduled_email_failed",
                # True when the interview is so soon that the link went out right away.
                "link_sent_now": outcome["link_sent_now"],
            }
            if settings.DEBUG:
                item["interview_link"] = outcome["link"]  # never returned in production
            results.append(item)

        return Response({"results": results}, status=status.HTTP_200_OK)


class CancelInterviewScheduleAPIView(APIView):
    """POST /interviews/<session_id>/cancel-schedule/"""

    permission_classes = [IsAuthenticated]
    # TODO: employer-only, and only for sessions of their own jobs.

    def post(self, request, session_id):
        session = get_object_or_404(AIInterviewSession, id=session_id)

        try:
            cancel_schedule(session)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)

        return Response({"detail": "Interview cancelled."})


class InterviewJoinInfoAPIView(APIView):
    """
    GET /interviews/join/?token=<invitation token>
    Public. The candidate page calls this to find out whether the interview is
    open yet, and uses server_time so a wrong PC clock does not matter.
    """

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        token = request.query_params.get("token")
        invalid = Response({"state": "invalid"}, status=status.HTTP_404_NOT_FOUND)

        if not token:
            return invalid

        try:
            payload = validate_interview_invitation_token(token)
        except (signing.BadSignature, signing.SignatureExpired, TypeError, ValueError):
            return invalid

        if not isinstance(payload, dict):
            return invalid

        session = (
            AIInterviewSession.objects
            .select_related("application__job", "application__candidate")
            .filter(pk=payload.get("session_id"))
            .first()
        )

        if (
            session is None
            or payload.get("application_id") != session.application_id
            or payload.get("candidate_user_id") != session.application.candidate.user_id
        ):
            return invalid

        data = join_state_payload(session)
        data.update({
            "session_id": session.id,
            "job_title": getattr(session.application.job, "title", ""),
            "ws_path": f"/ws/interview/{session.id}/",
            "max_minutes": getattr(settings, "INTERVIEW_MAX_MINUTES", 45),
        })
        return Response(data)