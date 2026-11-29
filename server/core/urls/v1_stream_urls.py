from django.urls import path, re_path
from core.views import stream_views

urlpatterns = [
    path('resolve-node/<uuid:node_id>/', stream_views.resolve_node_stream_view, name='v1-stream-resolve-node'),
    re_path(r'^m/(?P<token>[^/]+?)\.m3u8/?$', stream_views.v1_stream_manifest_proxy, name='v1-stream-manifest'),
    re_path(r'^s/(?P<token>[^/]+?)\.ts/?$', stream_views.v1_stream_segment_proxy, name='v1-stream-segment-ts'),
    re_path(r'^s/(?P<token>[^/]+?)\.m4s/?$', stream_views.v1_stream_segment_proxy, name='v1-stream-segment-m4s'),
    re_path(r'^s/(?P<token>[^/]+?)/?$', stream_views.v1_stream_segment_proxy, name='v1-stream-segment'),
]
