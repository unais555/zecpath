"""
URL configuration for zecpath project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import (
    SpectacularAPIView,
    SpectacularRedocView,
    SpectacularSwaggerView,
)
from apps.jobs.views import (
    voice_webhook_view,
    voice_status_callback_view
)
from apps.jobs.views_vonage import (
    vonage_answer_view,
    vonage_input_view,
    vonage_event_view,
    vonage_fallback_view,
)

urlpatterns = [
    path("admin/", admin.site.urls),
    path("silk/", include("silk.urls", namespace="silk")),
    path("", include("apps.users.urls")),
    path("", include("apps.jobs.urls")),
    path("payments/", include("apps.payments.urls")),
    # API Documentation
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path(
        "api/docs/",
        SpectacularSwaggerView.as_view(url_name="schema"),
        name="swagger-ui",
    ),
    path("api/redoc/", SpectacularRedocView.as_view(url_name="schema"), name="redoc"),

    #twilio webhook
    path("api/voice/webhook/<int:call_log_id>/", voice_webhook_view, name="voice-webhook"),
    path("api/voice/status/<int:call_log_id>/", voice_status_callback_view, name="voice-status"),

    #vonage webhook
    path(
        "api/vonage/answer/",
        vonage_answer_view,
        name="vonage-answer",
    ),
    path(
        "api/vonage/event/",
        vonage_event_view,
        name="vonage-event",
    ),
    path(
        "api/vonage/input/",
        vonage_input_view,
        name="vonage-input",
    ),
    path(
        "api/vonage/fallback/",
        vonage_fallback_view,
        name="vonage-fallback",
    ),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
