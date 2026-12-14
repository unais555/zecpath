# apps/jobs/link_scheduler.py
#
# Emails each candidate their interview link INTERVIEW_LINK_LEAD_MINUTES before
# the start, without Celery. One thread inside the web service wakes up every
# 60 seconds and calls send_due_links().
#
# Safe against double sending: send_due_links() claims each session with an
# atomic UPDATE on link_sent_at, so even if two copies run (for example during
# a deploy, or if Celery beat is also on) a candidate gets one email.
#
# Needs the web service to stay awake, so use a paid Render instance.

import logging
import threading
import time

logger = logging.getLogger(__name__)

_started = False
_lock = threading.Lock()


def _loop(interval_seconds):
    from django.db import close_old_connections

    from apps.jobs.services.interview_scheduling_service import send_due_links

    # Let the server finish starting before the first run.
    time.sleep(20)

    while True:
        try:
            result = send_due_links()
            if result:
                logger.info("Interview link run: %s", result)
        except Exception:
            # Never let one failure (database restart, SMTP outage) kill the loop.
            logger.exception("Interview link run failed; will retry next cycle.")
        finally:
            close_old_connections()
        time.sleep(interval_seconds)


def start(interval_seconds=60):
    """Start the loop once per process. Calling it again does nothing."""
    global _started
    with _lock:
        if _started:
            return False
        _started = True
    threading.Thread(
        target=_loop,
        args=(interval_seconds,),
        name="interview-link-scheduler",
        daemon=True,
    ).start()
    logger.info("Interview link scheduler started (every %ss).", interval_seconds)
    return True