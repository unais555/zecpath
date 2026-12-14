
from django.urls import re_path

from apps.jobs.consumers import CandidateInterviewConsumer


websocket_urlpatterns = [
    re_path(
        r"ws/interview/(?P<session_id>\d+)/$",
        CandidateInterviewConsumer.as_asgi(),
    ),
]
