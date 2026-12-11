from django.urls import path

from page import views

urlpatterns = [
    path("", views.index),
    path("healthz", views.healthz),
    path("api/state", views.state),
    path("api/calls", views.calls),
    path("api/calls/start", views.call_start),
    path("api/calls/<str:call_id>", views.call_detail),
    path("api/calls/<str:call_id>/turn", views.call_turn),
    path("api/calls/<str:call_id>/end", views.call_end),
    path("api/preferences", views.preferences),
    path("api/numbers", views.numbers),
    path("api/job/run", views.job_run),
]
