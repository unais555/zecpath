# apps/jobs/consumers.py

import asyncio
import json
import logging
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlencode

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer
from django.conf import settings
from django.urls import reverse
from django.utils import timezone

from apps.jobs.models import AIInterviewSession
from apps.jobs.services.ai_bridge_service import AIBridgeService
from apps.jobs.services.browser_audio_service import BrowserAudioService
from apps.jobs.services.interview_scheduling_service import join_state_payload

logger = logging.getLogger(__name__)

MAX_AUDIO_SIZE = 10 * 1024 * 1024  # 10 MB

# Close codes (the browser sees these in CloseEvent.code)
CLOSE_INVALID_LINK = 4001
CLOSE_COMPLETED = 4004
CLOSE_TIME_LIMIT = 4005
CLOSE_TOO_EARLY = 4006
CLOSE_MISSED = 4007
CLOSE_CANCELLED = 4008

# join_state_payload() states that stop a candidate from joining right now.
BLOCKED_STATES = {
    "too_early": CLOSE_TOO_EARLY,
    "missed": CLOSE_MISSED,
    "cancelled": CLOSE_CANCELLED,
}


class CandidateInterviewConsumer(AsyncWebsocketConsumer):
    """
    Authenticated by JWTAuthMiddleware: either a signed invitation token
    (?invitation_token=...) or a JWT (?token=...). The resulting user must
    own the session in the URL.
    """

    async def connect(self):
        self.session_id = int(self.scope["url_route"]["kwargs"]["session_id"])
        params = parse_qs(self.scope.get("query_string", b"").decode())
        self.invitation_token = params.get("invitation_token", [None])[0]

        self.audio_chunks = []
        self.audio_size = 0
        self.is_processing = False
        self.is_recording = False

        # Accept first so the browser can read our custom close codes.
        await self.accept()

        # JWTAuthMiddleware has already turned a valid invitation token (or
        # JWT) into scope["user"]; here we only confirm that this user owns
        # the session in the URL.
        user = self.scope.get("user")
        if not user or not user.is_authenticated:
            await self.close(code=CLOSE_INVALID_LINK)
            return

        session = await self.get_authorized_session(user.id)
        if session is None:
            await self.close(code=CLOSE_INVALID_LINK)
            return

        if session.is_completed:
            await self.close(code=CLOSE_COMPLETED)
            return

        # Scheduled interviews: refuse early, late or cancelled joins. The
        # frontend gets the details (opens_at, server_time...) in the event.
        join = join_state_payload(session)
        if join["state"] in BLOCKED_STATES:
            await self.send(text_data=json.dumps({"event": "cannot_join", **join}))
            await self.close(code=BLOCKED_STATES[join["state"]])
            return

        if not await self.mark_started_and_check_limit():
            await self.send_event("interview_timeout")
            await self.close(code=CLOSE_TIME_LIMIT)
            return

        logger.info("Interview connected. Session ID: %s", self.session_id)

        await self.send_event("preparing")

        try:
            state = await self.load_current_question()

            if state is None:
                await self.send_event("interview_completed")
                await self.close(code=CLOSE_COMPLETED)
                return

            audio_url = await asyncio.to_thread(
                self.synthesize_sync, state["question"]
            )

        except Exception:
            logger.exception(
                "Failed to start interview for session %s", self.session_id
            )
            await self.send_error(
                "Unable to start the interview. Please reconnect."
            )
            await self.close(code=1011)
            return

        await self.send(text_data=json.dumps({
            "event": "interview_resumed" if state["resumed"] else "interview_started",
            "question": state["question"],
            "question_number": state["number"],
            "total_questions": state["total"],
            "audio_url": audio_url,
        }))

    async def disconnect(self, close_code):
        self.audio_chunks = []
        self.audio_size = 0
        self.is_recording = False

        logger.info(
            "Interview disconnected. Session ID: %s, close code: %s",
            getattr(self, "session_id", None),
            close_code,
        )

    async def receive(self, text_data=None, bytes_data=None):

        if self.is_processing:
            await self.send_error("Please wait until the current audio is processed.")
            return

        if bytes_data is not None:

            if not self.is_recording:
                await self.send_error("Please start audio recording before sending audio.")
                return

            new_size = self.audio_size + len(bytes_data)

            if new_size > MAX_AUDIO_SIZE:
                self.audio_chunks = []
                self.audio_size = 0
                self.is_recording = False
                await self.send_error("Audio exceeds the maximum allowed size of 10 MB.")
                return

            self.audio_chunks.append(bytes_data)
            self.audio_size = new_size
            return

        if not text_data:
            return

        try:
            data = json.loads(text_data)
        except json.JSONDecodeError:
            await self.send_error("Invalid JSON message.")
            return

        if not isinstance(data, dict):
            await self.send_error("Invalid JSON message.")
            return

        event = data.get("event")

        if event == "start_audio":

            if self.is_recording:
                await self.send_error("Audio recording is already in progress.")
                return

            self.audio_chunks = []
            self.audio_size = 0
            self.is_recording = True
            await self.send_event("audio_recording_started")

        elif event == "end_audio":

            if not self.is_recording:
                await self.send_error("No audio recording is currently active.")
                return

            self.is_recording = False

            if not self.audio_chunks:
                await self.send_error("No audio received.")
                return

            audio_bytes = b"".join(self.audio_chunks)
            self.audio_chunks = []
            self.audio_size = 0

            self.is_processing = True
            try:
                await self.process_candidate_audio(audio_bytes)
            finally:
                self.is_processing = False

        else:
            await self.send_error("Unknown event.")

    # ------------------------------------------------------------------
    # Processing
    # ------------------------------------------------------------------

    async def process_candidate_audio(self, audio_bytes):

        await self.send_event("processing_started")

        try:
            output_path = BrowserAudioService(self.session_id).get_output_path()

            result = await asyncio.to_thread(
                self.process_audio_sync, audio_bytes, output_path
            )

            audio_filename = Path(result["audio_path"]).name

            await self.send(text_data=json.dumps({
                "event": "ai_response",
                "transcript": result["transcript"],
                "response_text": result["response_text"],
                "is_complete": result["is_complete"],
                "audio_filename": audio_filename,
                "audio_url": self.build_audio_url(audio_filename),
            }))

        except Exception:
            logger.exception(
                "Audio processing failed for session %s", self.session_id
            )
            await self.send_error("Unable to process your audio. Please try again.")

    def process_audio_sync(self, audio_bytes, output_path):
        bridge = AIBridgeService(session_id=self.session_id)
        return bridge.process_audio_bytes(
            audio_bytes=audio_bytes,
            output_path=output_path,
        )

    def synthesize_sync(self, text):
        """Speak arbitrary text (used for the first / resumed question)."""
        output_path = BrowserAudioService(self.session_id).get_output_path()
        bridge = AIBridgeService(session_id=self.session_id)
        generated = bridge.speak(text, output_path)
        return self.build_audio_url(Path(generated).name)

    def build_audio_url(self, audio_filename):
        url = reverse(
            "interview-audio",
            kwargs={"session_id": self.session_id, "filename": audio_filename},
        )
        if self.invitation_token:
            url = f"{url}?{urlencode({'invitation_token': self.invitation_token})}"
        return url

    # ------------------------------------------------------------------
    # Database helpers
    # ------------------------------------------------------------------

    @database_sync_to_async
    def get_authorized_session(self, user_id):
        return AIInterviewSession.objects.filter(
            id=self.session_id,
            application__candidate__user_id=user_id,
        ).first()

    @database_sync_to_async
    def mark_started_and_check_limit(self):
        """
        Sets started_at on first connect. On later connects, enforces the
        overall time limit and closes out the session if it was exceeded.
        """
        session = AIInterviewSession.objects.get(id=self.session_id)

        if session.started_at is None:
            session.started_at = timezone.now()
            session.save(update_fields=["started_at"])
            return True

        limit = timedelta(minutes=getattr(settings, "INTERVIEW_MAX_MINUTES", 45))

        if timezone.now() - session.started_at <= limit:
            return True

        session.is_completed = True
        session.ended_at = timezone.now()
        session.save(update_fields=["is_completed", "ended_at"])
        return False

    @database_sync_to_async
    def load_current_question(self):
        from apps.jobs.services.ai_flow_manager import AIFlowManager

        flow = AIFlowManager(self.session_id)
        question = flow.initialize_interview()  # generates questions on first call

        if not question:
            return None

        index = flow.session.current_question_index

        return {
            "question": question.question_text,
            "number": index + 1,
            "total": flow.session.questions.count(),
            # True when the candidate is reconnecting mid-interview.
            "resumed": index > 0 or bool(flow.session.pending_answer_text),
        }

    # ------------------------------------------------------------------
    # Messaging helpers
    # ------------------------------------------------------------------

    async def send_event(self, event):
        await self.send(text_data=json.dumps({"event": event}))

    async def send_error(self, message):
        await self.send(text_data=json.dumps({"event": "error", "message": message}))