"""
Comprehensive test suite for Track 1 (Streaming Server SSOT Backend)
and Track 2 (Ads Backend & Nginx Media Fix).
"""

import json
import uuid
from unittest.mock import patch, MagicMock

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from core.models import Movie, Episode, EpisodeServer, ServerNode, Advertisement, UserProfile
from core.cache_keys import (
    SERVER_NODES_VERSION_KEY,
    get_server_nodes_version,
    bump_server_nodes_version,
)
from core.services.server_resolver import ServerResolverService
from core.serializers import (
    build_episode_servers_payload,
    _annotate_group_servers_with_audio,
)


class Track1StreamingServerSSOTTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()

    def test_server_node_fields(self):
        node = ServerNode.objects.create(
            name="CDN HLS Singapore",
            code="cdn-sg-1",
            server_type="direct_hls",
            display_badge="VIP HLS",
            source_mode="direct",
            base_url="https://sg-cdn.meophim.vip/streams/",
            config_json={"headers": {"X-Custom": "1"}},
            priority=2,
            is_active=True,
            status="online",
        )
        self.assertEqual(node.code, "cdn-sg-1")
        self.assertEqual(node.server_type, "direct_hls")
        self.assertEqual(node.display_badge, "VIP HLS")
        self.assertEqual(node.source_mode, "direct")
        self.assertEqual(node.config_json.get("headers", {}).get("X-Custom"), "1")
        self.assertEqual(node.priority, 2)
        self.assertTrue(node.is_active)
        self.assertEqual(node.status, "online")

    def test_episode_server_model_fields(self):
        movie = Movie.objects.create(name="Phim Test Track 1", slug="phim-test-track-1")
        node = ServerNode.objects.create(name="HLS Node 1", server_type="direct_hls")
        ep_server = EpisodeServer.objects.create(
            movie=movie,
            server_node=node,
            server_name="HLS Primary",
            server_slug="hls-primary",
            m3u8_url="https://cdn.example.com/test.m3u8",
            embed_url="https://player.example.com/embed/test",
            priority=1,
        )
        self.assertEqual(ep_server.server_node, node)
        self.assertEqual(ep_server.server_slug, "hls-primary")
        self.assertEqual(ep_server.m3u8_url, "https://cdn.example.com/test.m3u8")
        self.assertEqual(ep_server.embed_url, "https://player.example.com/embed/test")

    def test_server_resolver_direct_hls(self):
        node = ServerNode.objects.create(
            name="Direct Node",
            server_type="direct_hls",
            display_badge="Fast HLS",
            base_url="https://cdn.meophim.vip/{slug}/ep-{ep}.m3u8",
            priority=1,
        )
        res = ServerResolverService.resolve_stream(
            server_node=node,
            movie_slug="dai-kiem-dao",
            episode_num=5,
        )
        self.assertTrue(res["success"])
        self.assertEqual(res["server_type"], "direct_hls")
        self.assertEqual(res["display_badge"], "Fast HLS")
        self.assertEqual(res["m3u8_url"], "https://cdn.meophim.vip/dai-kiem-dao/ep-5.m3u8")
        self.assertFalse(res["requires_resolve"])

    def test_server_resolver_embed_iframe(self):
        node = ServerNode.objects.create(
            name="Embed Node",
            server_type="embed_iframe",
            display_badge="VIP Embed",
            base_url="https://embed.provider.com/v/{slug}?ep={ep}",
            priority=3,
        )
        res = ServerResolverService.resolve_stream(
            server_node=node,
            movie_slug="avatar-2",
            episode_num=1,
        )
        self.assertTrue(res["success"])
        self.assertEqual(res["server_type"], "embed_iframe")
        self.assertEqual(res["embed_url"], "https://embed.provider.com/v/avatar-2?ep=1")
        self.assertFalse(res["requires_resolve"])

    def test_server_resolver_external_api_ssrf_blocking(self):
        # External API configured to localhost/127.0.0.1 must be rejected by SSRF protection
        node = ServerNode.objects.create(
            name="Local SSRF Node",
            server_type="external_api",
            base_url="http://127.0.0.1:8000/api/internal-stream",
            config_json={"endpoint": "http://127.0.0.1:8000/api/internal-stream"},
            priority=4,
        )
        res = ServerResolverService.resolve_stream(
            server_node=node,
            movie_slug="test-slug",
            episode_num=1,
        )
        self.assertFalse(res["success"])
        self.assertIn("SSRF_BLOCKED", res.get("error", ""))

    def test_server_resolver_circuit_breaker(self):
        node = ServerNode.objects.create(
            name="Flaky API Node",
            server_type="external_api",
            base_url="https://flaky-external-stream-api.invalid/resolve",
            priority=5,
            status="online",
        )
        # Trigger 3 failures
        for _ in range(3):
            ServerResolverService.resolve_stream(
                server_node=node,
                movie_slug="circuit-test",
                episode_num=1,
            )
        node.refresh_from_db()
        self.assertEqual(node.status, "degraded")

        # Next call should trip circuit breaker
        cb_res = ServerResolverService.resolve_stream(
            server_node=node,
            movie_slug="circuit-test",
            episode_num=1,
        )
        self.assertFalse(cb_res["success"])
        self.assertTrue(cb_res.get("circuit_broken", False))

    def test_resolve_node_stream_endpoint(self):
        node = ServerNode.objects.create(
            name="HLS Node Public",
            server_type="direct_hls",
            display_badge="HLS-SG",
            base_url="https://cdn.meophim.vip/play/{slug}.m3u8",
            priority=1,
            is_active=True,
        )
        url = f"/api/v1/stream/resolve-node/{node._id}/?slug=dune-2&ep=1"
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["success"])
        self.assertEqual(data["server_name"], "HLS Node Public")
        self.assertEqual(data["server_type"], "direct_hls")
        self.assertEqual(data["display_badge"], "HLS-SG")

    def test_cache_versioning_and_signal(self):
        v1 = get_server_nodes_version()
        self.assertGreaterEqual(v1, 1)

        v2 = bump_server_nodes_version()
        self.assertGreater(v2, v1)
        self.assertEqual(get_server_nodes_version(), v2)

        # Creating or saving ServerNode triggers post_save on_commit signal
        with self.captureOnCommitCallbacks(execute=True):
            ServerNode.objects.create(name="Signal Node", server_type="direct_hls")
        v3 = get_server_nodes_version()
        self.assertGreater(v3, v2)

    def test_build_episode_servers_payload_ssot_fields(self):
        node = ServerNode.objects.create(
            name="Custom CDN VIP 1",
            code="cdn-vip-1",
            server_type="direct_hls",
            display_badge="VIP+",
            priority=1,
            is_active=True,
        )
        active_nodes = [
            {
                '_id': str(node._id),
                'name': node.name,
                'server_type': node.server_type,
                'display_badge': node.display_badge,
                'priority': node.priority,
                'is_active': True,
            }
        ]
        m3u8_list = ["https://stream.example.com/master.m3u8"]
        servers = build_episode_servers_payload(
            m3u8_sources=m3u8_list,
            embed_sources=[],
            active_nodes=active_nodes,
        )
        self.assertGreaterEqual(len(servers), 1)
        s0 = servers[0]
        # Verify all required SSOT fields exist
        required_keys = [
            'server_id', 'server_name', 'server_type', 'display_badge',
            'priority', 'm3u8_url', 'embed_url', 'requires_resolve', 'resolve_url'
        ]
        for key in required_keys:
            self.assertIn(key, s0, f"Missing required key: {key}")
        # Verify node name is NOT erased or overridden
        self.assertEqual(s0["server_name"], "Custom CDN VIP 1")
        self.assertEqual(s0["display_badge"], "VIP+")

    def test_annotate_group_servers_preserves_node_identity(self):
        node = ServerNode.objects.create(
            name="CDN Fast SG",
            server_type="direct_hls",
            display_badge="SG-1",
            priority=1,
        )
        raw_servers = [{
            'id': 'sv_1',
            'server_id': str(node._id),
            'server_name': node.name,
            'name': node.name,
            'server_type': 'direct_hls',
            'display_badge': 'SG-1',
            'priority': 1,
            'stream_type': 'hls',
            'playback_url': 'https://cdn.example.com/hls.m3u8',
            'm3u8_url': 'https://cdn.example.com/hls.m3u8',
            'embed_url': '',
            'requires_resolve': False,
            'resolve_url': '',
        }]
        annotated = _annotate_group_servers_with_audio(
            raw_servers,
            audio_label="Thuyết Minh",
            audio_priority=2,
        )
        self.assertEqual(len(annotated), 1)
        ann = annotated[0]
        self.assertEqual(ann["server_id"], str(node._id))
        self.assertEqual(ann["server_name"], "CDN Fast SG")
        self.assertEqual(ann["name"], "CDN Fast SG")
        self.assertEqual(ann["label"], "CDN Fast SG")
        self.assertEqual(ann["audio_type"], "Thuyết Minh")
        self.assertEqual(ann["audio_label"], "Thuyết Minh")


class Track2AdsAndUploadsTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()

    def test_advertisement_model_new_fields(self):
        ad = Advertisement.objects.create(
            title="Quảng cáo Banner Hero",
            placement="hero_slide",
            media_type="animated_image",
            animation_preset="glow_pulse",
            custom_css_class="ad-glow-hero",
            allow_close=False,
            open_in_new_tab=True,
            sort_order=5,
            target_device="desktop",
            frequency_capping_minutes=30,
            slot_config={"width": 1200, "height": 400, "skip_offset": 5},
            media_url="/media/ads/banner_hero.gif",
            target_url="https://sponsor.example.com/deal",
            is_active=True,
        )
        self.assertEqual(ad.placement, "hero_slide")
        self.assertEqual(ad.position, "hero_slide")
        self.assertEqual(ad.media_type, "animated_image")
        self.assertEqual(ad.animation_preset, "glow_pulse")
        self.assertEqual(ad.custom_css_class, "ad-glow-hero")
        self.assertFalse(ad.allow_close)
        self.assertTrue(ad.open_in_new_tab)
        self.assertEqual(ad.sort_order, 5)
        self.assertEqual(ad.target_device, "desktop")
        self.assertEqual(ad.device_target, "desktop")
        self.assertEqual(ad.frequency_capping_minutes, 30)
        self.assertEqual(ad.slot_config.get("width"), 1200)

    def test_neutral_layout_placements_endpoint(self):
        ad = Advertisement.objects.create(
            title="Sticky Left Sponsor",
            placement="sticky_left",
            media_type="image",
            media_url="/media/ads/sponsor.png",
            target_url="https://sponsor.com",
            target_device="desktop",
            is_active=True,
        )
        # Fetch placements for desktop sticky_left
        resp = self.client.get("/api/v1/layout/placements/?zone=sticky_left&device=desktop")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        placements = data.get("placements", [])
        self.assertGreaterEqual(len(placements), 1)
        found = next((p for p in placements if p["id"] == str(ad._id)), None)
        self.assertIsNotNone(found)
        self.assertEqual(found["zone"], "sticky_left")
        self.assertEqual(found["placement"], "sticky_left")
        self.assertEqual(found["media_type"], "image")

    def test_neutral_telemetry_ping_endpoint(self):
        ad = Advertisement.objects.create(
            title="Telemetry Ad",
            placement="banner",
            media_type="image",
            is_active=True,
        )
        # Test impression track
        resp_imp = self.client.post(
            "/api/v1/telemetry/p/",
            data=json.dumps({"id": str(ad._id), "type": "impression"}),
            content_type="application/json",
        )
        self.assertEqual(resp_imp.status_code, 200)
        self.assertTrue(resp_imp.json().get("ok"))

        # Test click track
        resp_click = self.client.post(
            "/api/v1/telemetry/p/",
            data=json.dumps({"id": str(ad._id), "type": "click"}),
            content_type="application/json",
        )
        self.assertEqual(resp_click.status_code, 200)
        self.assertTrue(resp_click.json().get("ok"))

    def test_sandboxed_p_frame_endpoint(self):
        ad = Advertisement.objects.create(
            title="Custom HTML Promo",
            placement="popup",
            media_type="custom_html",
            html_content="<div class='promo'><h1>Khuyến Mãi Đặc Biệt</h1></div>",
            is_active=True,
        )
        resp = self.client.get(f"/p-frame/{ad._id}/")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("text/html", resp["Content-Type"])
        self.assertIn("Content-Security-Policy", resp.headers)
        self.assertIn("default-src", resp.headers["Content-Security-Policy"])
        self.assertIn("Khuyến Mãi Đặc Biệt", resp.content.decode("utf-8"))

    def test_upload_lottie_and_video_enhancements(self):
        from django.contrib.auth.models import User
        admin_user = User.objects.create_superuser("admin_test", "admin@test.com", "pass1234")
        profile, _ = UserProfile.objects.get_or_create(user=admin_user)
        profile.role = "superadmin"
        profile.save(update_fields=["role"])
        self.client.force_authenticate(user=admin_user)

        # 1. Test Lottie JSON upload
        lottie_json = json.dumps({"v": "5.5.7", "fr": 60, "ip": 0, "op": 60, "layers": []}).encode("utf-8")
        lottie_file = SimpleUploadedFile("anim.json", lottie_json, content_type="application/json")
        resp_lottie = self.client.post("/api/admin-suite/media/upload-image/", {"file": lottie_file}, format="multipart")
        self.assertEqual(resp_lottie.status_code, 201)
        self.assertEqual(resp_lottie.json().get("media_type"), "lottie")
        self.assertIn("/media/assets/", resp_lottie.json().get("url"))

        # 2. Test Video MP4 upload
        fake_video = b"\x00\x00\x00\x18ftypmp42" + b"A" * 1024
        mp4_file = SimpleUploadedFile("test_ad.mp4", fake_video, content_type="video/mp4")
        resp_video = self.client.post("/api/admin-suite/media/upload-image/", {"file": mp4_file}, format="multipart")
        self.assertEqual(resp_video.status_code, 201)
        self.assertEqual(resp_video.json().get("media_type"), "video")
        self.assertIn("/media/uploads/", resp_video.json().get("url"))

        # 3. Test GIF upload
        gif_bytes = b"GIF89a\x01\x00\x01\x00\x80\x00\x00\xff\xff\xff\x00\x00\x00!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"
        gif_file = SimpleUploadedFile("banner.gif", gif_bytes, content_type="image/gif")
        resp_gif = self.client.post("/api/admin-suite/media/upload-image/", {"file": gif_file}, format="multipart")
        self.assertEqual(resp_gif.status_code, 201)
        self.assertEqual(resp_gif.json().get("media_type"), "animated_image")
        self.assertIn("/media/posters/", resp_gif.json().get("url"))
