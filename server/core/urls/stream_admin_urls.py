from django.urls import path
from core.views import stream_views

# Admin/Editor upload & transcode Stream URLs (Core / All VPS only)
urlpatterns = [
    path('presigned-upload/', stream_views.create_presigned_upload, name="presigned-upload"),
    path('local-upload/', stream_views.local_upload_endpoint, name="local-upload"),
    path('transcode/<str:movie_id>/', stream_views.trigger_transcode_job, name="trigger-transcode"),
]
