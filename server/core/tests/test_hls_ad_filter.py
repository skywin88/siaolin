from unittest.mock import MagicMock, patch
from django.core.cache import cache
from django.test import RequestFactory, SimpleTestCase, override_settings

from core.services.hls_ad_filter import clean_media_m3u8, is_strong_ad_uri
from core.views.stream_views import clean_m3u8_proxy, encrypt_stream_url, play_encrypted_m3u8

BASE = 'https://cdn.example.com/20250101/abc123/1000kb/hls/index.m3u8'


def _playlist(parts, encrypted=False):
    """parts: list of (kind, value) where kind in {'seg', 'disc', 'key'}; seg value = (dur, uri)."""
    lines = ['#EXTM3U', '#EXT-X-VERSION:3', '#EXT-X-TARGETDURATION:10', '#EXT-X-MEDIA-SEQUENCE:0', '#EXT-X-PLAYLIST-TYPE:VOD']
    for kind, val in parts:
        if kind == 'disc':
            lines.append('#EXT-X-DISCONTINUITY')
        elif kind == 'key':
            lines.append(val)
        else:
            dur, uri = val
            lines.append(f'#EXTINF:{dur:.6f},')
            lines.append(uri)
    lines.append('#EXT-X-ENDLIST')
    return '\n'.join(lines)


def _segs(n, prefix='segment_', start=0, dur=4.0):
    return [('seg', (dur, f'{prefix}{i:03d}.ts')) for i in range(start, start + n)]


def _uris(output):
    return [ln for ln in output.splitlines() if ln and not ln.startswith('#')]


def _total(output):
    total = 0.0
    for ln in output.splitlines():
        if ln.startswith('#EXTINF:'):
            total += float(ln[8:].split(',')[0])
    return total


class HlsAdFilterTests(SimpleTestCase):
    def test_plain_movie_with_segment_names_is_never_cut(self):
        # Regression: bản cũ cắt ~45s quanh phút thứ 3 vì tên "segment_XXX.ts"
        parts = _segs(600)  # 40 phút
        out = clean_media_m3u8(_playlist(parts), BASE)
        self.assertEqual(len(_uris(out)), 600)
        self.assertAlmostEqual(_total(out), 2400.0)

    def test_discontinuity_inside_movie_same_directory_is_kept(self):
        parts = _segs(45) + [('disc', None)] + _segs(10, start=45) + [('disc', None)] + _segs(400, start=55)
        out = clean_media_m3u8(_playlist(parts), BASE)
        self.assertEqual(len(_uris(out)), 455)

    def test_midroll_ad_block_in_other_directory_removed_and_content_kept(self):
        ad = [('seg', (5.0, f'https://cdn.example.com/20250101/xyz/commercial_network/ad{i}.ts')) for i in range(6)]
        parts = _segs(225) + [('disc', None)] + ad + [('disc', None)] + _segs(375, start=225)
        out = clean_media_m3u8(_playlist(parts), BASE)
        uris = _uris(out)
        self.assertEqual(len(uris), 600)
        self.assertFalse(any('commercial_network' in u for u in uris))
        self.assertAlmostEqual(_total(out), 2400.0)
        self.assertEqual(out.count('#EXT-X-DISCONTINUITY'), 0)

    def test_gambling_signature_removed(self):
        parts = _segs(50) + [('seg', (6.0, 'https://ads.shbet.com/x/1.ts'))] + _segs(50, start=50)
        out = clean_media_m3u8(_playlist(parts), BASE)
        self.assertEqual(len(_uris(out)), 100)
        self.assertNotIn('shbet', out)

    def test_hex_names_not_false_positive(self):
        self.assertFalse(is_strong_ad_uri('https://cdn.x/hls/9fb88a1c2b52.ts'))
        self.assertFalse(is_strong_ad_uri('https://cdn.x/alphabet/segment_0922.ts'))
        self.assertTrue(is_strong_ad_uri('https://cdn.x/fb88/1.ts'))
        self.assertTrue(is_strong_ad_uri('https://cdn.x/media/ads/1.ts'))

    def test_long_off_directory_group_is_kept(self):
        # Một phần phim dài nằm thư mục khác (không phải QC) -> không được xóa
        other = [('seg', (4.0, f'https://cdn.example.com/part2/p{i}.ts')) for i in range(100)]
        parts = _segs(300) + [('disc', None)] + other
        out = clean_media_m3u8(_playlist(parts), BASE)
        self.assertEqual(len(_uris(out)), 400)

    def test_safety_cap_when_no_dominant_directory(self):
        parts = []
        for k in range(6):
            if k:
                parts.append(('disc', None))
            parts += [('seg', (4.0, f'https://cdn.example.com/d{k}/s{i}.ts')) for i in range(15)]
        out = clean_media_m3u8(_playlist(parts), BASE)
        self.assertEqual(len(_uris(out)), 90)

    def test_encryption_key_restored_after_removed_ad(self):
        key = '#EXT-X-KEY:METHOD=AES-128,URI="https://cdn.example.com/key.key"'
        ad = [('key', '#EXT-X-KEY:METHOD=NONE')] + [('seg', (5.0, f'https://cdn.example.com/adv/a{i}.ts')) for i in range(4)]
        parts = [('key', key)] + _segs(100) + [('disc', None)] + ad + [('disc', None), ('key', key)] + _segs(100, start=100)
        out = clean_media_m3u8(_playlist(parts), BASE)
        self.assertEqual(len(_uris(out)), 200)
        self.assertNotIn('METHOD=NONE', out)
        self.assertEqual(out.count('METHOD=AES-128'), 1)
        # Thẻ KEY phải đứng trước segment đầu tiên
        lines = out.splitlines()
        key_idx = next(i for i, ln in enumerate(lines) if 'METHOD=AES-128' in ln)
        self.assertLess(key_idx, lines.index(_uris(out)[0]))

    def test_unencrypted_part_after_encrypted_keeps_method_none(self):
        key = '#EXT-X-KEY:METHOD=AES-128,URI="k.key"'
        parts = [('key', key)] + _segs(100) + [('disc', None), ('key', '#EXT-X-KEY:METHOD=NONE')] + _segs(100, start=100)
        out = clean_media_m3u8(_playlist(parts), BASE)
        self.assertIn('METHOD=NONE', out)
        self.assertEqual(len(_uris(out)), 200)

    def test_empty_and_garbage_input(self):
        self.assertEqual(clean_media_m3u8('', BASE), '')
        out = clean_media_m3u8('#EXTM3U\n#EXT-X-ENDLIST', BASE)
        self.assertIn('#EXTM3U', out)

    def test_relative_uris_become_absolute(self):
        out = clean_media_m3u8(_playlist(_segs(3)), BASE)
        self.assertTrue(all(u.startswith('https://cdn.example.com/20250101/abc123/1000kb/hls/') for u in _uris(out)))

    def test_continuous_sequence_across_cdn_subfolders_at_2m27_is_never_cut(self):
        # Regression (~2:27 cut): movie segments 000..036 in main dir (148s = 2m28s),
        # then segments 037..044 (32s) served from a secondary CDN node folder after #EXT-X-DISCONTINUITY,
        # then segments 045..200 back in main dir. Must NOT be mistaken for an ad!
        part1 = _segs(37, start=0, dur=4.0)
        part2_cdn_node = [
            ('seg', (4.0, f'https://cdn2.example.com/mirror_node/segment_{i:03d}.ts'))
            for i in range(37, 45)
        ]
        part3 = _segs(155, start=45, dur=4.0)
        parts = part1 + [('disc', None)] + part2_cdn_node + [('disc', None)] + part3
        out = clean_media_m3u8(_playlist(parts), BASE)
        self.assertEqual(len(_uris(out)), 200)
        self.assertTrue(any('mirror_node/segment_037.ts' in u for u in _uris(out)))

    def test_continuous_sequence_with_resolution_suffixes_never_cut(self):
        part1 = [('seg', (4.0, f'segment_{i:03d}_1080p.ts')) for i in range(37)]
        part2_cdn = [
            ('seg', (4.0, f'https://cdn2.example.com/mirror/segment_{i:03d}_1080p.ts'))
            for i in range(37, 43)
        ]
        part3 = [('seg', (4.0, f'segment_{i:03d}_1080p.ts')) for i in range(43, 100)]
        parts = part1 + [('disc', None)] + part2_cdn + [('disc', None)] + part3
        out = clean_media_m3u8(_playlist(parts), BASE)
        self.assertEqual(len(_uris(out)), 100)
        self.assertTrue(any('mirror/segment_037_1080p.ts' in u for u in _uris(out)))

    def test_forward_continuity_into_next_segment_prevents_false_positive(self):
        # Suspicious folder but its final segment links directly into next segment of the main movie
        part1 = _segs(30, start=0, dur=4.0)
        part2_transcode = [
            ('seg', (4.0, f'https://cdn.example.com/special_render/chunk_{i:04d}.ts'))
            for i in range(100, 105)
        ]
        part3 = [('seg', (4.0, f'https://cdn.example.com/main/chunk_{i:04d}.ts')) for i in range(105, 160)]
        parts = part1 + [('disc', None)] + part2_transcode + [('disc', None)] + part3
        out = clean_media_m3u8(_playlist(parts), BASE)
        self.assertEqual(len(_uris(out)), 90)
        self.assertTrue(any('special_render/chunk_0100.ts' in u for u in _uris(out)))

    def test_9922_gambling_token_detected_as_strong_ad(self):
        self.assertTrue(is_strong_ad_uri('https://9922.com/promo/banner.ts'))
        self.assertTrue(is_strong_ad_uri('https://cdn.example.com/ads/9922/clip.ts'))
        self.assertTrue(is_strong_ad_uri('https://cdn.example.com/ads/b52/intro.ts'))
        self.assertTrue(is_strong_ad_uri('https://cdn.example.com/video/hitclub/seg.ts'))
        # Không bắt nhầm tên hợp lệ có chứa số 922 hoặc hex
        self.assertFalse(is_strong_ad_uri('https://cdn.example.com/movie/segment_0922.ts'))
        # Strong ad tokens MUST still be detected even when convert/convertv7/convertv8 appears in URI
        self.assertTrue(is_strong_ad_uri('https://cdn.example.com/convertv8/9922.com/seg1.ts'))
        self.assertTrue(is_strong_ad_uri('https://cdn.example.com/convertv8/9922/clip.ts'))
        self.assertTrue(is_strong_ad_uri('https://cdn.example.com/convertv7/9922.com/seg1.ts'))
        self.assertTrue(is_strong_ad_uri('https://cdn.example.com/convert/9922.com/seg1.ts'))
        self.assertTrue(is_strong_ad_uri('https://i999.ai/convertv8/seg1.ts'))
        self.assertTrue(is_strong_ad_uri('https://cdn.example.com/convertv8/i999/clip.ts?ref=convert'))
        # Normal movie segments under convertv8 remain safe (not strong ad)
        self.assertFalse(is_strong_ad_uri('https://cdn.example.com/20250101/abc/convertv8/98BFcyUB_0.ts'))

    def test_convertv8_segments_at_2m57_are_restored_clean_and_discontinuity_removed(self):
        # Mốc 2:57 (~176s): 44 segments 4s mỗi phân đoạn (Ma Thuật Đặc Biệt Của Phù Thủy Quay Ngược Thời Gian Phần 2 Tập 1)
        movie_part1 = _segs(44, start=0, dur=4.0)
        # 6 phân đoạn convertv8 (24s) mang nội dung phim gốc trong thư mục con convertv8
        convertv8_part = [
            ('seg', (4.0, f'https://cdn.example.com/20250101/abc123/1000kb/hls/convertv8/98BFcyUB_{i}.ts'))
            for i in range(6)
        ]
        movie_part2 = _segs(200, start=44, dur=4.0)
        parts = movie_part1 + [('disc', None)] + convertv8_part + [('disc', None)] + movie_part2
        out = clean_media_m3u8(_playlist(parts), BASE)
        uris = _uris(out)
        # Giữ nguyên 100% 250 phân đoạn (44 + 6 + 200 = 250), không mất 1 giây phim nào
        self.assertEqual(len(uris), 250)
        self.assertAlmostEqual(_total(out), (44 + 6 + 200) * 4.0)
        # Xóa sạch chuỗi convertv8/ trỏ trực tiếp về phân đoạn gốc sạch ở thư mục cha
        self.assertFalse(any('convertv8' in u for u in uris))
        self.assertTrue(all(f'https://cdn.example.com/20250101/abc123/1000kb/hls/98BFcyUB_{i}.ts' in uris for i in range(6)))
        # Xóa sạch cả 2 thẻ discontinuity trước và sau convertv8
        self.assertEqual(out.count('#EXT-X-DISCONTINUITY'), 0)

    def test_convertv7_segments_at_2m57_are_restored_clean_and_discontinuity_removed(self):
        # Mốc 2:57: Đấu Phá Thương Khung P5 Tập 34 (chiếm 60% kho phim dùng convertv7)
        movie_part1 = _segs(44, start=0, dur=4.0)
        convertv7_part = [
            ('seg', (4.0, f'https://cdn.example.com/20250101/abc123/1000kb/hls/convertv7/1WB9uDyE_{i}.ts'))
            for i in range(6)
        ]
        movie_part2 = _segs(200, start=44, dur=4.0)
        parts = movie_part1 + [('disc', None)] + convertv7_part + [('disc', None)] + movie_part2
        out = clean_media_m3u8(_playlist(parts), BASE)
        uris = _uris(out)
        # Bảo toàn 100% 250 phân đoạn
        self.assertEqual(len(uris), 250)
        self.assertAlmostEqual(_total(out), (44 + 6 + 200) * 4.0)
        # Xóa sạch chuỗi convertv7/ trỏ về phân đoạn gốc sạch
        self.assertFalse(any('convertv7' in u for u in uris))
        self.assertTrue(all(f'https://cdn.example.com/20250101/abc123/1000kb/hls/1WB9uDyE_{i}.ts' in uris for i in range(6)))
        # Xóa sạch discontinuity thừa thãi
        self.assertEqual(out.count('#EXT-X-DISCONTINUITY'), 0)

    def test_standalone_gambling_clip_in_v8_at_15m_is_removed(self):
        # Mốc 15:00 (~900s): 225 segments 4s
        movie_part1 = _segs(225, start=0, dur=4.0)
        # Clip quảng cáo cờ bạc độc lập ở phút 15:00 (hoạt hình Thần Tài nổ hũ 30s: /v8/.../segment_0001.ts đến 0011.ts)
        standalone_ad = [
            ('seg', (3.0, f'https://cdn.example.com/v8/nohu_thantai/segment_{i:04d}.ts'))
            for i in range(1, 12)
        ]
        movie_part2 = _segs(375, start=225, dur=4.0)
        parts = movie_part1 + [('disc', None)] + standalone_ad + [('disc', None)] + movie_part2
        out = clean_media_m3u8(_playlist(parts), BASE)
        uris = _uris(out)
        # Clip cờ bạc độc lập ở /v8/ phải bị loại bỏ 100%, bảo toàn 600 phân đoạn phim chính
        self.assertEqual(len(uris), 600)
        self.assertFalse(any('/v8/' in u or 'nohu' in u for u in uris))
        self.assertAlmostEqual(_total(out), (225 + 375) * 4.0)

    def test_convert_without_version_segments_are_restored_clean_and_discontinuity_removed(self):
        # Biến thể convert/ (không có số phiên bản v7/v8)
        movie_part1 = _segs(44, start=0, dur=4.0)
        convert_part = [
            ('seg', (4.0, f'https://cdn.example.com/20250101/abc123/1000kb/hls/convert/ABCDEF_{i}.ts'))
            for i in range(5)
        ]
        movie_part2 = _segs(200, start=44, dur=4.0)
        parts = movie_part1 + [('disc', None)] + convert_part + [('disc', None)] + movie_part2
        out = clean_media_m3u8(_playlist(parts), BASE)
        uris = _uris(out)
        self.assertEqual(len(uris), 249)
        self.assertAlmostEqual(_total(out), (44 + 5 + 200) * 4.0)
        self.assertFalse(any('/convert/' in u for u in uris))
        self.assertTrue(all(f'https://cdn.example.com/20250101/abc123/1000kb/hls/ABCDEF_{i}.ts' in uris for i in range(5)))
        self.assertEqual(out.count('#EXT-X-DISCONTINUITY'), 0)

    def test_root_level_and_nested_convert_segments(self):
        root_base = 'https://cdn.example.com/index.m3u8'
        movie_part1 = [('seg', (4.0, 'https://cdn.example.com/seg1.ts'))]
        convert_part = [('seg', (4.0, 'https://cdn.example.com/convertv8/seg2.ts'))]
        movie_part2 = [('seg', (4.0, 'https://cdn.example.com/seg3.ts'))]
        parts = movie_part1 + [('disc', None)] + convert_part + [('disc', None)] + movie_part2
        out = clean_media_m3u8(_playlist(parts), root_base)
        uris = _uris(out)
        self.assertEqual(len(uris), 3)
        self.assertFalse(any('convertv8' in u for u in uris))
        self.assertEqual(uris[1], 'https://cdn.example.com/seg2.ts')
        self.assertEqual(out.count('#EXT-X-DISCONTINUITY'), 0)

    def test_minute15_hash_filename_ending_in_zero_never_fools_continuity_check(self):
        # Regression (Phút 15:00): Segment phim có tên hash 8 ký tự ngẫu nhiên kết thúc bằng số 0
        # (3p0pAun0.ts, 5Knblpc0.ts, zSfoyyj0.ts) liền trước /v8/<md5>/segment_0001.ts..0011.ts
        # hoặc /v7/<md5>/segment_0001.ts. Phải xóa sạch 100% quảng cáo và không để lại #EXT-X-DISCONTINUITY thừa.
        for hash_zero_name in ('3p0pAun0.ts', '5Knblpc0.ts', 'zSfoyyj0.ts'):
            for ver_bucket in (
                'v8/d61a03b1dabe537cc05ffe5c9c280f56',
                'v7/d61a03b1dabe537cc05ffe5c9c280f56',
                'v7/18d007379882ef14b73445b93bf6168d',
            ):
                movie_before = [
                    ('seg', (4.0, f'https://cdn.example.com/20250101/abc123/1000kb/hls/segHash{i:03d}a.ts'))
                    for i in range(224)
                ] + [
                    ('seg', (4.0, f'https://cdn.example.com/20250101/abc123/1000kb/hls/{hash_zero_name}'))
                ]
                midroll_ad = [
                    ('seg', (2.7, f'https://cdn.example.com/{ver_bucket}/segment_{i:04d}.ts'))
                    for i in range(1, 12)
                ]
                movie_after = [
                    ('seg', (4.0, f'https://cdn.example.com/20250101/abc123/1000kb/hls/afterHash{i:03d}b.ts'))
                    for i in range(175)
                ]
                parts = movie_before + [('disc', None)] + midroll_ad + [('disc', None)] + movie_after
                out = clean_media_m3u8(_playlist(parts), BASE)
                uris = _uris(out)
                self.assertEqual(len(uris), 400)
                self.assertFalse(any(ver_bucket in u for u in uris))
                self.assertTrue(any(hash_zero_name in u for u in uris))
                self.assertEqual(out.count('#EXT-X-DISCONTINUITY'), 0)

    def test_multi_ad_block_exceeding_45s_up_to_120s_is_removed(self):
        # Khối quảng cáo ghép dài 90s (30 phân đoạn * 3s, > 45s cũ nhưng <= 120s mới) phải bị cắt sạch
        movie_part1 = _segs(225, start=0, dur=4.0)
        long_ad_block = [
            ('seg', (3.0, f'https://cdn.example.com/20250101/ad_pool_x/clip_{i:04d}.ts'))
            for i in range(1, 31)
        ]
        movie_part2 = _segs(275, start=225, dur=4.0)
        parts = movie_part1 + [('disc', None)] + long_ad_block + [('disc', None)] + movie_part2
        out = clean_media_m3u8(_playlist(parts), BASE)
        uris = _uris(out)
        self.assertEqual(len(uris), 500)
        self.assertFalse(any('ad_pool_x' in u for u in uris))
        self.assertEqual(out.count('#EXT-X-DISCONTINUITY'), 0)


@override_settings(ENABLE_BACKEND_STREAM_PROXY=True)
class StreamViewsCacheTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.rf = RequestFactory()

    def test_clean_m3u8_proxy_returns_convertv8_header_on_both_miss_and_hit(self):
        sample_m3u8 = (
            "#EXTM3U\n#EXT-X-VERSION:3\n#EXTINF:4.0,\nmovie1.ts\n"
            "#EXT-X-DISCONTINUITY\n#EXTINF:4.0,\nconvertv8/seg1.ts\n"
            "#EXT-X-DISCONTINUITY\n#EXTINF:4.0,\nmovie2.ts\n#EXT-X-ENDLIST"
        )
        url = 'https://cdn.example.com/hls/index.m3u8'
        req = self.rf.get(f'/api/clean-m3u8/?url={url}')

        with patch('core.views.stream_views._is_safe_external_stream_url', return_value=True):
            with patch('core.views.stream_views._STREAM_SESSION.get') as mock_get:
                mock_resp = MagicMock()
                mock_resp.ok = True
                mock_resp.status_code = 200
                mock_resp.text = sample_m3u8
                mock_resp.raise_for_status = MagicMock()
                mock_get.return_value = mock_resp

                # 1st call: MISS -> Phải có X-Stream-Has-ConvertV8: 1
                resp_miss = clean_m3u8_proxy(req)
                self.assertEqual(resp_miss.status_code, 200)
                self.assertEqual(resp_miss.headers.get('X-Stream-Clean'), 'MISS')
                self.assertEqual(resp_miss.headers.get('X-Stream-Has-ConvertV8'), '1')

                # 2nd call: HIT -> BẮT BUỘC vẫn phải có X-Stream-Has-ConvertV8: 1 (sửa lỗi regression mất cờ khi hit cache)
                resp_hit = clean_m3u8_proxy(req)
                self.assertEqual(resp_hit.status_code, 200)
                self.assertEqual(resp_hit.headers.get('X-Stream-Clean'), 'HIT')
                self.assertEqual(resp_hit.headers.get('X-Stream-Has-ConvertV8'), '1')

    def test_clean_m3u8_proxy_without_convert_does_not_set_header(self):
        clean_m3u8 = "#EXTM3U\n#EXT-X-VERSION:3\n#EXTINF:4.0,\nmovie1.ts\n#EXTINF:4.0,\nmovie2.ts\n#EXT-X-ENDLIST"
        url = 'https://cdn.example.com/hls/clean.m3u8'
        req = self.rf.get(f'/api/clean-m3u8/?url={url}')

        with patch('core.views.stream_views._is_safe_external_stream_url', return_value=True):
            with patch('core.views.stream_views._STREAM_SESSION.get') as mock_get:
                mock_resp = MagicMock()
                mock_resp.ok = True
                mock_resp.status_code = 200
                mock_resp.text = clean_m3u8
                mock_resp.raise_for_status = MagicMock()
                mock_get.return_value = mock_resp

                resp = clean_m3u8_proxy(req)
                self.assertEqual(resp.status_code, 200)
                self.assertIsNone(resp.headers.get('X-Stream-Has-ConvertV8'))

    def test_play_encrypted_m3u8_uses_v7_cache_and_emits_convertv8_header(self):
        sample_m3u8 = (
            "#EXTM3U\n#EXT-X-VERSION:3\n#EXTINF:4.0,\nmovie1.ts\n"
            "#EXT-X-DISCONTINUITY\n#EXTINF:4.0,\nconvertv7/seg1.ts\n"
            "#EXT-X-DISCONTINUITY\n#EXTINF:4.0,\nmovie2.ts\n#EXT-X-ENDLIST"
        )
        token = encrypt_stream_url('https://cdn.example.com/hls/enc.m3u8')
        req = self.rf.get(f'/api/streams/play/{token}/stream.m3u8')

        with patch('core.views.stream_views._is_safe_external_stream_url', return_value=True):
            with patch('core.views.stream_views._STREAM_SESSION.get') as mock_get:
                mock_resp = MagicMock()
                mock_resp.ok = True
                mock_resp.status_code = 200
                mock_resp.text = sample_m3u8
                mock_resp.raise_for_status = MagicMock()
                mock_get.return_value = mock_resp

                resp_miss = play_encrypted_m3u8(req, token=token)
                self.assertEqual(resp_miss.status_code, 200)
                self.assertEqual(resp_miss.headers.get('X-Stream-Cache'), 'MISS')
                self.assertEqual(resp_miss.headers.get('X-Stream-Has-ConvertV8'), '1')

                resp_hit = play_encrypted_m3u8(req, token=token)
                self.assertEqual(resp_hit.status_code, 200)
                self.assertEqual(resp_hit.headers.get('X-Stream-Cache'), 'HIT')
                self.assertEqual(resp_hit.headers.get('X-Stream-Has-ConvertV8'), '1')


class RobustnessAndEmbedCleanTests(SimpleTestCase):
    databases = '__all__'

    def setUp(self):
        cache.clear()
        self.rf = RequestFactory()

    def test_i999_ad_tokens_detection(self):
        self.assertTrue(is_strong_ad_uri('https://cdn.example.com/i999/clip.ts'))
        self.assertTrue(is_strong_ad_uri('https://i999.ai/ads/segment1.ts'))
        self.assertTrue(is_strong_ad_uri('https://cdn.example.com/ad_i999_banner.ts'))
        self.assertFalse(is_strong_ad_uri('https://cdn.example.com/movie_part1.ts'))

    def test_extract_m3u8_from_embed_variations(self):
        from core.services.crawler_service import extract_m3u8_from_embed

        # 1. Standard query param ?url=
        u1 = 'https://player.phimapi.com/player/?url=https://s5.phim1280.tv/index.m3u8'
        self.assertEqual(extract_m3u8_from_embed(u1), 'https://s5.phim1280.tv/index.m3u8')

        # 2. Query param ?link=
        u2 = 'https://embed.server.com/embed?link=https://s5.phim1280.tv/file.m3u8'
        self.assertEqual(extract_m3u8_from_embed(u2), 'https://s5.phim1280.tv/file.m3u8')

        # 3. Query param ?source=
        u3 = 'https://embed.server.com/watch?source=https%3A%2F%2Fs5.phim1280.tv%2Fsource.m3u8'
        self.assertEqual(extract_m3u8_from_embed(u3), 'https://s5.phim1280.tv/source.m3u8')

        # 4. Double-encoded query param (%252F -> %2F -> /)
        u4 = 'https://player.phimapi.com/player/?url=https%253A%252F%252Fs5.phim1280.tv%252Fdouble.m3u8'
        self.assertEqual(extract_m3u8_from_embed(u4), 'https://s5.phim1280.tv/double.m3u8')

        # 5. Direct m3u8 with token query param
        u5 = 'https://vip.opstream16.com/2025/index.m3u8?token=xyz123'
        self.assertEqual(extract_m3u8_from_embed(u5), u5)

        # 6. Non-m3u8 embed
        u6 = 'https://embed.streamc.xyz/embed.php?hash=abc12345'
        self.assertEqual(extract_m3u8_from_embed(u6), '')

        # 7. None / int / non-string
        self.assertEqual(extract_m3u8_from_embed(None), '')
        self.assertEqual(extract_m3u8_from_embed(12345), '')

    def test_obfuscate_embed_url_never_emits_player_phimapi(self):
        from core.serializers import _obfuscate_embed_url
        context = {}

        # Khi chỉ có raw_hls (không có external embed player hợp lệ)
        # Tuyệt đối không tạo link iframe player.phimapi.com vì chứa 100% quảng cáo cờ bạc
        res = _obfuscate_embed_url('', 'https://cdn.example.com/hls/index.m3u8', context)
        self.assertEqual(res, '')

        # Khi có raw_url là player.phimapi.com, phải bóc tách m3u8 và không phát iframe player.phimapi.com
        res2 = _obfuscate_embed_url('https://player.phimapi.com/player/?url=https://cdn.example.com/index.m3u8', '', context)
        self.assertEqual(res2, '')

        # Khi có embed ngoài hợp lệ (streamc hash), bảo toàn embed
        res3 = _obfuscate_embed_url('https://embed14.streamc.xyz/embed.php?hash=abc', '', context)
        self.assertTrue(res3.startswith('/api/streams/embed/') or 'streamc.xyz' in res3)

    def test_crawler_service_integer_name_and_slug_robustness(self):
        from core.services.crawler_service import ZeroCostMovieCrawler
        crawler = ZeroCostMovieCrawler()

        # Gọi find_canonical_movie với integer name/origin_name/slug không bao giờ crash AttributeError
        res = crawler.find_canonical_movie(
            tmdb_id=12345,
            slug=1917,
            origin_name=1917,
            release_year=2019,
            movie_type='single',
            name=1917
        )
        # Không crash và trả về None hoặc Movie instance
        self.assertTrue(res is None or hasattr(res, 'id'))

    @override_settings(ENABLE_BACKEND_STREAM_PROXY=True)
    def test_play_encrypted_embed_redirects_m3u8_wrapper_to_clean_proxy(self):
        from core.views.stream_views import play_encrypted_embed, decrypt_stream_url

        # Token chứa link player.phimapi.com
        target = 'https://player.phimapi.com/player/?url=https://s5.phim1280.tv/2025/index.m3u8'
        token = encrypt_stream_url(target)
        req = self.rf.get(f'/api/streams/embed/{token}/')

        resp = play_encrypted_embed(req, token)
        # Phải redirect HTTP 302 sang /api/clean-m3u8/?token=... thay vì render iframe quảng cáo
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(resp.url.startswith('/api/clean-m3u8/?token='))

        # Giải mã token đích xem có đúng m3u8 đã bóc tách không
        clean_token = resp.url.split('token=')[1]
        decrypted_m3u8 = decrypt_stream_url(clean_token)
        self.assertEqual(decrypted_m3u8, 'https://s5.phim1280.tv/2025/index.m3u8')

    def test_clean_m3u8_strips_i999_with_convert_and_supports_compact_profiles(self):
        from core.services.hls_ad_filter import clean_m3u8_manifest_text

        playlist = (
            "#EXTM3U\n"
            "#EXT-X-VERSION:3\n"
            "#EXTINF:4.0,\n"
            "https://s5.phim1280.tv/2025/seg_0001.ts\n"
            "#EXT-X-DISCONTINUITY\n"
            "#EXTINF:4.0,\n"
            "https://s5.phim1280.tv/2025/convertv8/98BFcyUB_0.ts\n"
            "#EXT-X-DISCONTINUITY\n"
            "#EXTINF:5.0,\n"
            "https://i999.ai/convertv8/ad_clip.ts\n"
            "#EXT-X-DISCONTINUITY\n"
            "#EXTINF:4.0,\n"
            "https://s5.phim1280.tv/2025/seg_0002.ts\n"
            "#EXT-X-ENDLIST\n"
        )
        cleaned_ks = clean_m3u8_manifest_text(playlist, BASE, profile='ks')
        self.assertNotIn('i999.ai', cleaned_ks)
        self.assertIn('https://s5.phim1280.tv/2025/98BFcyUB_0.ts', cleaned_ks)

        cleaned_no = clean_m3u8_manifest_text(playlist, BASE, profile='no')
        self.assertIn('i999.ai/convertv8/ad_clip.ts', cleaned_no)
        self.assertIn('convertv8/98BFcyUB_0.ts', cleaned_no)



