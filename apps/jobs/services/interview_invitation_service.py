
from django.conf import settings
from django.core import signing
from urllib.parse import urlencode


def generate_interview_invitation_token(session):
    """
    Generate a secure invitation token for a candidate.

    The token contains:
    - Interview session ID
    - Application ID
    - Candidate user ID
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

    return token


def validate_interview_invitation_token(token):
    """
    Validate an interview invitation token.

    Returns the decoded payload if valid.
    Raises an exception if invalid or expired.
    """

    payload = signing.loads(
        token,
        salt=settings.AI_INTERVIEW_INVITATION_SALT,
        max_age=settings.AI_INTERVIEW_INVITATION_MAX_AGE,
    )

    return payload


def build_interview_invitation_url(session):
    """
    Generate the browser interview URL containing
    the signed invitation token.
    """

    token = generate_interview_invitation_token(session)

    base_url = settings.AI_INTERVIEW_FRONTEND_URL.rstrip("/")

    query_string = urlencode({
        "invitation_token": token,
    })

    invitation_url = (
        f"{base_url}/{session.id}/?{query_string}"
    )

    return invitation_url