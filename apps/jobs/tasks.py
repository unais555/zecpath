import datetime
from datetime import timedelta
import time
import logging

from celery import shared_task
from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.template.loader import render_to_string
from django.utils import timezone
from django.conf import settings

from apps.jobs.automation_engine import process_application_automation
from .eligibility import CallEligibilityEngine
from .models import (
    AICallLog,
    Application,
    InterviewReminderLog,
    InterviewSchedule,
    NotificationLog,
    AIInterviewSession
)
from .services.ai_voice_bridge import (
    AIVoiceAPIError,
    AIVoiceBridgeService,
)
from apps.jobs.services.vonage_voice_service import VonageVoiceService
from apps.jobs.services.ai_flow_manager import AIFlowManager
from apps.jobs.services.answer_scoring_engine import AnswerScoringEngine


from_email = settings.DEFAULT_FROM_EMAIL

@shared_task(bind=True, max_retries=3, default_retry_delay=60)
def send_async_email(
    self,
    log_id,
    recipient_email,
    subject,
    template_name,
    context,
    event_type
):
    log = NotificationLog.objects.get(id=log_id)

    try:
        html_content = render_to_string(
            f"emails/{template_name}.html", context
        )

        text_content = render_to_string(
            f"emails/{template_name}.txt", context
        )
        email = EmailMultiAlternatives(
            subject=subject,
            body=text_content,
            from_email=from_email,
            to=[recipient_email],
        )

        email.attach_alternative(html_content, "text/html")
        email.send(fail_silently=False)

        log.status = "SUCCESS"
        log.save(update_fields=["status"])

    except Exception as e:
        log.status = "FAILED"
        log.error_message = str(e)
        log.save(update_fields=["status", "error_message"])

        raise self.retry(exc=e)

@shared_task
def parse_resume_task(application_id):
    """Simulates a heavy AI NLP text extraction process."""
    print(f"Parsing resume for Application {application_id}...")
    time.sleep(5)  # Simulating heavy processing
    print(f"Resume {application_id} parsed successfully!")
    return "NLP_EXTRACTION_COMPLETE"


@shared_task
def trigger_ai_voice_call(candidate_phone, job_id):
    """Pings the Voice API (like Twilio) to start the AI interview."""
    print(f"Initiating AI Voice Call to {candidate_phone} for Job {job_id}...")
    # Logic to hit AI Voice Service will go here tomorrow
    return "CALL_INITIATED"


@shared_task(bind=True, max_retries=3, default_retry_delay=300)  # Retry every 5 mins on failure
def process_ai_call_trigger(self, application_id):
    try:
        application = Application.objects.get(id=application_id)
    except Application.DoesNotExist:
        return "Application not found"

    is_eligible, reason = CallEligibilityEngine.is_eligible(application)
    if not is_eligible:
        print(f"Skipping call for App {application_id}: {reason}")
        return reason

    scheduled_time = CallEligibilityEngine.get_valid_call_window()

    call_log, _ = AICallLog.objects.get_or_create(application=application)
    call_log.scheduled_for = scheduled_time
    call_log.status = AICallLog.CallStatus.QUEUED
    call_log.save()

    if scheduled_time > timezone.localtime(timezone.now()):
        delay_seconds = (scheduled_time - timezone.localtime(timezone.now())).total_seconds()

        #apply_async -> Specifies how many seconds Celery should wait before executing the task.
        execute_external_call.apply_async(args=[call_log.id], countdown=delay_seconds)
        return f"Scheduled for {scheduled_time}"

    execute_external_call.delay(call_log.id)
    return "Triggered immediately"


@shared_task(bind=True)
def execute_external_call(self, call_log_id):
    """This task actually pings Twilio/OpenAI."""
    call_log = AICallLog.objects.get(id=call_log_id)
    candidate_phone = call_log.application.candidate.user.phone

    call_log.status = AICallLog.CallStatus.IN_PROGRESS
    call_log.save(update_fields=["status"])

    bridge = AIVoiceBridgeService()

    try:
        provider_sid = bridge.trigger_outbound_call(
            to_number=candidate_phone, call_log_id=call_log.id, language="en-IN"
        )

        call_log.provider_call_sid = provider_sid
        call_log.save(update_fields=["provider_call_sid"])
        return f"Call API Pinged successfully. SID: {provider_sid}"

    except (AIVoiceAPIError, RateLimitError) as e:
        call_log.status = AICallLog.CallStatus.FAILED
        call_log.retry_count += 1
        call_log.save(update_fields=["status", "retry_count"])

        # Celery-level retry if the Service Bridge exhausted its internal retries
        raise self.retry(exc=e, countdown=2**self.request.retries * 60)


@shared_task
def process_interview_reminders():
    """Scans for upcoming interviews and triggers time-based reminders."""
    now = timezone.localtime(timezone.now())

    # Define our time windows (adding a 15-minute buffer to catch the cron cycle)
    twenty_four_hours_from_now = now + datetime.timedelta(hours=24)
    one_hour_from_now = now + datetime.timedelta(hours=1)

    # 1. Fetch 24-Hour Reminders
    _trigger_reminders_for_window(
        start_time_window_start=twenty_four_hours_from_now,
        start_time_window_end=twenty_four_hours_from_now + datetime.timedelta(minutes=15),
        reminder_type=InterviewReminderLog.ReminderType.TWENTY_FOUR_HOUR,
    )

    # 2. Fetch 1-Hour Reminders
    _trigger_reminders_for_window(
        start_time_window_start=one_hour_from_now,
        start_time_window_end=one_hour_from_now + datetime.timedelta(minutes=15),
        reminder_type=InterviewReminderLog.ReminderType.ONE_HOUR,
    )


def _trigger_reminders_for_window(start_time_window_start, start_time_window_end, reminder_type):
    """Helper function to process a specific time window."""

    # Find active schedules within the time window that haven't received this reminder type yet
    schedules = (
        InterviewSchedule.objects.filter(
            status=InterviewSchedule.ScheduleStatus.SCHEDULED,
            slot__start_time__gte=start_time_window_start,
            slot__start_time__lt=start_time_window_end,
        )
        .exclude(
            reminders__reminder_type=reminder_type,
            reminders__status=InterviewReminderLog.Status.SENT,
        )
        .select_related("application__candidate__user", "application__job", "slot")
    )

    for schedule in schedules:
        try:
            with transaction.atomic():
                # 1. Log the reminder to prevent duplicates on the next cron cycle
                InterviewReminderLog.objects.create(
                    schedule=schedule,
                    reminder_type=reminder_type,
                    status=InterviewReminderLog.Status.SENT,
                )

                # 2. Dispatch the Email Task
                candidate_email = schedule.application.candidate.user.email
                job_title = schedule.application.job.title

                context = {
                    "candidate_email": candidate_email,
                    "job_title": job_title,
                    "start_time": schedule.slot.start_time.strftime("%A, %B %d at %I:%M %p"),
                    "reminder_type": reminder_type,
                }

                send_async_email.delay(
                    recipient_email=candidate_email,
                    subject=f"Reminder: Interview for {job_title} in {reminder_type}",
                    template_name="interview_reminder",  # Ensure you create this template
                    context=context,
                    event_type=f"REMINDER_{reminder_type}",
                )

        except Exception as e:
            # Fallback if the database log fails
            InterviewReminderLog.objects.create(
                schedule=schedule,
                reminder_type=reminder_type,
                status=InterviewReminderLog.Status.FAILED,
                error_message=str(e),
            )



@shared_task
def run_application_automation():
    """Automatically evaluates pending job applications."""

    pending_apps = Application.objects.filter(
        status=Application.ApplicationStatus.APPLIED,
        is_manually_overridden=False,
        job__is_automation_enabled=True,
    )

    count = 0

    for app in pending_apps:
        process_application_automation(app.id)
        count += 1

    return f"Evaluated {count} applications"






logger = logging.getLogger(__name__)



def process_candidate_speech(call_log_id: int, transcript: str):

    call_log = (
        AICallLog.objects
        .select_related("application")
        .get(id=call_log_id)
    )

    session, created = AIInterviewSession.objects.get_or_create(
        application=call_log.application,
        defaults={"call_log": call_log},
    )

    if session.call_log_id is None:
        session.call_log = call_log
        session.save(update_fields=["call_log"])

    flow_manager = AIFlowManager(session.id)

    next_prompt, is_complete = (
        flow_manager.process_candidate_answer(transcript)
    )

    if is_complete:
        call_log.status = AICallLog.CallStatus.COMPLETED
        call_log.save(update_fields=["status", "updated_at"])

    return {
        "call_log_id": call_log_id,
        "session_id": session.id,
        "next_prompt": next_prompt,
        "is_complete": is_complete,
    }


@shared_task(
    bind=True,
    autoretry_for=(Exception,),
    retry_backoff=True,
    max_retries=3,
)
def process_candidate_speech_task(self, call_log_id: int, transcript: str):

    return process_candidate_speech(call_log_id, transcript)





@shared_task(bind=True, autoretry_for=(Exception,), retry_backoff=True, max_retries=3)
def schedule_voicemail_recall_task(self, call_log_id: int, to_number: str):
    """Marks call as QUEUED and schedules a recall 24 hours later when AMD detects voicemail."""
    call_log = AICallLog.objects.get(id=call_log_id)
    call_log.status = AICallLog.CallStatus.QUEUED
    call_log.save(update_fields=["status"])

    execute_external_call.apply_async(
        args=[call_log_id, to_number],
        eta=timezone.now() + timedelta(hours=24),
    )


@shared_task(bind=True, autoretry_for=(Exception,), retry_backoff=True, max_retries=3)
def handle_dropped_call_cleanup_task(self, call_log_id: int, call_status: str = ""):
    """Updates AICallLog status cleanly when a call is unanswered, busy, canceled, or failed."""
    call_log = AICallLog.objects.select_related("application").get(id=call_log_id)
    if call_log.status == AICallLog.CallStatus.COMPLETED:
        return

    normalized = (call_status or "").lower()
    if normalized == "no-answer":
        call_log.status = AICallLog.CallStatus.NO_ANSWER
    else:
        call_log.status = AICallLog.CallStatus.FAILED

    call_log.save(update_fields=["status"])









@shared_task(bind=True, max_retries=3)
def start_ai_screening_call_task(
    self,
    call_log_id: int,
    language: str = "en-IN",
    voice: str = "Polly.Raveena",
):
    # STEP 1: Claim the call and prevent duplicate tasks.
    with transaction.atomic():
        call_log = (
            AICallLog.objects
            .select_for_update()
            .select_related("application__candidate__user")
            .get(id=call_log_id)
        )

        if (
            call_log.provider_call_sid
            or call_log.status != AICallLog.CallStatus.QUEUED
        ):
            return {
                "call_log_id": call_log_id,
                "skipped": True,
                "status": call_log.status,
            }

        to_number = call_log.application.candidate.user.phone

        if not to_number:
            call_log.status = AICallLog.CallStatus.FAILED
            call_log.save(update_fields=["status"])

            return {
                "call_log_id": call_log_id,
                "skipped": True,
                "reason": "missing_phone",
            }

        call_log.status = AICallLog.CallStatus.CALLING
        call_log.save(update_fields=["status"])

    # STEP 2: Initialize the AI interview.
    try:
        session, _ = AIInterviewSession.objects.get_or_create(
            application=call_log.application,
            defaults={"call_log": call_log},
        )

        if session.call_log_id is None:
            session.call_log = call_log
            session.save(update_fields=["call_log"])

        flow_manager = AIFlowManager(session.id)
        first_question = flow_manager.initialize_interview()

        if first_question is None:
            raise ValueError(
                "No first interview question was generated."
            )

    except Exception as exc:
        logger.exception(
            "Interview initialization failed. call_log_id=%s",
            call_log_id,
        )

        if self.request.retries < self.max_retries:
            AICallLog.objects.filter(
                id=call_log_id,
                status=AICallLog.CallStatus.CALLING,
                provider_call_sid__isnull=True,
            ).update(status=AICallLog.CallStatus.QUEUED)

            raise self.retry(exc=exc, countdown=60)

        AICallLog.objects.filter(
            id=call_log_id,
            status=AICallLog.CallStatus.CALLING,
            provider_call_sid__isnull=True,
        ).update(status=AICallLog.CallStatus.FAILED)

        raise

    # STEP 3: Place the outbound call through Vonage.
    try:
        voice_service = VonageVoiceService()

        call_uuid = voice_service.trigger_outbound_call(
            to_number=to_number,
            call_log_id=call_log_id,
        )

    except Exception:
        logger.exception(
            "Vonage outbound call request failed. "
            "Automatic retry disabled to prevent duplicate calls. "
            "call_log_id=%s",
            call_log_id,
        )

        AICallLog.objects.filter(
            id=call_log_id,
            status=AICallLog.CallStatus.CALLING,
            provider_call_sid__isnull=True,
        ).update(status=AICallLog.CallStatus.FAILED)

        raise

    # STEP 4: Save the Vonage call UUID.
    updated = AICallLog.objects.filter(
        id=call_log_id,
        status=AICallLog.CallStatus.CALLING,
        provider_call_sid__isnull=True,
    ).update(
        provider_call_sid=call_uuid,
        status=AICallLog.CallStatus.IN_PROGRESS,
    )

    if not updated:
        logger.critical(
            "Vonage call was created, but its UUID could not be saved. "
            "call_log_id=%s, call_uuid=%s",
            call_log_id,
            call_uuid,
        )

        return {
            "call_log_id": call_log_id,
            "session_id": session.id,
            "call_uuid": call_uuid,
            "database_save_failed": True,
        }

    logger.info(
        "Vonage AI screening call initiated successfully. "
        "call_log_id=%s, session_id=%s, call_uuid=%s",
        call_log_id,
        session.id,
        call_uuid,
    )

    return {
        "call_log_id": call_log_id,
        "session_id": session.id,
        "call_uuid": call_uuid,
        "first_question": first_question.question_text,
        "status": AICallLog.CallStatus.IN_PROGRESS,
    }


@shared_task(bind=True, autoretry_for=(Exception,), retry_backoff=True, max_retries=3)
def schedule_voicemail_recall_task(self, call_log_id: int):
    """Resets call_sid and queues a recall 24 hours later when AMD detects voicemail."""
    AICallLog.objects.filter(id=call_log_id).update(
        status=AICallLog.CallStatus.QUEUED,
        provider_call_sid="",
    )
    start_ai_screening_call_task.apply_async(
        args=[call_log_id],
        eta=timezone.now() + timedelta(hours=24),
    )




@shared_task
def send_due_interview_links():
    """Runs every minute (see CELERY_BEAT_SCHEDULE). Emails each candidate
    their personal link INTERVIEW_LINK_LEAD_MINUTES before the interview."""
    from apps.jobs.services.interview_scheduling_service import send_due_links

    return send_due_links()


   