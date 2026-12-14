# apps/jobs/services/interview_scheduling_service.py
#
# Scheduling, invitation links and the "can this candidate join now?" rules.
#
# Flow:
#   1. schedule_interview()  -> saves the time, emails a CONFIRMATION (no link)
#   2. send_due_links()      -> run every minute by Celery beat; emails the
#                               personal LINK INTERVIEW_LINK_LEAD_MINUTES
#                               (default 30) before the start
#   3. join_state_payload()  -> used by the join endpoint and the WebSocket to
#                               decide whether the candidate may enter now
#
# Model and token-validator imports are done inside functions so the pure logic
# here can be tested without a full Django project.

import logging
from datetime import timedelta
from urllib.parse import quote
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core import signing
from django.core.mail import send_mail
from django.utils import timezone

logger = logging.getLogger(__name__)


# ----------------------------------------------------------------------
# Settings helpers
# ----------------------------------------------------------------------

def _lead_minutes():
    """How long before the start the link email is sent."""
    return getattr(settings, "INTERVIEW_LINK_LEAD_MINUTES", 30)


def _early_minutes():
    """How long before the start the interview room opens."""
    return getattr(settings, "INTERVIEW_JOIN_EARLY_MINUTES", 10)


def _grace_minutes():
    """How long after the start a candidate may still begin."""
    return getattr(settings, "INTERVIEW_JOIN_GRACE_MINUTES", 60)


def _max_minutes():
    return getattr(settings, "INTERVIEW_MAX_MINUTES", 45)


def _display_tz():
    return ZoneInfo(getattr(settings, "INTERVIEW_DISPLAY_TZ", "Asia/Kolkata"))


# ----------------------------------------------------------------------
# Token and link
# ----------------------------------------------------------------------

def create_invitation_token(session):
    """
    Signed token in the format JWTAuthMiddleware already understands:
    payload = session_id, application_id, candidate_user_id, signed with
    AI_INTERVIEW_INVITATION_SALT.

    The result is checked with your own validate_interview_invitation_token,
    so an incompatible format fails here instead of at the candidate's door.
    """
    payload = {
        "session_id": session.id,
        "application_id": session.application_id,
        "candidate_user_id": session.application.candidate.user_id,
    }

    token = signing.dumps(
        payload,
        salt=settings.AI_INTERVIEW_INVITATION_SALT,
        compress=True,
    )

    from apps.jobs.services.interview_invitation_service import (
        validate_interview_invitation_token,
    )

    try:
        checked = validate_interview_invitation_token(token)
    except Exception as exc:
        raise RuntimeError(
            "The generated token was rejected by validate_interview_invitation_token. "
            "Use that module's own token generator instead."
        ) from exc

    if not isinstance(checked, dict) or checked.get("session_id") != session.id:
        raise RuntimeError("The generated token does not round-trip correctly.")

    return token


def build_join_link(token):
    """
    {AI_INTERVIEW_FRONTEND_URL}?token=<token>
    The page at that URL calls GET /interviews/join/?token=... to learn the state.
    """
    base = settings.AI_INTERVIEW_FRONTEND_URL
    separator = "&" if "?" in base else "?"
    return f"{base}{separator}token={quote(token, safe='')}"


def format_when(moment):
    local = moment.astimezone(_display_tz())
    return local.strftime("%A, %d %B %Y at %I:%M %p %Z")


# ----------------------------------------------------------------------
# Join rules
# ----------------------------------------------------------------------

def join_state_payload(session, now=None):
    """
    JSON-safe description of whether the candidate may join right now.

    state is one of:
      completed   the interview is finished
      cancelled   the employer cancelled the schedule
      in_progress already started; may reconnect until the time limit
      timed_out   started, but the overall time limit has passed
      too_early   before the join window opens
      missed      the join window closed without the interview starting
      open        may start now (also used when no time was scheduled)
    """
    now = now or timezone.now()

    opens_at = closes_at = None
    if session.scheduled_at:
        opens_at = session.scheduled_at - timedelta(minutes=_early_minutes())
        closes_at = session.scheduled_at + timedelta(minutes=_grace_minutes())

    if session.is_completed:
        state = "completed"
    elif session.invitation_cancelled_at:
        state = "cancelled"
    elif session.started_at:
        limit = session.started_at + timedelta(minutes=_max_minutes())
        state = "in_progress" if now <= limit else "timed_out"
    elif opens_at and now < opens_at:
        state = "too_early"
    elif closes_at and now > closes_at:
        state = "missed"
    else:
        state = "open"

    def iso(value):
        return value.isoformat() if value else None

    return {
        "state": state,
        "scheduled_at": iso(session.scheduled_at),
        "opens_at": iso(opens_at),
        "closes_at": iso(closes_at),
        "server_time": now.isoformat(),
    }


def link_is_due(session, now=None):
    """True when the link email should go out now and has not gone out yet."""
    now = now or timezone.now()

    if not session.scheduled_at:
        return False
    if (
        session.link_sent_at
        or session.invitation_cancelled_at
        or session.is_completed
        or session.started_at
    ):
        return False

    send_from = session.scheduled_at - timedelta(minutes=_lead_minutes())
    send_until = session.scheduled_at + timedelta(minutes=_grace_minutes())
    return send_from <= now <= send_until


# ----------------------------------------------------------------------
# Emails
# ----------------------------------------------------------------------

def _first_name(application):
    return getattr(application.candidate.user, "first_name", "") or "there"


def _send(application, subject, body):
    """Returns True if the mail backend accepted the message."""
    try:
        send_mail(
            subject=subject,
            message=body,
            from_email=None,  # DEFAULT_FROM_EMAIL
            recipient_list=[application.candidate.user.email],
            fail_silently=False,
        )
        return True
    except Exception:
        logger.exception("Failed to send interview email for application %s", application.id)
        return False


def send_confirmation_email(application, when):
    """Sent when the interview is scheduled. Contains the time, not the link."""
    job_title = getattr(application.job, "title", "the open position")

    body = (
        f"Hello {_first_name(application)},\n\n"
        f"Congratulations, you have been shortlisted for {job_title}.\n\n"
        f"Your AI voice interview is scheduled for:\n"
        f"    {format_when(when)}\n\n"
        f"We will email your personal interview link {_lead_minutes()} minutes "
        f"before the start. Please keep an eye on your inbox at that time.\n\n"
        f"What you need:\n"
        f"  - A laptop or phone with Chrome, Edge, Safari or Firefox\n"
        f"  - A working microphone and speakers or headphones\n"
        f"  - A quiet room and a stable internet connection\n\n"
        f"The interview takes up to {_max_minutes()} minutes.\n"
    )
    return _send(application, f"Interview scheduled for {job_title}: {format_when(when)}", body)


def send_link_email(application, when, link):
    """Sent shortly before the start. Contains the personal link."""
    job_title = getattr(application.job, "title", "the open position")

    body = (
        f"Hello {_first_name(application)},\n\n"
        f"Your interview for {job_title} starts at {format_when(when)}.\n\n"
        f"Open your personal link now. You can check your microphone and "
        f"speakers first, and the interview room opens {_early_minutes()} "
        f"minutes before the start:\n"
        f"{link}\n\n"
        f"The interview takes up to {_max_minutes()} minutes. The link is "
        f"personal, so please do not share it.\n"
    )
    return _send(application, f"Your interview link: starts {format_when(when)}", body)


# ----------------------------------------------------------------------
# Scheduling
# ----------------------------------------------------------------------

def schedule_interview(application, when, created_by=None):
    """
    Create or update the interview session for an application, set its time,
    and email a confirmation. If the interview starts within the link lead
    time already, the link is emailed immediately as well.

    Raises ValueError for problems the employer can fix (past time, interview
    already done or started).
    """
    now = timezone.now()

    if when <= now:
        raise ValueError("The interview time must be in the future.")

    from apps.jobs.models import AIInterviewSession

    session, _ = AIInterviewSession.objects.get_or_create(
        application=application,
        defaults={
            "triggered_by": created_by,
            "trigger_reason": "Scheduled by employer",
        },
    )
    session.application = application  # already loaded, avoids extra queries

    if session.is_completed:
        raise ValueError("This interview has already been completed.")
    if session.started_at:
        raise ValueError("This interview has already started and cannot be rescheduled.")

    session.scheduled_at = when
    session.invitation_cancelled_at = None
    session.link_sent_at = None  # a new time gets a fresh link email
    session.save(update_fields=["scheduled_at", "invitation_cancelled_at", "link_sent_at"])

    confirmation_emailed = send_confirmation_email(application, when)
    if confirmation_emailed:
        session.invitation_sent_at = timezone.now()
        session.save(update_fields=["invitation_sent_at"])

    # Scheduled for less than the lead time from now: no point waiting.
    link_sent_now = False
    if link_is_due(session, now):
        link_sent_now = _deliver_link(session)

    result = {
        "session_id": session.id,
        "scheduled_at": when,
        "confirmation_emailed": confirmation_emailed,
        "link_sent_now": link_sent_now,
    }

    if settings.DEBUG:
        # For local testing only: the link that WILL be emailed later.
        result["link"] = build_join_link(create_invitation_token(session))

    return result


def _deliver_link(session):
    """
    Email the personal link once. The row is claimed first with an atomic
    UPDATE, so two overlapping beat ticks can never send it twice. If the
    email fails, the claim is released and the next tick retries.
    """
    from apps.jobs.models import AIInterviewSession

    claimed = AIInterviewSession.objects.filter(
        pk=session.pk, link_sent_at__isnull=True
    ).update(link_sent_at=timezone.now())

    if not claimed:
        return False

    try:
        token = create_invitation_token(session)
        sent = send_link_email(session.application, session.scheduled_at, build_join_link(token))
    except Exception:
        logger.exception("Could not prepare interview link for session %s", session.pk)
        sent = False

    if not sent:
        AIInterviewSession.objects.filter(pk=session.pk).update(link_sent_at=None)

    return sent


def send_due_links(now=None):
    """
    Called every minute by Celery beat. Emails the personal link to every
    candidate whose interview starts within the lead time. Returns how many
    links were sent.
    """
    from apps.jobs.models import AIInterviewSession

    now = now or timezone.now()

    due = (
        AIInterviewSession.objects
        .select_related("application__job", "application__candidate__user")
        .filter(
            scheduled_at__isnull=False,
            scheduled_at__lte=now + timedelta(minutes=_lead_minutes()),
            scheduled_at__gte=now - timedelta(minutes=_grace_minutes()),
            link_sent_at__isnull=True,
            invitation_cancelled_at__isnull=True,
            is_completed=False,
            started_at__isnull=True,
        )
    )

    sent = 0
    for session in due:
        if link_is_due(session, now) and _deliver_link(session):
            sent += 1

    if sent:
        logger.info("Sent %s interview link(s).", sent)
    return sent


def cancel_schedule(session):
    if session.is_completed:
        raise ValueError("This interview has already been completed.")

    session.invitation_cancelled_at = timezone.now()
    session.save(update_fields=["invitation_cancelled_at"])