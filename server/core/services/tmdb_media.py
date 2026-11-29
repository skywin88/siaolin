# -*- coding: utf-8 -*-
"""
TMDBMediaEnricher: Pipeline trích xuất ảnh nền không chữ (Textless Backdrop >= 1920x1080)
và Title Logo PNG trong suốt cho MeoPhim.

Nguồn lấy dữ liệu ưu tiên kép (Dual-Source Pipeline):
1. Nguồn chính (Zero-Cost / Không cần TMDB key): API KKPhim / PhimApi:
   - https://phimapi.com/v1/api/phim/{slug}/images
   - https://phimapi.com/phim/{slug}
   Cung cấp trực tiếp danh sách ảnh Backdrop TMDB độ phân giải cực cao (3840x2160 UHD & 1920x1080 FHD)
   kèm tỷ lệ chuẩn 16:9 (1.778) và file_path gốc trên CDN TMDB hoàn toàn miễn phí.
2. Nguồn bổ trợ (TMDB Official API khi có cấu hình TMDB_API_KEY / TMDB_READ_ACCESS_TOKEN):
   - Truy vấn Title Logo PNG trong suốt (/movie/{id}/images hoặc /tv/{id}/images)
   - Ưu tiên ngôn ngữ vi -> en -> null.
3. Cơ chế tải và lưu trữ bền vững (nếu bật S3 / Cloudflare R2).
"""

import logging
import os
from typing import Dict, Any, List, Optional, Tuple
from urllib.parse import urlparse
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from django.conf import settings
from django.utils import timezone

logger = logging.getLogger('core.services.tmdb_media')

TMDB_IMAGE_BASE_ORIGINAL = "https://image.tmdb.org/t/p/original"
TMDB_IMAGE_BASE_W1280 = "https://image.tmdb.org/t/p/w1280"
TMDB_IMAGE_BASE_W780 = "https://image.tmdb.org/t/p/w780"
TMDB_IMAGE_BASE_W500 = "https://image.tmdb.org/t/p/w500"
TMDB_IMAGE_BASE_W300 = "https://image.tmdb.org/t/p/w300"


class TMDBMediaEnricher:
    """Service làm giàu hình ảnh Textless Backdrop 1080p và Title Logo PNG."""

    def __init__(self):
        self.tmdb_api_key = getattr(settings, 'TMDB_API_KEY', '') or os.environ.get('TMDB_API_KEY', '')
        self.tmdb_read_token = os.environ.get('TMDB_READ_ACCESS_TOKEN', '')
        self.session = self._create_resilient_session()

    def _create_resilient_session(self) -> requests.Session:
        session = requests.Session()
        retries = Retry(
            total=1,
            connect=1,
            read=1,
            backoff_factor=0.3,
            status_forcelist=[429, 500, 502, 503, 504],
            raise_on_status=False
        )
        adapter = HTTPAdapter(max_retries=retries, pool_connections=10, pool_maxsize=20)
        session.mount('https://', adapter)
        session.mount('http://', adapter)
        session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Accept': 'application/json, text/plain, */*',
        })
        return session

    # --------------------------------------------------------------------------
    # 1. NGUỒN CHÍNH: PHIMAPI / KKPHIM (ZERO-COST, KHÔNG CẦN TMDB KEY)
    # --------------------------------------------------------------------------
    def fetch_phimapi_images(self, slug: str) -> Dict[str, Any]:
        """
        Gọi endpoint: https://phimapi.com/v1/api/phim/{slug}/images
        Trả về dict gồm: tmdb_id, tmdb_type, backdrops, posters
        """
        if not slug:
            return {'backdrops': [], 'posters': [], 'tmdb_id': None, 'tmdb_type': 'movie'}

        clean_slug = slug.strip().lower()
        url = f"https://phimapi.com/v1/api/phim/{clean_slug}/images"
        try:
            resp = self.session.get(url, timeout=(2.0, 4.0))
            if resp.status_code == 200:
                body = resp.json()
                data = body.get('data', {}) if isinstance(body, dict) else {}
                raw_images = data.get('images', [])
                tmdb_id = data.get('tmdb_id')
                tmdb_type = data.get('tmdb_type') or 'movie'

                backdrops = []
                posters = []
                for img in raw_images:
                    img_type = img.get('type')
                    if img_type == 'backdrop':
                        backdrops.append(img)
                    elif img_type == 'poster':
                        posters.append(img)

                return {
                    'backdrops': backdrops,
                    'posters': posters,
                    'tmdb_id': str(tmdb_id) if tmdb_id else None,
                    'tmdb_type': tmdb_type,
                }
            logger.info("Phimapi images endpoint returned status %d for slug %s", resp.status_code, clean_slug)
        except Exception as e:
            logger.warning("Error fetching phimapi images for slug %s: %s", clean_slug, e)

        # Fallback 2: Thử lấy tmdb_id từ endpoint thông tin phim https://phimapi.com/phim/{slug}
        try:
            fallback_url = f"https://phimapi.com/phim/{clean_slug}"
            resp = self.session.get(fallback_url, timeout=(2.0, 4.0))
            if resp.status_code == 200:
                body = resp.json()
                movie_data = body.get('movie', {})
                tmdb_info = movie_data.get('tmdb', {})
                tmdb_id = tmdb_info.get('id')
                tmdb_type = tmdb_info.get('type') or ('tv' if movie_data.get('type') in ('series', 'tvshows', 'hoathinh') else 'movie')
                return {
                    'backdrops': [],
                    'posters': [],
                    'tmdb_id': str(tmdb_id) if tmdb_id else None,
                    'tmdb_type': tmdb_type,
                }
        except Exception as e:
            logger.warning("Error fetching phimapi movie fallback for slug %s: %s", clean_slug, e)

        return {'backdrops': [], 'posters': [], 'tmdb_id': None, 'tmdb_type': 'movie'}

    # --------------------------------------------------------------------------
    # 2. NGUỒN TMDB CHÍNH THỨC (DÙNG CHO LOGO PNG & BỔ TRỢ KHI CÓ KEY)
    # --------------------------------------------------------------------------
    def fetch_tmdb_images(self, tmdb_id: str, media_type: str = 'movie') -> Dict[str, Any]:
        """
        Gọi trực tiếp TMDB API để lấy:
        - Logos PNG trong suốt (ưu tiên vi -> en -> null)
        - Backdrops Textless
        """
        if not tmdb_id:
            return {'logos': [], 'backdrops': [], 'posters': []}

        # Nếu không có TMDB API key, trả về rỗng an toàn
        if not self.tmdb_api_key and not self.tmdb_read_token:
            return {'logos': [], 'backdrops': [], 'posters': []}

        endpoint_type = 'tv' if media_type == 'tv' else 'movie'
        url = f"https://api.themoviedb.org/3/{endpoint_type}/{tmdb_id}/images"
        params = {
            'include_image_language': 'vi,en,null'
        }
        headers = {}
        if self.tmdb_read_token:
            headers['Authorization'] = f"Bearer {self.tmdb_read_token}"
        elif self.tmdb_api_key:
            params['api_key'] = self.tmdb_api_key

        try:
            resp = self.session.get(url, params=params, headers=headers, timeout=(3.05, 8.0))
            if resp.status_code == 200:
                data = resp.json()
                return {
                    'logos': data.get('logos', []),
                    'backdrops': data.get('backdrops', []),
                    'posters': data.get('posters', []),
                }
            logger.info("TMDB images API returned status %d for %s/%s", resp.status_code, endpoint_type, tmdb_id)
        except Exception as e:
            logger.warning("Error calling TMDB images API for %s/%s: %s", endpoint_type, tmdb_id, e)

        return {'logos': [], 'backdrops': [], 'posters': []}

    # --------------------------------------------------------------------------
    # 3. THUẬT TOÁN CHỌN ẢNH TEXTLESS BACKDROP VÀ TITLE LOGO CHUẨN ĐIỆN ẢNH
    # --------------------------------------------------------------------------
    @staticmethod
    def select_best_backdrop(backdrops: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """
        Lựa chọn ảnh Backdrop tốt nhất theo tiêu chuẩn FPT Play / OTT:
        1. Ưu tiên iso_639_1 is None (Ảnh textless sạch hoàn toàn không chữ)
        2. Tỷ lệ aspect_ratio nằm trong khoảng 1.65 - 1.95 (chuẩn 16:9 = 1.778)
        3. Độ phân giải cao nhất (Ưu tiên width >= 1920 hoặc 3840, tối thiểu >= 1280)
        4. Sắp xếp theo: Textless -> Width lớn nhất -> Vote average / Vote count
        """
        if not backdrops:
            return None

        candidates = []
        for b in backdrops:
            w = b.get('width', 0)
            h = b.get('height', 0)
            ar = b.get('aspect_ratio') or (w / h if h > 0 else 0)
            file_path = b.get('file_path')
            if not file_path:
                continue

            # Kiểm tra tỷ lệ nằm trong dải cho phép của ảnh ngang
            if not (1.60 <= ar <= 2.00):
                continue

            is_textless = (b.get('iso_639_1') is None or b.get('iso_639_1') == '')
            vote_avg = b.get('vote_average', 0.0)
            vote_count = b.get('vote_count', 0)

            # Điểm ưu tiên: Textless (100000) + Width (ví dụ 3840 hoặc 1920) + Vote
            score = (100000 if is_textless else 0) + (w * 10) + (vote_avg * 10) + vote_count
            candidates.append((score, b))

        if not candidates:
            # Fallback: lấy ảnh có width lớn nhất bất kỳ
            sorted_by_w = sorted(backdrops, key=lambda x: x.get('width', 0), reverse=True)
            return sorted_by_w[0] if sorted_by_w else None

        candidates.sort(key=lambda x: x[0], reverse=True)
        return candidates[0][1]

    @staticmethod
    def select_best_logo(logos: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """
        Lựa chọn Title Logo PNG trong suốt:
        1. Bắt buộc file đuôi .png (nền trong suốt)
        2. Ưu tiên ngôn ngữ: 'vi' -> 'en' -> None/khác
        3. Ưu tiên logo nằm ngang (aspect_ratio >= 1.2) để cân đối trên giao diện
        4. Sắp xếp theo điểm vote và độ phân giải
        """
        if not logos:
            return None

        candidates = []
        for l in logos:
            file_path = l.get('file_path', '')
            if not file_path.lower().endswith('.png'):
                continue

            lang = (l.get('iso_639_1') or '').lower()
            lang_score = 3000 if lang == 'vi' else (2000 if lang == 'en' else 1000)
            w = l.get('width', 0)
            h = l.get('height', 0)
            ar = l.get('aspect_ratio') or (w / h if h > 0 else 1.0)
            ar_bonus = 500 if ar >= 1.5 else (200 if ar >= 1.0 else 0)
            vote_avg = l.get('vote_average', 0.0)

            score = lang_score + ar_bonus + w + (vote_avg * 10)
            candidates.append((score, l))

        if not candidates:
            return None

        candidates.sort(key=lambda x: x[0], reverse=True)
        return candidates[0][1]

    # --------------------------------------------------------------------------
    # 4. TRÍCH XUẤT THƯ VIỆN GALLERY CHO ADMIN CHỌN BẰNG MẮT
    # --------------------------------------------------------------------------
    def get_gallery(self, movie) -> Dict[str, Any]:
        """
        Lấy toàn bộ thư viện ảnh Textless Backdrops và Title Logos từ cả Phimapi và TMDB
        để phục vụ Modal chọn trực quan trong Studio Quản trị /admin.
        """
        slug = getattr(movie, 'slug', '') or ''
        tmdb_id = getattr(movie, 'tmdb_id', '') or ''
        media_type = getattr(movie, 'tmdb_media_type', 'movie') or ('tv' if getattr(movie, 'type', '') in ('series', 'tvshows', 'hoathinh') else 'movie')

        # 1. Kéo từ Phimapi
        phimapi_data = self.fetch_phimapi_images(slug)
        resolved_tmdb_id = tmdb_id or phimapi_data.get('tmdb_id')
        resolved_type = phimapi_data.get('tmdb_type') or media_type

        # 2. Kéo từ TMDB nếu có id
        tmdb_data = {'logos': [], 'backdrops': [], 'posters': []}
        if resolved_tmdb_id:
            tmdb_data = self.fetch_tmdb_images(resolved_tmdb_id, resolved_type)

        # Gom và khử trùng lặp file_path cho backdrops
        all_backdrops = []
        seen_paths = set()
        for b in (phimapi_data.get('backdrops', []) + tmdb_data.get('backdrops', [])):
            fp = b.get('file_path')
            if fp and fp not in seen_paths:
                seen_paths.add(fp)
                w = b.get('width', 0)
                h = b.get('height', 0)
                all_backdrops.append({
                    'file_path': fp,
                    'width': w,
                    'height': h,
                    'aspect_ratio': round(b.get('aspect_ratio') or (w / h if h > 0 else 0), 3),
                    'iso_639_1': b.get('iso_639_1'),
                    'original_url': f"{TMDB_IMAGE_BASE_ORIGINAL}{fp}",
                    'w1280_url': f"{TMDB_IMAGE_BASE_W1280}{fp}",
                    'w780_url': f"{TMDB_IMAGE_BASE_W780}{fp}",
                    'preview_thumb': f"{TMDB_IMAGE_BASE_W300}{fp}",
                    'is_textless': b.get('iso_639_1') is None or b.get('iso_639_1') == '',
                })

        # Sắp xếp backdrops: Textless trước, độ phân giải cao giảm dần
        all_backdrops.sort(key=lambda x: (1 if x['is_textless'] else 0, x['width']), reverse=True)

        # Danh sách logos PNG
        all_logos = []
        seen_logos = set()
        for l in tmdb_data.get('logos', []):
            fp = l.get('file_path')
            if fp and fp.lower().endswith('.png') and fp not in seen_logos:
                seen_logos.add(fp)
                all_logos.append({
                    'file_path': fp,
                    'width': l.get('width', 0),
                    'height': l.get('height', 0),
                    'iso_639_1': l.get('iso_639_1'),
                    'url': f"{TMDB_IMAGE_BASE_W500}{fp}",
                    'original_url': f"{TMDB_IMAGE_BASE_ORIGINAL}{fp}",
                    'preview_thumb': f"{TMDB_IMAGE_BASE_W300}{fp}",
                })

        all_logos.sort(key=lambda x: (1 if x['iso_639_1'] == 'vi' else (0.5 if x['iso_639_1'] == 'en' else 0)), reverse=True)

        return {
            'movie_id': str(movie._id),
            'movie_name': movie.name,
            'slug': slug,
            'tmdb_id': resolved_tmdb_id,
            'tmdb_type': resolved_type,
            'current_hero_backdrop': getattr(movie, 'hero_backdrop_url', '') or getattr(movie, 'backdrop_url', ''),
            'current_title_logo': getattr(movie, 'title_logo_url', ''),
            'current_focal_x': getattr(movie, 'hero_focal_x', 50),
            'current_focal_y': getattr(movie, 'hero_focal_y', 20),
            'backdrops': all_backdrops,
            'logos': all_logos,
        }

    # --------------------------------------------------------------------------
    # 5. TIẾN TRÌNH LÀM GIÀU ẢNH CHO 1 BỘ PHIM (ENRICH MOVIE)
    # --------------------------------------------------------------------------
    def enrich_movie(self, movie, force: bool = False) -> Dict[str, Any]:
        """
        Thực hiện kéo và gán ảnh nét nhất + logo cho Movie (và HeroBannerItem liên kết).
        """
        # Nếu đã làm giàu và không ép buộc (force=False), bỏ qua
        if not force and getattr(movie, 'hero_backdrop_url', None) and getattr(movie, 'tmdb_enriched_at', None):
            return {
                'status': 'skipped',
                'detail': 'Phim đã có hero_backdrop_url và đã được enriched.',
                'movie_id': str(movie._id),
            }

        slug = getattr(movie, 'slug', '') or ''
        phimapi_res = self.fetch_phimapi_images(slug)
        tmdb_id = getattr(movie, 'tmdb_id', '') or phimapi_res.get('tmdb_id')
        media_type = phimapi_res.get('tmdb_type') or ('tv' if getattr(movie, 'type', '') in ('series', 'tvshows', 'hoathinh') else 'movie')

        # Cập nhật tmdb_id nếu chưa có
        if tmdb_id and not getattr(movie, 'tmdb_id', None):
            movie.tmdb_id = tmdb_id
            movie.tmdb_media_type = media_type

        # 1. Chọn backdrop tốt nhất từ Phimapi
        best_backdrop = self.select_best_backdrop(phimapi_res.get('backdrops', []))

        # 2. Kéo logo từ TMDB nếu có id và TMDB key
        tmdb_res = {'logos': [], 'backdrops': []}
        if tmdb_id:
            tmdb_res = self.fetch_tmdb_images(tmdb_id, media_type)

        # Nếu phimapi chưa có backdrop đạt chuẩn >= 1280, thử lấy từ TMDB
        if not best_backdrop and tmdb_res.get('backdrops'):
            best_backdrop = self.select_best_backdrop(tmdb_res.get('backdrops', []))

        best_logo = self.select_best_logo(tmdb_res.get('logos', []))

        updated_fields = []

        if best_backdrop:
            fp = best_backdrop['file_path']
            original_url = f"{TMDB_IMAGE_BASE_ORIGINAL}{fp}"
            card_url = f"{TMDB_IMAGE_BASE_W780}{fp}"
            w = best_backdrop.get('width', 0)
            h = best_backdrop.get('height', 0)

            movie.hero_backdrop_url = original_url
            movie.card_backdrop_url = card_url
            movie.backdrop_url = card_url
            movie.backdrop_width = w
            movie.backdrop_height = h
            movie.backdrop_aspect_ratio = round(w / h, 3) if h > 0 else 1.778
            movie.is_hero_eligible = (w >= 1280 and 1.65 <= (w / h if h > 0 else 0) <= 1.95)
            movie.backdrop_checked_url = original_url
            movie.backdrop_checked_at = timezone.now()
            updated_fields.extend([
                'hero_backdrop_url', 'card_backdrop_url', 'backdrop_url',
                'backdrop_width', 'backdrop_height', 'backdrop_aspect_ratio',
                'is_hero_eligible', 'backdrop_checked_url', 'backdrop_checked_at',
            ])

        if best_logo:
            fp = best_logo['file_path']
            movie.title_logo_url = f"{TMDB_IMAGE_BASE_W500}{fp}"
            updated_fields.append('title_logo_url')

        movie.tmdb_enriched_at = timezone.now()
        updated_fields.extend(['tmdb_enriched_at', 'tmdb_id', 'tmdb_media_type'])

        movie.save(update_fields=list(set(updated_fields)))

        # Nếu phim này đang được gắn làm HeroBannerItem, cập nhật luôn HeroBannerItem
        from core.models import HeroBannerItem
        hero_items = HeroBannerItem.objects.filter(movie=movie)
        for h_item in hero_items:
            hero_updated = False
            if best_backdrop and not h_item.custom_backdrop:
                h_item.hero_backdrop_url = f"{TMDB_IMAGE_BASE_ORIGINAL}{best_backdrop['file_path']}"
                hero_updated = True
            if best_logo and not h_item.title_logo_url:
                h_item.title_logo_url = f"{TMDB_IMAGE_BASE_W500}{best_logo['file_path']}"
                hero_updated = True
            if hero_updated:
                h_item.save(update_fields=['hero_backdrop_url', 'title_logo_url'])

        return {
            'status': 'success',
            'movie_id': str(movie._id),
            'movie_name': movie.name,
            'hero_backdrop_url': movie.hero_backdrop_url,
            'title_logo_url': movie.title_logo_url,
            'is_hero_eligible': movie.is_hero_eligible,
            'width': movie.backdrop_width,
            'height': movie.backdrop_height,
        }
