from django.urls import path
from rest_framework_simplejwt.views import (
    TokenRefreshView,
)

from apps.users.views import ThrottledLoginView

from .admin_views import (
    AdminAuditLogAPIView,
    AdminModerateJobAPIView,
    AdminModerateUserAPIView,
    AdminPlatformStatsAPIView,
    AdminVerifyEmployerAPIView,
)
from .views import (
    # CandidateDashboardAPIView,
    CandidateProfileDetailAPIView,
    # EmployerDashboardAPIView,
    EmployerListAPIView,
    EmployerProfileDetailAPIView,
    LogoutAPIView,
    ResumeParseAndUploadAPIView,
    SignupAPIView,
)

urlpatterns = [
    path("auth/signup/", SignupAPIView.as_view(), name="signup"),
    path("auth/logout/", LogoutAPIView.as_view(), name="logout"),
    path("auth/login/", ThrottledLoginView.as_view(), name="login"),
    path("auth/refresh/", TokenRefreshView.as_view(), name="token_refresh"),
    # path(
    #     "dashboard/employer/",
    #     EmployerDashboardAPIView.as_view(),
    #     name="employer_dashboard",
    # ),
    # path(
    #     "dashboard/candidate/",
    #     CandidateDashboardAPIView.as_view(),
    #     name="candidate_dashboard",
    # ),
    path(
        "profile/employer/<int:pk>/",
        EmployerProfileDetailAPIView.as_view(),
        name="employer_profile_detail",
    ),
    path(
        "profile/candidate/<int:pk>/",
        CandidateProfileDetailAPIView.as_view(),
        name="candidate_profile_detail",
    ),
    path("api/admin/stats/", AdminPlatformStatsAPIView.as_view(), name="admin_stats"),
    path(
        "api/admin/employer/<int:profile_id>/verify/",
        AdminVerifyEmployerAPIView.as_view(),
        name="admin_verify_employer",
    ),
    path(
        "api/admin/users/<int:user_id>/block/",
        AdminModerateUserAPIView.as_view(),
        name="admin_block_user",
    ),
    path(
        "api/admin/jobs/<int:job_id>/remove/",
        AdminModerateJobAPIView.as_view(),
        name="admin_remove_job",
    ),
    path("api/admin/audit-logs/", AdminAuditLogAPIView.as_view(), name="admin_audit_logs"),
    path(
        "candidate/resume/parse/",
        ResumeParseAndUploadAPIView.as_view(),
        name="resume_parse_upload",
    ),
    path("employers/", EmployerListAPIView.as_view(), name="employer"),
]
