from django.urls import path
from django.views.generic import TemplateView

from .views import (
    ApplyJobAPIView,
    CandidateApplicationHistoryAPIView,
    CandidateApplicationTimelineAPIView,
    CandidateJobRecommendationsAPIView,
    CandidateReportAPIView,
    CandidateSavedJobsAPIView,
    EmployerAnalyticsAPIView,
    EmployerApplicantListAPIView,
    EmployerApplicationOverrideAPIView,
    EmployerApplicationStatusAPIView,
    EmployerJobDetailAPIView,
    EmployerJobListCreateAPIView,
    InterviewReminderAPIView,
    JobAnalyticsAPIView,
    PremiumAnalyticsAPIView,
    PublicJobListAPIView,
    RetrieveInterviewResultsAPIView,
    SubmitAnswerAPIView,
    CandidateInterviewAudioAPIView,
    InterviewJoinInfoAPIView,
    ScheduleInterviewsAPIView,
    CancelInterviewScheduleAPIView,
)

urlpatterns = [
    path("employer/jobs/", EmployerJobListCreateAPIView.as_view(), name="employer_jobs"),
    path(
        "employer/jobs/<int:pk>/",
        EmployerJobDetailAPIView.as_view(),
        name="employer_job_detail",
    ),
    path("jobs/", PublicJobListAPIView.as_view(), name="public_job_list"),
    path("jobs/<int:job_id>/apply/", ApplyJobAPIView.as_view(), name="apply_job"),
    path(
        "candidate/applications/",
        CandidateApplicationHistoryAPIView.as_view(),
        name="candidate_applications",
    ),
    path(
        "employer/applications/<int:pk>/status/",
        EmployerApplicationStatusAPIView.as_view(),
        name="employer_update_status",
    ),
    path(
        "employer/applicants/<int:job_id>/",
        EmployerApplicantListAPIView.as_view(),
        name="employer_applicants",
    ),
    path(
        "employer/analytics/",
        EmployerAnalyticsAPIView.as_view(),
        name="employer_analytics",
    ),
    path("candidate/saved-jobs/", CandidateSavedJobsAPIView.as_view(), name="saved_jobs"),
    path(
        "candidate/applications/<int:app_id>/timeline/",
        CandidateApplicationTimelineAPIView.as_view(),
        name="application_timeline",
    ),
    path(
        "candidate/recommendations/",
        CandidateJobRecommendationsAPIView.as_view(),
        name="job_recommendations",
    ),
    path(
        "applications/<int:pk>/override/",
        EmployerApplicationOverrideAPIView.as_view(),
        name="employer-application-override",
    ),
    path(
        "interviews/questions/<int:question_id>/submit-answer/",
        SubmitAnswerAPIView.as_view(),
        name="submit-answer",
    ),
    path(
        "interviews/<int:session_id>/results/",
        RetrieveInterviewResultsAPIView.as_view(),
        name="interview-results",
    ),
    path(
        "interviews/<int:schedule_id>/reminders/",
        InterviewReminderAPIView.as_view(),
        name="interview-reminders",
    ),
    path(
        "applications/<int:application_id>/report/",
        CandidateReportAPIView.as_view(),
        name="candidate-report",
    ),
    path(
        "jobs/<int:job_id>/analytics/",
        JobAnalyticsAPIView.as_view(),
        name="job-analytics",
    ),
    path(
        "employer/analytics/premium/",
        PremiumAnalyticsAPIView.as_view(),
        name="premium-analytics",
    ),
    path(
        "interviews/<int:session_id>/audio/<str:filename>/",
        CandidateInterviewAudioAPIView.as_view(),
        name="interview-audio",
    ),
    path("interview/", TemplateView.as_view(template_name="interview/screening.html"),
         name="interview-page"),
    path("interviews/join/", InterviewJoinInfoAPIView.as_view(), name="interview-join"),
    path("interviews/<int:session_id>/cancel-schedule/",
         CancelInterviewScheduleAPIView.as_view(), name="interview-cancel-schedule"),
    path("employer/interviews/schedule/", ScheduleInterviewsAPIView.as_view(),
         name="employer-schedule-interviews"),

]
