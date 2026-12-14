
"""
ASGI configuration for Zecpath.
Supports HTTP and authenticated WebSocket connections.
"""

import os

import logging
import threading
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "zecpath.settings")

from django.core.asgi import get_asgi_application

# Initialize Django before importing application routing.
django_asgi_app = get_asgi_application()

from channels.routing import ProtocolTypeRouter, URLRouter

from apps.jobs.middleware import JWTAuthMiddleware
from apps.jobs.routing import websocket_urlpatterns


application = ProtocolTypeRouter({
    "http": django_asgi_app,
    "websocket": JWTAuthMiddleware(
        URLRouter(websocket_urlpatterns)
    ),
})





def _warm_ai_models():
    try:
        from apps.jobs.services.ai_bridge_service import (
            get_kokoro_service,
            get_whisper_service,
        )

        get_whisper_service()
        get_kokoro_service()
        logging.getLogger(__name__).info("AI models preloaded.")
    except Exception:
        logging.getLogger(__name__).exception("AI model preload failed.")


threading.Thread(target=_warm_ai_models, daemon=True).start()

# Emails each candidate their interview link before the start time, without
# Celery (copy deploy/link_scheduler.py to apps/jobs/link_scheduler.py).
from django.conf import settings as _settings  # noqa: E402

if getattr(_settings, "RUN_LINK_SCHEDULER", False):
    from apps.jobs import link_scheduler  # noqa: E402

    link_scheduler.start()