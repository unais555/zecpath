# apps/jobs/services/invitation_service.py

import logging
import secrets
from datetime import timedelta

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone

from apps.jobs.models import AIInterviewInvitation, AIInterviewSession

logger = logging.getLogger(__name__)


def _ttl():
    return timedelta(hours=getattr(settings, "INTERVIEW_INVITE_TTL_HOURS", 72))


@transaction.atomic
def create_invitation(application, created_by=None):
    """
    Create (or reuse) the interview session for an application and issue a
    fresh invitation. Any earlier unused links for the session are revoked.

    Returns (invitation, raw_token). The raw token cannot be recovered later.
    Raises ValueError if the interview is already completed.
    """
    session, _ = AIInterviewSession.objects.get_or_create(
        application=application,
        defaults={
            "triggered_by": created_by,
            "trigger_reason": (
                "Manual invite" if created_by else "System Auto-Trigger: ATS Score >= 70"
            ),
        },
    )

    if session.is_completed:
        raise ValueError("This interview has already been completed.")

    now = timezone.now()
    session.invitations.filter(revoked_at__isnull=True).update(revoked_at=now)

    raw_token = secrets.token_urlsafe(32)  # 256 bits of randomness

    invitation = AIInterviewInvitation.objects.create(
        session=session,
        token_hash=AIInterviewInvitation.hash_token(raw_token),
        expires_at=now + _ttl(),
        created_by=created_by,
    )
    return invitation, raw_token


def build_link(raw_token):
    base = settings.INTERVIEW_FRONTEND_URL.rstrip("/")
    return f"{base}/interview/{raw_token}/"


def validate_token(raw_token, session_id=None):
    """
    Return the active invitation for this token, or None.
    Does NOT check whether the interview is completed; callers decide that
    (the audio endpoint must still serve the final goodbye message).
    """
    if not raw_token or len(raw_token) > 128:
        return None

    invitation = (
        AIInterviewInvitation.objects
        .select_related("session", "session__application", "session__application__job")
        .filter(token_hash=AIInterviewInvitation.hash_token(raw_token))
        .first()
    )

    if invitation is None or not invitation.is_active:
        return None

    if session_id is not None and invitation.session_id != int(session_id):
        return None

    return invitation


def touch(invitation):
    AIInterviewInvitation.objects.filter(pk=invitation.pk).update(
        last_used_at=timezone.now()
    )


def send_invitation_email(application, link, expires_at):
    """Returns True if the email was handed to the mail backend."""
    candidate_email = application.candidate.user.email
    job_title = getattr(application.job, "title", "the open position")

    body = (
        f"Hello,\n\n"
        f"You have been invited to an AI voice interview for {job_title}.\n\n"
        f"Open this link on a laptop or phone with a working microphone:\n"
        f"{link}\n\n"
        f"The link expires on {expires_at:%d %b %Y, %H:%M %Z} and is personal "
        f"to you. Please do not share it.\n\n"
        f"Tips: use a quiet room and allow microphone access when asked.\n"
    )

    try:
        send_mail(
            subject=f"Your interview link for {job_title}",
            message=body,
            from_email=None,  # uses DEFAULT_FROM_EMAIL
            recipient_list=[candidate_email],
            fail_silently=False,
        )
        return True
    except Exception:
        logger.exception("Failed to send interview invitation email.")
        return False
