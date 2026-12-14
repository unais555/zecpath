
from django.db import transaction
from django.db.models.signals import post_save, pre_save
from django.dispatch import receiver

from .models import (
    AIInterviewSession,
    Application,
    NotificationLog,
)
from .tasks import send_async_email
from .services.interview_invitation_service import (
    build_interview_invitation_url,
)


@receiver(pre_save, sender=Application)
def cache_previous_application_status(sender, instance, **kwargs):

    if instance.pk:
        instance._previous_status = (
            Application.objects
            .filter(pk=instance.pk)
            .values_list("status", flat=True)
            .first()
        )
    else:
        instance._previous_status = None


@receiver(post_save, sender=Application)
def trigger_application_notifications(
    sender,
    instance,
    created,
    **kwargs,
):

    candidate_user = instance.candidate.user
    candidate_email = candidate_user.email
    job_title = instance.job.title

    context = {
        "candidate_name": (
            candidate_user.get_full_name() or candidate_email
        ),
        "job_title": job_title,
        "company_name": instance.job.employer.company_name,
        "application_date": instance.applied_at.strftime("%d %B %Y"),
    }

    # Application received notification.
    if created:

        subject = f"Application Received: {job_title}"

        log = NotificationLog.objects.create(
            recipient=candidate_email,
            subject=subject,
            event_type="APPLIED",
            status="PENDING",
        )

        transaction.on_commit(
            lambda: send_async_email.delay(
                log.id,
                recipient_email=candidate_email,
                subject=subject,
                template_name="application_received",
                context=context,
                event_type="APPLIED",
            )
        )

        return

    previous_status = getattr(
        instance,
        "_previous_status",
        None,
    )

    if previous_status == instance.status:
        return

    # Candidate shortlisted.
    if instance.status == Application.ApplicationStatus.SHORTLISTED:

        # Create an interview session if one does not exist.
        interview_session, session_created = (
            AIInterviewSession.objects.get_or_create(
                application=instance,
            )
        )

        # Generate the signed browser interview URL.
        invitation_url = build_interview_invitation_url(
            interview_session,
        )

        # Add the invitation URL to the email context.
        context["invitation_url"] = invitation_url

        subject = (
            f"Great news! You've been shortlisted for {job_title}"
        )

        log = NotificationLog.objects.create(
            recipient=candidate_email,
            subject=subject,
            event_type="SHORTLISTED",
            status="PENDING",
        )

        transaction.on_commit(
            lambda: send_async_email.delay(
                log.id,
                recipient_email=candidate_email,
                subject=subject,
                template_name="application_shortlisted",
                context=context,
                event_type="SHORTLISTED",
            )
        )

    # Candidate rejected.
    elif instance.status == Application.ApplicationStatus.REJECTED:

        subject = (
            f"Update regarding your application for {job_title}"
        )

        log = NotificationLog.objects.create(
            recipient=candidate_email,
            subject=subject,
            event_type="REJECTED",
            status="PENDING",
        )

        transaction.on_commit(
            lambda: send_async_email.delay(
                log.id,
                recipient_email=candidate_email,
                subject=subject,
                template_name="application_rejected",
                context=context,
                event_type="REJECTED",
            )
        )
