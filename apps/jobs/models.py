import uuid
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone
from django_cryptography.fields import encrypt
from model_utils import FieldTracker

from apps.users.models import CandidateProfile, EmployerProfile

User = settings.AUTH_USER_MODEL


class Job(models.Model):
    class JobType(models.TextChoices):
        PART_TIME = "part_time", "Part_time"
        FULLL_TIME = "full_time", "Full_time"
        INTERNSHIP = "intership", "Internship"

    class JobStatus(models.TextChoices):
        DRAFT = "draft", "Draft"
        OPEN = "open", "Open"
        CLOSED = "closed", "Closed"

    employer = models.ForeignKey(EmployerProfile, on_delete=models.CASCADE, related_name="jobs")
    title = models.CharField(max_length=255, db_index=True)
    description = models.TextField()
    skills = models.CharField(max_length=255, db_index=True)
    experience = models.PositiveIntegerField()
    min_salary = models.DecimalField(max_digits=10, decimal_places=2, blank=True, null=True)
    max_salary = models.DecimalField(max_digits=10, decimal_places=2, blank=True, null=True)
    location = models.CharField(max_length=255)
    job_type = models.CharField(max_length=20, choices=JobType.choices, default=JobType.FULLL_TIME)
    status = models.CharField(
        max_length=20, choices=JobStatus.choices, default=JobStatus.DRAFT, db_index=True
    )
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    auto_shortlist_threshold = models.IntegerField(
        default=80, help_text="ATS score (0-100) required to automatically shortlist."
    )
    auto_reject_threshold = models.IntegerField(
        default=40,
        help_text="ATS score (0-100) below which candidates are automatically rejected.",
    )
    is_automation_enabled = models.BooleanField(default=True)


    def clean(self):
        if self.min_salary and self.max_salary and self.min_salary > self.max_salary:
            raise ValidationError(
                {"max_salary": "Maximum salary cannot be less than minimum salary."}
            )

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    class Meta:
        indexes = [
            models.Index(fields=["is_active", "-created_at"], name="idx_job_active_created"),
            models.Index(fields=["location", "job_type"], name="idx_job_loc_type"),
        ]

    def __str__(self):
        return f"{self.id} - {self.title} at {self.employer.company_name}"


class Application(models.Model):
    class ApplicationStatus(models.TextChoices):
        APPLIED = "applied", "Applied"
        SHORTLISTED = "shortlisted", "Shortlisted"
        INTERVIEW_SCHEDULED = "interview_scheduled", "Interview Scheduled"
        REJECTED = "rejected", "Rejected"
        SELECTED = "selected", "Selected"

    job = models.ForeignKey(Job, on_delete=models.CASCADE, related_name="applications")
    candidate = models.ForeignKey(
        CandidateProfile, on_delete=models.CASCADE, related_name="applications"
    )

    resume_snapshot = models.URLField(max_length=500, blank=True, null=True)
    status = models.CharField(
        max_length=20,
        choices=ApplicationStatus.choices,
        default=ApplicationStatus.APPLIED,
    )
    applied_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    ats_score = models.IntegerField(default=0)
    is_manually_overridden = models.BooleanField(default=False)
    tracker = FieldTracker(fields=["status"])
    class Meta:
        indexes = [
            models.Index(fields=["candidate", "status"], name="idx_app_candidate_status"),
            models.Index(fields=["job", "-applied_at"], name="idx_app_job_applied"),
        ]
        constraints = [
            models.UniqueConstraint(fields=["job", "candidate"], name="unique_job_application")
        ]

    def __str__(self):
        return f"{self.id} - {self.candidate.user.email} -> {self.job.title}"


class ApplicationLog(models.Model):
    application = models.ForeignKey(
        Application, on_delete=models.CASCADE, related_name="status_logs"
    )
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)

    old_status = models.CharField(max_length=30, choices=Application.ApplicationStatus.choices)
    new_status = models.CharField(max_length=30, choices=Application.ApplicationStatus.choices)
    notes = models.TextField(blank=True, help_text="Optional feedback from the employer.")

    timestamp = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.application.candidate.user.email} -> {self.new_status}"


class SavedJob(models.Model):
    candidate = models.ForeignKey(
        CandidateProfile, on_delete=models.CASCADE, related_name="saved_jobs"
    )
    job = models.ForeignKey(Job, on_delete=models.CASCADE)
    saved_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["candidate", "job"], name="unique_saved_jobs")
        ]

    def __str__(self):
        return f"{self.candidate.user.email} saved {self.job.title}"


class NotificationLog(models.Model):
    EVENT_CHOICES = [
        ("APPLIED", "Applicatin submitted"),
        ("SHORTLISTED", "Candidate shortlisted"),
        ("REJECTED", "Candidate Rejected"),
    ]

    recipient = models.EmailField()
    subject = models.CharField(max_length=255)
    event_type = models.CharField(max_length=20, choices=EVENT_CHOICES)
    status = models.CharField(max_length=20, default="PENDING")
    error_message = models.TextField(blank=True, null=True)
    sent_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.event_type} - {self.recipient} - {self.status}"


class AICallLog(models.Model):
    class CallStatus(models.TextChoices):
        QUEUED = "QUEUED", "Queued"
        IN_PROGRESS = "IN_PROGRESS", "In Progress"
        COMPLETED = "COMPLETED", "Completed"
        FAILED = "FAILED", "Failed"
        NO_ANSWER = "NO_ANSWER", "No Answer"
        CALLING = "CALLING", "Calling"

    application = models.OneToOneField(
        Application, on_delete=models.CASCADE, related_name="ai_call"
    )
    status = models.CharField(max_length=20, choices=CallStatus.choices, default=CallStatus.QUEUED)
    provider_call_sid = models.CharField(
        max_length=100, blank=True, null=True
    )  # E.g., Twilio Call ID
    scheduled_for = models.DateTimeField(default=timezone.now)
    retry_count = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Call {self.id} - {self.application.candidate.user.email} - {self.status}"


class AIInterviewSession(models.Model):
    application = models.OneToOneField(
        "Application", on_delete=models.CASCADE, related_name="interview_session"
    )
    call_log = models.OneToOneField(
        "AICallLog", on_delete=models.SET_NULL, null=True, related_name="session"
    )

    # Transcript Storage (Structured JSON)
    full_transcript_raw = models.JSONField(
        default=list,
        blank=True,
        help_text="Raw structured JSON array of all conversation turns.",
    )

    # Audit Logs: Who, When, Why
    triggered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        help_text="The user who manually triggered the call. Null if system auto-triggered.",
    )
    trigger_reason = models.CharField(
        max_length=255, default="System Auto-Trigger: ATS Score >= 70"
    )

    # Timestamps
    started_at = models.DateTimeField(null=True, blank=True)
    ended_at = models.DateTimeField(null=True, blank=True)


    
    scheduled_at = models.DateTimeField(
        null=True,
        blank=True,
        db_index=True,
        help_text="When the interview starts. Empty means the candidate may join any time.",
    )
    invitation_sent_at = models.DateTimeField(
        null=True, blank=True,
        help_text="When the confirmation email (time, no link) was sent.",
    )
    link_sent_at = models.DateTimeField(
        null=True, blank=True,
        help_text="When the personal interview link was emailed.",
    )
    invitation_cancelled_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    # state managing
    current_question_index = models.IntegerField(default=0)
    is_completed = models.BooleanField(default=False)
    awaiting_follow_up = models.BooleanField(
        default=False,
        help_text="True if the AI is currently asking a dynamic follow-up.",
    )
    pending_question = models.ForeignKey(
        "AIQuestion",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="pending_sessions"
    )

    pending_answer_text = encrypt(
        models.TextField(blank=True, default="")
    )
   
    def get_duration_seconds(self):
        if self.started_at and self.ended_at:
            return (self.ended_at - self.started_at).total_seconds()
        return 0

    def __str__(self):
        return f"Interview Session - {self.application.candidate.user.email}"


class QuestionCategory(models.TextChoices):
    INTRODUCTION = "INTRO", "Introduction"
    EXPERIENCE = "EXPERIENCE", "Experience"
    SKILLS = "SKILLS", "Technical Skills"
    AVAILABILITY = "AVAILABILITY", "Availability"
    SALARY = "SALARY", "Salary Expectations"


class AIQuestion(models.Model):
    """Tracks each individual question asked by the AI."""

    session = models.ForeignKey(
        AIInterviewSession,
        on_delete=models.CASCADE,
        related_name="questions",
    )

    question_text = models.TextField()

    category = models.CharField(
        max_length=20,
        choices=QuestionCategory.choices,
    )

    order = models.PositiveIntegerField(
        help_text="The sequence number of the question."
    )

    asked_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["order"]
        constraints = [
            models.UniqueConstraint(
                fields=["session", "order"],
                name="unique_ai_question_order_per_session",
            )
        ]

    def __str__(self):
        return f"Q{self.order}: {self.question_text[:50]}..."


class AIAnswer(models.Model):
    """Tracks the voice-to-text transcript output of the candidate's response."""

    question = models.OneToOneField(AIQuestion, on_delete=models.CASCADE, related_name="answer")
    answer_text = encrypt(
        models.TextField(help_text="The Speech-to-Text (STT) output of the candidate's voice.")
    )
    confidence_indicator = models.FloatField(
        default=1.0, help_text="STT confidence score (0.0 to 1.0)"
    )

    relevance_score = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    completeness_score = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)

    # AI Evaluation of the specific answer
    final_score = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    feedback = models.TextField(blank=True, null=True)

    answered_at = models.DateTimeField(auto_now_add=True)

    def calculate_normalized_score(self):
        """Applies weight distribution: 40% Relevance, 60% Completeness."""
        if self.relevance_score is not None and self.completeness_score is not None:
            # Scale output to a 0-100 format
            weighted_score = (float(self.relevance_score) * 0.4) + (
                float(self.completeness_score) * 0.6
            )
            self.final_score = round(weighted_score, 2)
            return self.final_score
        return 0

    def __str__(self):
        return f"Answer to Q{self.question.order}"



class AudioProcessingRequest(models.Model):
    """Tracks individual audio-processing requests for an interview."""

    class ProcessingStatus(models.TextChoices):
        PENDING = "PENDING", "Pending"
        PROCESSING = "PROCESSING", "Processing"
        COMPLETED = "COMPLETED", "Completed"
        FAILED = "FAILED", "Failed"

    request_id = models.UUIDField(
        default=uuid.uuid4,
        unique=True,
        editable=False,
        help_text="Unique identifier used to prevent duplicate processing.",
    )

    session = models.ForeignKey(
        AIInterviewSession,
        on_delete=models.CASCADE,
        related_name="audio_requests",
    )

    status = models.CharField(
        max_length=20,
        choices=ProcessingStatus.choices,
        default=ProcessingStatus.PENDING,
    )

    response_text = models.TextField(blank=True, default="")

    output_audio_path = models.CharField(
        max_length=500,
        blank=True,
        default="",
    )

    error_message = models.TextField(blank=True, default="")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"Audio Request {self.request_id} - {self.status}"


class JobScreeningTemplate(models.Model):
    """Configurable question templates attached to a specific job."""

    job = models.ForeignKey("Job", on_delete=models.CASCADE, related_name="screening_templates")
    category = models.CharField(max_length=20, choices=QuestionCategory.choices)
    base_question = models.TextField(
        help_text="The core question to ask. The AI will adapt this dynamically."
    )
    order = models.PositiveIntegerField(default=0)
    requires_follow_up = models.BooleanField(
        default=True, help_text="Allow AI to ask a follow-up if answer is vague."
    )

    class Meta:
        ordering = ["order"]

    def __str__(self):
        return f"{self.job.title} - Q{self.order}: {self.category}"



class AvailabilitySlot(models.Model):
    """Time slots predefined by the employer or recruiter."""

    employer = models.ForeignKey(
        EmployerProfile, on_delete=models.CASCADE, related_name="availability_slots"
    )
    start_time = models.DateTimeField()
    end_time = models.DateTimeField()
    is_booked = models.BooleanField(default=False)

    class Meta:
        ordering = ["start_time"]

    def __str__(self):
        return f"{self.employer.company_name}: {self.start_time.strftime('%Y-%m-%d %H:%M')} - Booked: {self.is_booked}"


class InterviewSchedule(models.Model):
    """The actual booked interview attached to an application."""

    class ScheduleStatus(models.TextChoices):
        SCHEDULED = "SCHEDULED", "Scheduled"
        RESCHEDULED = "RESCHEDULED", "Rescheduled"
        COMPLETED = "COMPLETED", "Completed"
        CANCELED = "CANCELED", "Canceled"

    application = models.OneToOneField(
        "Application", on_delete=models.CASCADE, related_name="interview_schedule"
    )
    slot = models.OneToOneField(AvailabilitySlot, on_delete=models.SET_NULL, null=True, blank=True)
    status = models.CharField(
        max_length=20, choices=ScheduleStatus.choices, default=ScheduleStatus.SCHEDULED
    )

    meeting_link = models.URLField(blank=True, null=True, help_text="Zoom/Meet link if applicable")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Interview for {self.application.candidate.user.email} at {self.slot.start_time}"


class InterviewReminderLog(models.Model):
    """Tracks automated reminders to prevent duplicate sends and log failures."""

    class ReminderType(models.TextChoices):
        TWENTY_FOUR_HOUR = "24H", "24 Hours Before"
        ONE_HOUR = "1H", "1 Hour Before"
        MANUAL = "MANUAL", "Manual Ad-Hoc"

    class Status(models.TextChoices):
        SENT = "SENT", "Sent Successfully"
        FAILED = "FAILED", "Failed"

    schedule = models.ForeignKey(
        "InterviewSchedule", on_delete=models.CASCADE, related_name="reminders"
    )
    reminder_type = models.CharField(max_length=10, choices=ReminderType.choices)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.SENT)
    sent_at = models.DateTimeField(auto_now_add=True)
    error_message = models.TextField(blank=True, null=True)

    class Meta:
        # Ensure a specific reminder type is only sent once per interview
        unique_together = ("schedule", "reminder_type")

    def __str__(self):
        return f"{self.reminder_type} Reminder for {self.schedule.id} - {self.status}"


class CandidateReport(models.Model):
    """Stores the final aggregated AI insights for a candidate's application."""

    application = models.OneToOneField(
        "Application", on_delete=models.CASCADE, related_name="report"
    )

    # Aggregated Scores
    overall_score = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)

    # LLM Generated Insights
    summary = models.TextField(help_text="Executive summary of the candidate's performance.")
    strengths = models.JSONField(default=list, help_text="Array of key strengths.")
    risks = models.JSONField(default=list, help_text="Array of potential risks or weaknesses.")

    generated_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"AI Report - {self.application.candidate.user.email}"


class AuditLog(models.Model):
    """Immutable record of critical user and system actions for compliance."""

    user = models.ForeignKey(
        User,  # Adjust based on where your CustomUser lives
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    action = models.CharField(
        max_length=255, help_text="e.g., 'GENERATED_AI_REPORT', 'FAILED_LOGIN'"
    )
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    target_object_id = models.CharField(max_length=50, null=True, blank=True)
    details = models.JSONField(
        default=dict,
        help_text="Additional context like previous state or API responses.",
    )
    timestamp = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.action} by {self.user} at {self.timestamp}"
