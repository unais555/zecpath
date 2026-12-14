
import re
from urllib.parse import parse_qs

from channels.db import database_sync_to_async
from django.contrib.auth import get_user_model
from django.core import signing
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.exceptions import InvalidToken, TokenError

from .models import AIInterviewSession
from .services.interview_invitation_service import (
    validate_interview_invitation_token,
)

User = get_user_model()


@database_sync_to_async
def get_user_from_jwt(token):
    if not token:
        return None

    try:
        jwt_auth = JWTAuthentication()
        validated_token = jwt_auth.get_validated_token(token)
        user = jwt_auth.get_user(validated_token)

        if not user.is_active:
            return None

        return user

    except (InvalidToken, TokenError, User.DoesNotExist):
        return None


@database_sync_to_async
def get_user_from_invitation_token(token, session_id):
    if not token or not session_id:
        return None

    try:
        payload = validate_interview_invitation_token(token)

        if not isinstance(payload, dict):
            return None

        if payload.get("session_id") != int(session_id):
            return None

        session = (
            AIInterviewSession.objects
            .select_related("application__candidate__user")
            .get(pk=session_id)
        )

        if payload.get("application_id") != session.application_id:
            return None

        candidate_user = session.application.candidate.user

        if payload.get("candidate_user_id") != candidate_user.id:
            return None

        if not candidate_user.is_active:
            return None

        return candidate_user

    except (
        signing.BadSignature,
        signing.SignatureExpired,
        AIInterviewSession.DoesNotExist,
        User.DoesNotExist,
        TypeError,
        ValueError,
    ):
        return None


class JWTAuthMiddleware:

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):

        query_string = scope.get("query_string", b"").decode()
        query_params = parse_qs(query_string)

        jwt_token = query_params.get("token", [None])[0]

        invitation_token = query_params.get(
            "invitation_token",
            [None],
        )[0]

        # Extract session ID directly from the WebSocket path.
        path = scope.get("path", "")

        match = re.fullmatch(
            r"/ws/interview/(\d+)/",
            path,
        )

        session_id = match.group(1) if match else None

        if invitation_token:

            scope["user"] = await get_user_from_invitation_token(
                invitation_token,
                session_id,
            )

        else:

            scope["user"] = await get_user_from_jwt(
                jwt_token
            )

        return await self.app(scope, receive, send)
