import json

from django.core.cache import cache
from rest_framework import serializers

from core.models import Actor, Category, Collection, Episode, Movie, Review, SystemSetting
from core.services.cdn_rewriter import normalize_audio_type, rewrite_hero_video_to_cdn
from core.services.kkphim_sync_service import compute_server_priority
from core.services.security import sanitize_direct_stream_url

from .common import (
    _SENSITIVE_SOURCE_FIELDS,
    _SOURCE_DOMAIN_RE,
    _annotate_group_servers_with_audio,
    _audio_type_key,
    _extract_client_ip,
    _extract_effective_embed,
    _extract_effective_hls,
    _extract_effective_mp4,
    _get_primary_image_orientation_mode,
    _get_primary_legacy_node_id,
    _has_active_embed_node,
    _has_active_hls_node,
    _has_active_mp4_node,
    _is_admin_request,
    _is_allowed_episode,
    _is_templated_or_dynamic_node,
    _node_allows_streamc,
    _normalize_poster_url,
    _wrap_hls_for_public,
    build_episode_servers_payload,
    get_active_server_nodes_config,
)


class ActorSerializer(serializers.ModelSerializer):
    class Meta:
        model = Actor
        fields = '__all__'

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if not _is_admin_request(self.context):
            if data.get('avatar_url'):
                data['avatar_url'] = _normalize_poster_url(data['avatar_url'])
            if data.get('image'):
                data['image'] = _normalize_poster_url(data['image'])
        return data


class CategorySerializer(serializers.ModelSerializer):
    movie_count = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = Category
        fields = '__all__'

    def get_movie_count(self, obj):
        annotated = getattr(obj, 'annotated_movie_count', None)
        if annotated is not None:
            return annotated
        return obj.movies.count()


class ReviewSerializer(serializers.ModelSerializer):
    class Meta:
        model = Review
        fields = '__all__'

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get('request')
        is_staff = bool(
            request
            and getattr(request, 'user', None)
            and request.user.is_authenticated
            and request.user.is_staff
        )
        if not is_staff:
            data.pop('is_flagged', None)
            data.pop('flagged_reason', None)
            data.pop('is_hidden', None)
        return data


class ReviewMiniSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(source='_id', read_only=True)
    user_name = serializers.SerializerMethodField()
    movie_title = serializers.CharField(source='movie.name', read_only=True)
    movie_slug = serializers.CharField(source='movie.slug', read_only=True)
    movie_poster = serializers.CharField(source='movie.poster_url', read_only=True)

    class Meta:
        model = Review
        fields = [
            'id', '_id', 'movie', 'movie_title', 'movie_slug', 'movie_poster',
            'name', 'user_name', 'rating', 'comment', 'episode_number', 'createdAt'
        ]

    def get_user_name(self, obj):
        if obj.name:
            return obj.name
        if obj.user:
            return obj.user.first_name or obj.user.username
        return 'Người xem MeoPhim'

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if not _is_admin_request(self.context) and data.get('movie_poster'):
            data['movie_poster'] = _normalize_poster_url(data['movie_poster'])
        return data


class EpisodeSerializer(serializers.ModelSerializer):
    signed_hls_url = serializers.SerializerMethodField(read_only=True)
    playback_url = serializers.SerializerMethodField(read_only=True)
    episode_number = serializers.SerializerMethodField(read_only=True)
    subtitles = serializers.SerializerMethodField(read_only=True)
    audio_tracks = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = Episode
        fields = '__all__'

    def get_episode_number(self, obj):
        return getattr(obj, 'number', 1) or 1

    def get_playback_url(self, obj):
        effective_hls = _extract_effective_hls(obj)
        raw_mp4 = _extract_effective_mp4(obj)
        raw_embed = _extract_effective_embed(obj)
        if _is_admin_request(self.context):
            return effective_hls or raw_mp4 or raw_embed
        active_nodes = get_active_server_nodes_config()
        if not active_nodes:
            return ''
        if effective_hls and _has_active_hls_node(active_nodes):
            client_ip = _extract_client_ip(self.context)
            return _wrap_hls_for_public(effective_hls, client_ip=client_ip)
        if raw_mp4 and _has_active_mp4_node(active_nodes):
            return raw_mp4
        if raw_embed and _has_active_embed_node(active_nodes):
            return raw_embed
        return ''

    def get_signed_hls_url(self, obj):
        return self.get_playback_url(obj)

    def get_subtitles(self, obj):
        try:
            subs = json.loads(obj.subtitles_json or '[]')
            if not _is_admin_request(self.context) and isinstance(subs, list):
                return [s for s in subs if isinstance(s, dict) and not _SOURCE_DOMAIN_RE.search(str(s.get('url', '')))]
            return subs
        except Exception:
            return []

    def get_audio_tracks(self, obj):
        try:
            return json.loads(obj.audio_tracks_json or '[]')
        except Exception:
            return []

    def to_representation(self, instance):
        data = super().to_representation(instance)
        try:
            subs = json.loads(instance.subtitles_json or '[]')
            if not _is_admin_request(self.context) and isinstance(subs, list):
                data['subtitles'] = [s for s in subs if isinstance(s, dict) and not _SOURCE_DOMAIN_RE.search(str(s.get('url', '')))]
            else:
                data['subtitles'] = subs
        except Exception:
            data['subtitles'] = []
        try:
            data['audio_tracks'] = json.loads(instance.audio_tracks_json or '[]')
        except Exception:
            data['audio_tracks'] = []

        effective_hls = _extract_effective_hls(instance)
        raw_m3u8 = (instance.raw_m3u8_url or '').strip() or effective_hls
        raw_embed_admin = (instance.embed_url or instance.url or '').strip()
        raw_embed = _extract_effective_embed(instance)
        data['episode_number'] = getattr(instance, 'number', 1) or 1

        if _is_admin_request(self.context):
            data['raw_m3u8_url'] = raw_m3u8
            data['m3u8_url'] = raw_m3u8
            data['embed_url'] = raw_embed_admin
            if effective_hls:
                data['stream_type'] = 'hls'
            elif raw_embed_admin:
                data['stream_type'] = 'embed'
            return data

        # Public non-admin request: STRICT ZERO-TRACE SANITIZATION + SINGLE CDN
        client_ip = _extract_client_ip(self.context)
        active_nodes = get_active_server_nodes_config()
        active_embed = _has_active_embed_node(active_nodes)
        active_mp4 = _has_active_mp4_node(active_nodes)
        active_hls = _has_active_hls_node(active_nodes)
        raw_mp4 = _extract_effective_mp4(instance)
        if not active_nodes:
            data['playback_url'] = ''
            data['signed_hls_url'] = ''
            data['hls_url'] = ''
        elif effective_hls and active_hls:
            playback_url = _wrap_hls_for_public(effective_hls, client_ip=client_ip)
            data['playback_url'] = playback_url
            data['signed_hls_url'] = playback_url
            data['hls_url'] = playback_url
            data['stream_type'] = 'hls'
        elif raw_mp4 and active_mp4:
            data['playback_url'] = raw_mp4
            data['signed_hls_url'] = ''
            data['hls_url'] = ''
            data['stream_type'] = 'mp4'
        elif raw_embed and active_embed:
            clean_path = raw_embed.lower().split('?', 1)[0]
            is_direct_mp4 = clean_path.endswith(('.mp4', '.webm', '.mov', '.m4v'))
            data['playback_url'] = raw_embed
            data['signed_hls_url'] = ''
            data['hls_url'] = ''
            data['stream_type'] = 'mp4' if is_direct_mp4 else 'embed'
        else:
            data['playback_url'] = ''
            data['signed_hls_url'] = ''
            data['hls_url'] = ''

        # Normalize audio_type strictly into Vietsub / Thuyết Minh / Lồng Tiếng
        raw_audio_hint = getattr(instance, 'audio_type', '') or data.get('server_name') or ''
        audio_lbl, _ = normalize_audio_type(raw_audio_hint)
        data['audio_type'] = audio_lbl
        data['audio_label'] = audio_lbl
        data['server_name'] = audio_lbl

        if data.get('thumbnail_url'):
            data['thumbnail_url'] = _normalize_poster_url(data['thumbnail_url'])

        if instance.server and instance.server.priority is not None:
            data['priority'] = instance.server.priority

        # Remove all raw upstream URL fields and internal secrets
        for field in _SENSITIVE_SOURCE_FIELDS + ('url',):
            data.pop(field, None)

        if active_embed and raw_embed:
            data['link_embed'] = raw_embed

        if data.get('subtitle_vtt_url') and _SOURCE_DOMAIN_RE.search(str(data['subtitle_vtt_url'])):
            data['subtitle_vtt_url'] = ''

        return data


# Alias for legacy compatibility
EpisodeSerialize = EpisodeSerializer


class MovieCardSerializer(serializers.ModelSerializer):
    """
    High-performance, lightweight serializer for movie cards, home sections, and listings.
    Omits heavy ManyToMany relationships (actors, directors, categories) and subtitles/encryption
    to completely eliminate N+1 database queries and slash API payload sizes.
    """
    labels = serializers.SerializerMethodField(read_only=True)
    image_orientation_mode = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = Movie
        fields = [
            '_id',
            'name',
            'slug',
            'origin_name',
            'poster_url',
            'thumb_url',
            'backdrop_url',
            'hero_backdrop_url',
            'card_backdrop_url',
            'image',
            'description',
            'total_episodes',
            'episode_current',
            'episode_total',
            'image_orientation_mode',
            'rating',
            'year',
            'quality_status',
            'labels_json',
            'labels',
            'isMovie',
            'stream_type',
            'views',
            'numReviews',
            'times',
            'genres',
            'country',
            'trailer_url',
            'hero_video_source_url',
            'hero_video_desktop_url',
            'hero_video_mobile_url',
            'hero_video_status',
            'hero_video_clip_start',
            'hero_video_clip_length',
            'releasedAt',
            'createdAt',
        ]

    def get_labels(self, obj):
        try:
            return json.loads(obj.labels_json or '["FHD","Vietsub"]')
        except Exception:
            return ['FHD', 'Vietsub']

    def get_image_orientation_mode(self, obj):
        if isinstance(self.context, dict):
            cached_mode = self.context.get('image_orientation_mode')
            if cached_mode:
                return cached_mode
            active_nodes = self.context.get('active_nodes')
            return _get_primary_image_orientation_mode(active_nodes=active_nodes)
        return _get_primary_image_orientation_mode()

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if not _is_admin_request(self.context):
            for img_field in ('poster_url', 'thumb_url', 'backdrop_url', 'hero_backdrop_url', 'card_backdrop_url', 'image'):
                if data.get(img_field):
                    data[img_field] = _normalize_poster_url(data[img_field])
            for vid_field in ('hero_video_source_url', 'hero_video_desktop_url', 'hero_video_mobile_url'):
                if data.get(vid_field):
                    data[vid_field] = rewrite_hero_video_to_cdn(data[vid_field])
        return data


class MovieMiniSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(source='_id', read_only=True)

    class Meta:
        model = Movie
        fields = [
            'id', '_id', 'name', 'slug', 'origin_name', 'poster_url', 'thumb_url',
            'backdrop_url', 'hero_backdrop_url', 'card_backdrop_url', 'title_logo_url',
            'hero_focal_x', 'hero_focal_y',
            'backdrop_width', 'backdrop_height', 'backdrop_aspect_ratio',
            'backdrop_sharpness', 'is_hero_eligible', 'hero_excluded',
            'trailer_url',
            'hero_video_source_url', 'hero_video_desktop_url', 'hero_video_mobile_url',
            'hero_video_status', 'hero_video_clip_start', 'hero_video_clip_length',
            'genres', 'country', 'year', 'release_year',
            'quality_status', 'quality', 'status', 'rating', 'tmdb_rating', 'views', 'view_total',
            'numReviews', 'type',
            'description', 'age_rating', 'times', 'isMovie', 'labels_json',
            'episode_current', 'episode_total', 'lang',
        ]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if not _is_admin_request(self.context):
            for img_field in (
                'poster_url', 'thumb_url', 'backdrop_url', 'hero_backdrop_url',
                'card_backdrop_url', 'title_logo_url',
            ):
                if data.get(img_field):
                    data[img_field] = _normalize_poster_url(data[img_field])
            for vid_field in ('hero_video_source_url', 'hero_video_desktop_url', 'hero_video_mobile_url'):
                if data.get(vid_field):
                    data[vid_field] = rewrite_hero_video_to_cdn(data[vid_field])
        return data


class MovieSerializer(serializers.ModelSerializer):
    labels = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = Movie
        fields = '__all__'

    def get_labels(self, obj):
        try:
            return json.loads(obj.labels_json or '["FHD","Vietsub"]')
        except Exception:
            return ['FHD', 'Vietsub']

    def to_representation(self, instance):
        data = super().to_representation(instance)
        try:
            data['labels'] = json.loads(instance.labels_json or '["FHD","Vietsub"]')
        except Exception:
            data['labels'] = ['FHD', 'Vietsub']

        if not _is_admin_request(self.context):
            for img_field in (
                'poster_url', 'thumb_url', 'backdrop_url', 'hero_backdrop_url',
                'card_backdrop_url', 'title_logo_url', 'image',
            ):
                if data.get(img_field):
                    data[img_field] = _normalize_poster_url(data[img_field])
            data['hls_url'] = ''
            data['url'] = ''
            data['source_provider'] = 'MeoPhim VIP CDN'
            data.pop('encryption_key_hex', None)
            data.pop('encryption_iv_hex', None)
        return data


class CollectionSerializer(serializers.ModelSerializer):
    movie_count = serializers.SerializerMethodField(read_only=True)
    movies = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = Collection
        fields = '__all__'

    def get_movie_count(self, obj):
        if hasattr(obj, '_prefetched_objects_cache') and 'movies' in obj._prefetched_objects_cache:
            return len(obj.movies.all())
        return obj.movies.count()

    def get_movies(self, obj):
        is_adm = _is_admin_request(self.context)
        if hasattr(obj, '_prefetched_objects_cache') and 'movies' in obj._prefetched_objects_cache:
            movies = list(obj.movies.all())[:12]
        else:
            movies = obj.movies.all()[:12]
        return [{
            '_id': str(m._id),
            'name': m.name,
            'slug': m.slug,
            'poster_url': _normalize_poster_url(m.poster_url, is_admin=is_adm),
            'thumb_url': _normalize_poster_url(m.thumb_url, is_admin=is_adm),
            'year': m.year,
            'isMovie': m.isMovie,
            'rating': str(m.rating),
        } for m in movies]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if not _is_admin_request(self.context) and data.get('cover_url'):
            data['cover_url'] = _normalize_poster_url(data['cover_url'])
        return data


class ActorDetailSerialize(serializers.ModelSerializer):
    movies = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = Actor
        fields = '__all__'

    def get_movies(self, obj):
        movies = obj.movie_actor.prefetch_related('actors', 'directors', 'categories').all()
        serializer = MovieSerializer(movies, many=True, context=self.context)
        return serializer.data


class MovieDetailSerializer(serializers.ModelSerializer):
    reviews = serializers.SerializerMethodField(read_only=True)
    actors = ActorSerializer(many=True, read_only=True)
    episodes = serializers.SerializerMethodField(read_only=True)
    server_groups = serializers.SerializerMethodField(read_only=True)
    server_sections = serializers.SerializerMethodField(read_only=True)
    audio_tracks = serializers.SerializerMethodField(read_only=True)
    episodes_by_audio = serializers.SerializerMethodField(read_only=True)
    servers = serializers.SerializerMethodField(read_only=True)
    signed_hls_url = serializers.SerializerMethodField(read_only=True)
    subtitles = serializers.SerializerMethodField(read_only=True)
    labels = serializers.SerializerMethodField(read_only=True)
    schedule = serializers.SerializerMethodField(read_only=True)
    seo = serializers.SerializerMethodField(read_only=True)
    stream_status = serializers.SerializerMethodField(read_only=True)
    image_orientation_mode = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = Movie
        fields = '__all__'

    def get_image_orientation_mode(self, obj):
        if isinstance(self.context, dict):
            cached_mode = self.context.get('image_orientation_mode')
            if cached_mode:
                return cached_mode
            active_nodes = self.context.get('active_nodes')
            return _get_primary_image_orientation_mode(active_nodes=active_nodes)
        return _get_primary_image_orientation_mode()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._episodes_cache = {}

    def _get_episodes_bundle(self, obj) -> dict:
        """
        Compute episodes + server_groups ONLY ONCE per obj._id per serializer instance
        and cache on self._episodes_cache so get_episodes(), get_servers(),
        get_stream_status(), and get_server_groups() never duplicate work.
        """
        cache_map = getattr(self, '_episodes_cache', None)
        if cache_map is None:
            cache_map = {}
            self._episodes_cache = cache_map

        obj_key = str(getattr(obj, '_id', None) or id(obj))
        if obj_key not in cache_map:
            cache_map[obj_key] = self._build_episodes_and_groups(obj)
        return cache_map[obj_key]

    def _build_episodes_and_groups(self, obj) -> dict:
        if _is_admin_request(self.context):
            episodes_qs = obj.episode_set.select_related('server', 'server_node', 'server__server_node').all().order_by(
                'season', 'number', 'priority', 'server_name'
            )
            filtered_eps = list(episodes_qs)
            filtered_eps.sort(
                key=lambda ep: (
                    getattr(ep, 'season', 1) or 1,
                    getattr(ep, 'number', 1) or 1,
                    compute_server_priority(getattr(ep, 'server_name', '') or '', 0),
                    getattr(ep, 'priority', 99) if getattr(ep, 'priority', None) is not None else 99,
                    str(getattr(ep, 'server_name', '') or ''),
                )
            )
            serialized_eps = EpisodeSerializer(filtered_eps, many=True, context=self.context).data

            admin_groups_map = {}
            for ep_data in serialized_eps:
                s_name = ep_data.get('server_name') or 'Direct'
                if s_name not in admin_groups_map:
                    pri = compute_server_priority(s_name, len(admin_groups_map) + 1)
                    admin_groups_map[s_name] = {
                        'server_name': s_name,
                        'label': s_name,
                        'priority': pri,
                        'provider': ep_data.get('server_kind') or 'cdn',
                        'episodes': [],
                    }
                admin_groups_map[s_name]['episodes'].append(ep_data)

            sorted_admin_groups = sorted(
                admin_groups_map.values(),
                key=lambda g: (g.get('priority', 99), g.get('server_name', '')),
            )
            for grp in sorted_admin_groups:
                grp['episode_count'] = len(grp['episodes'])

            return {
                'episodes': serialized_eps,
                'server_groups': sorted_admin_groups,
                'server_sections': [],
            }

        active_nodes = get_active_server_nodes_config()
        if not active_nodes:
            return {
                'episodes': [],
                'server_groups': [],
                'server_sections': [],
                'audio_tracks': [],
                'episodes_by_audio': {},
                'servers': [],
            }

        active_node_map = {str(n['_id']): n for n in active_nodes if n.get('_id')}
        active_node_ids = set(active_node_map.keys())
        active_embed = _has_active_embed_node(active_nodes)
        active_mp4 = _has_active_mp4_node(active_nodes)
        active_hls = _has_active_hls_node(active_nodes)
        has_dynamic_active_nodes = any(_is_templated_or_dynamic_node(n) for n in active_nodes)
        primary_legacy_node_id = _get_primary_legacy_node_id(active_nodes)
        movie_slug_ctx = str(getattr(obj, 'slug', '') or getattr(obj, '_id', '') or '').strip()

        prefetched = getattr(obj, 'prefetched_active_episodes', None)
        if prefetched is not None:
            episodes = [
                ep for ep in prefetched
                if getattr(ep, 'is_active', True)
                and _is_allowed_episode(ep, allow_inactive_node=has_dynamic_active_nodes)
            ]
        else:
            episodes = [
                ep for ep in obj.episode_set.select_related('server', 'server_node', 'server__server_node').filter(is_active=True).order_by(
                    'season', 'number', 'priority', 'server_name'
                )
                if _is_allowed_episode(ep, allow_inactive_node=has_dynamic_active_nodes)
            ]

        # Group valid episodes strictly by canonical audio_type (Vietsub=1, Thuyết Minh=2, Lồng Tiếng=3)
        # and filter strictly to active Admin ServerNodes (closing server_node=NULL leak B-C1).
        group_meta: dict[str, dict] = {}
        group_ep_buckets: dict[str, dict] = {}
        node_audio_buckets: dict[str, dict[str, dict]] = {}
        node_audio_meta: dict[str, dict[str, dict]] = {}

        def _append_ep_to_bucket(
            target_buckets: dict,
            ep_key,
            ep_obj,
            ep_season: int,
            ep_number: int,
            ep_slug: str,
            eff_node_id: str,
            node_active: bool,
            r_hls: str,
            r_mp4: str,
            r_embed: str,
        ) -> None:
            bkt = target_buckets.setdefault(
                ep_key,
                {
                    'm3u8': [],
                    'mp4': [],
                    'embed': [],
                    'ep': ep_obj,
                    'season': ep_season,
                    'number': ep_number,
                    'slug': ep_slug,
                    'sort_key': (ep_season, ep_number, ep_slug),
                    'node_streams': {},
                },
            )
            if node_active and eff_node_id:
                ns_entry = bkt['node_streams'].setdefault(eff_node_id, {'m3u8': [], 'mp4': [], 'embed': []})
                if r_hls:
                    if r_hls not in bkt['m3u8']:
                        bkt['m3u8'].append(r_hls)
                    if r_hls not in ns_entry['m3u8']:
                        ns_entry['m3u8'].append(r_hls)
                if r_mp4:
                    if r_mp4 not in bkt['mp4']:
                        bkt['mp4'].append(r_mp4)
                    if r_mp4 not in ns_entry['mp4']:
                        ns_entry['mp4'].append(r_mp4)
                if r_embed and active_embed:
                    if r_embed not in bkt['embed']:
                        bkt['embed'].append(r_embed)
                    if r_embed not in ns_entry['embed']:
                        ns_entry['embed'].append(r_embed)

        for ep in episodes:
            if not _is_allowed_episode(ep, allow_inactive_node=has_dynamic_active_nodes):
                continue
            ep_srv = getattr(ep, 'server', None)
            if ep_srv is not None and not getattr(ep_srv, 'is_active', True):
                continue

            raw_ep_node_id = str(
                getattr(ep, 'server_node_id', None)
                or (getattr(ep_srv, 'server_node_id', None) if ep_srv else None)
                or ''
            )
            if raw_ep_node_id:
                is_ep_node_active = raw_ep_node_id in active_node_ids
                effective_node_id = raw_ep_node_id if is_ep_node_active else ''
            else:
                # B-C1: Only allow legacy server_node_id=None episodes when an active primary node owns them
                is_ep_node_active = bool(primary_legacy_node_id) and bool(getattr(ep, 'is_active', True))
                effective_node_id = primary_legacy_node_id if is_ep_node_active else ''

            if not is_ep_node_active and not has_dynamic_active_nodes:
                continue

            raw_hls = ''
            raw_mp4 = ''
            raw_embed = ''
            if is_ep_node_active:
                raw_hls = _extract_effective_hls(ep)
                if not raw_hls and ep_srv is not None and getattr(ep_srv, 'm3u8_url', ''):
                    raw_hls = sanitize_direct_stream_url(str(ep_srv.m3u8_url), is_hls=True)
                raw_mp4 = _extract_effective_mp4(ep)
                raw_embed = _extract_effective_embed(ep)
                if not raw_embed and ep_srv is not None and getattr(ep_srv, 'embed_url', ''):
                    raw_embed = sanitize_direct_stream_url(str(ep_srv.embed_url), is_hls=False)

                ep_node_cfg = active_node_map.get(effective_node_id)
                if not _node_allows_streamc(ep_node_cfg) and (
                    (raw_hls and 'streamc.xyz' in raw_hls.lower())
                    or (raw_mp4 and 'streamc.xyz' in raw_mp4.lower())
                    or (raw_embed and 'streamc.xyz' in raw_embed.lower())
                ):
                    if not has_dynamic_active_nodes:
                        continue
                    raw_hls = ''
                    raw_mp4 = ''
                    raw_embed = ''

                has_playable_ep_url = (
                    (bool(raw_hls) and active_hls)
                    or (bool(raw_mp4) and active_mp4)
                    or (bool(raw_embed) and active_embed)
                )
                if not has_playable_ep_url and not has_dynamic_active_nodes:
                    continue

            raw_audio_hint = (
                getattr(ep, 'audio_type', None)
                or (getattr(ep_srv, 'audio_type', None) if ep_srv else None)
                or getattr(ep, 'server_name', None)
                or (ep_srv.server_name if ep_srv else '')
                or ''
            )
            audio_label, audio_priority = normalize_audio_type(raw_audio_hint)

            if audio_label not in group_meta:
                group_meta[audio_label] = {
                    'key': _audio_type_key(audio_label),
                    'audio_type': audio_label,
                    'server_name': audio_label,
                    'label': audio_label,
                    'priority': audio_priority,
                }

            ep_season = int(getattr(ep, 'season', 1) or 1)
            ep_number = int(getattr(ep, 'number', 1) or 1)
            ep_slug = str(getattr(ep, 'slug', '') or f"tap-{ep_number}").strip()
            ep_key = (ep_season, ep_number) if ep_number > 0 else (ep_season, ep_slug)
            grp_buckets = group_ep_buckets.setdefault(audio_label, {})
            _append_ep_to_bucket(
                grp_buckets, ep_key, ep, ep_season, ep_number, ep_slug,
                effective_node_id, is_ep_node_active, raw_hls, raw_mp4, raw_embed,
            )
            if is_ep_node_active and effective_node_id:
                n_meta_map = node_audio_meta.setdefault(effective_node_id, {})
                if audio_label not in n_meta_map:
                    n_meta_map[audio_label] = {
                        'key': _audio_type_key(audio_label),
                        'audio_type': audio_label,
                        'server_name': audio_label,
                        'label': audio_label,
                        'priority': audio_priority,
                    }
                n_ep_buckets = node_audio_buckets.setdefault(effective_node_id, {}).setdefault(audio_label, {})
                _append_ep_to_bucket(
                    n_ep_buckets, ep_key, ep, ep_season, ep_number, ep_slug,
                    effective_node_id, True, raw_hls, raw_mp4, raw_embed,
                )

        client_ip = _extract_client_ip(self.context)

        sorted_groups = sorted(
            group_meta.values(),
            key=lambda g: (g['priority'], g['label']),
        )

        # Cache serialized base EpisodeSerializer data once per ORM ep._id
        ep_base_cache = {}
        server_groups_payload = []
        ep_combined_by_key = {}
        used_server_nodes: dict[str, dict] = {}

        for grp in sorted_groups:
            audio_label = grp['audio_type']
            audio_priority = grp['priority']
            grp_buckets = group_ep_buckets.get(audio_label) or {}
            group_episodes = []

            ordered_ep_keys = sorted(
                grp_buckets.keys(),
                key=lambda k: grp_buckets[k]['sort_key'],
            )
            for ep_key in ordered_ep_keys:
                bucket = grp_buckets[ep_key]
                rep_ep = bucket['ep']
                ep_ctx = {
                    'slug': movie_slug_ctx,
                    'ep': bucket['number'],
                    'episode': bucket['number'],
                    'season': bucket['season'],
                    'audio_type': audio_label,
                    'audio': audio_label,
                }
                raw_servers = build_episode_servers_payload(
                    bucket['m3u8'],
                    bucket['embed'],
                    client_ip=client_ip,
                    active_nodes=active_nodes,
                    node_streams=bucket['node_streams'],
                    episode_context=ep_ctx,
                )
                if not raw_servers:
                    continue

                annotated_servers = _annotate_group_servers_with_audio(
                    raw_servers,
                    audio_label=audio_label,
                    audio_priority=audio_priority,
                )

                rep_id = str(getattr(rep_ep, '_id', id(rep_ep)))
                if rep_id not in ep_base_cache:
                    ep_base_cache[rep_id] = EpisodeSerializer(rep_ep, context=self.context).data

                clean_grp_servers = [
                    {k: v for k, v in sv.items() if not k.startswith('_')}
                    for sv in annotated_servers
                ]
                for sv in clean_grp_servers:
                    sid = str(sv.get('server_id') or sv.get('id') or '')
                    if sid and sid not in used_server_nodes:
                        sv_prio = sv.get('priority')
                        used_server_nodes[sid] = {
                            'id': sid,
                            'server_id': sid,
                            'code': sv.get('code') or '',
                            'name': sv.get('name') or sv.get('label') or '',
                            'label': sv.get('name') or sv.get('label') or '',
                            'display_badge': sv.get('display_badge') or 'VIP',
                            'server_type': sv.get('server_type') or 'direct_hls',
                            'stream_type': sv.get('stream_type') or 'hls',
                            'priority': sv_prio if sv_prio is not None else 1,
                            'playback_url': sv.get('playback_url') or '',
                            'requires_resolve': bool(sv.get('requires_resolve', False)),
                            'resolve_url': sv.get('resolve_url') or '',
                        }

                first_sv = clean_grp_servers[0]
                first_playback = first_sv.get('playback_url') or ''
                first_type = first_sv.get('stream_type') or 'hls'

                ep_data = dict(ep_base_cache[rep_id])
                ep_data['servers'] = clean_grp_servers
                ep_data['server_name'] = audio_label
                ep_data['audio_type'] = audio_label
                ep_data['audio_label'] = audio_label
                ep_data['priority'] = audio_priority
                ep_data['stream_type'] = first_type
                ep_data['playback_url'] = first_playback
                ep_data['signed_hls_url'] = first_playback if first_type == 'hls' else ''
                ep_data['hls_url'] = first_playback if first_type == 'hls' else ''
                ep_data['episode_number'] = getattr(rep_ep, 'number', 1) or 1
                ep_data.pop('link_embed', None)
                embed_sv = next((sv for sv in clean_grp_servers if sv.get('stream_type') == 'embed' and sv.get('embed_url')), None)
                if active_embed and embed_sv:
                    ep_data['link_embed'] = embed_sv['embed_url']

                group_episodes.append(ep_data)
                ep_combined_by_key.setdefault(ep_key, []).append(
                    (audio_priority, annotated_servers, rep_id, rep_ep, [embed_sv['embed_url']] if embed_sv else [], bucket['sort_key'])
                )

            if group_episodes:
                server_groups_payload.append({
                    'key': grp['key'],
                    'audio_type': audio_label,
                    'server_name': audio_label,
                    'label': audio_label,
                    'priority': audio_priority,
                    'episode_count': len(group_episodes),
                    'episodes': group_episodes,
                })

        # Build backward-compatible flat `episodes` list sorted by (season, number, slug)
        sanitized_episodes = []
        ordered_combined = sorted(
            ep_combined_by_key.keys(),
            key=lambda k: ep_combined_by_key[k][0][5],
        )
        for ep_key in ordered_combined:
            entries = sorted(ep_combined_by_key[ep_key], key=lambda item: item[0])
            primary_pri, primary_svs, primary_rep_id, primary_rep_ep, primary_embeds, _ = entries[0]

            # Keep active Admin ServerNodes deduplicated per (server_id, audio_type)
            merged_servers = []
            seen_pair = set()
            for _, sv_list, _, _, _, _ in entries:
                for sv in sv_list:
                    pair = (str(sv.get('server_id') or sv.get('id')), sv.get('audio_type'))
                    if pair in seen_pair:
                        continue
                    seen_pair.add(pair)
                    merged_servers.append({k: v for k, v in sv.items() if not k.startswith('_')})

            if not merged_servers:
                continue

            first_sv = merged_servers[0]
            first_playback = first_sv.get('playback_url') or ''
            first_type = first_sv.get('stream_type') or 'hls'
            first_audio = first_sv.get('audio_type') or 'Vietsub'

            ep_data = dict(ep_base_cache[primary_rep_id])
            ep_data['servers'] = merged_servers
            ep_data['server_name'] = first_audio
            ep_data['audio_type'] = first_audio
            ep_data['audio_label'] = first_audio
            ep_data['priority'] = primary_pri
            ep_data['stream_type'] = first_type
            ep_data['playback_url'] = first_playback
            ep_data['signed_hls_url'] = first_playback if first_type == 'hls' else ''
            ep_data['hls_url'] = first_playback if first_type == 'hls' else ''
            ep_data['episode_number'] = getattr(primary_rep_ep, 'number', 1) or 1
            ep_data.pop('link_embed', None)
            if active_embed and primary_embeds:
                ep_data['link_embed'] = primary_embeds[0]

            sanitized_episodes.append(ep_data)

        def _assemble_ep_entry(base_dict: dict, rep_ep_obj, srv_list: list[dict], audio_lbl: str, prio_val: int, embed_url_val: str = '') -> dict:
            first_s = srv_list[0]
            first_pb = first_s.get('playback_url') or ''
            first_st = first_s.get('stream_type') or 'hls'
            ep_out = dict(base_dict)
            ep_out['servers'] = srv_list
            ep_out['server_name'] = audio_lbl
            ep_out['audio_type'] = audio_lbl
            ep_out['audio_label'] = audio_lbl
            ep_out['priority'] = prio_val
            ep_out['stream_type'] = first_st
            ep_out['playback_url'] = first_pb
            ep_out['signed_hls_url'] = first_pb if first_st == 'hls' else ''
            ep_out['hls_url'] = first_pb if first_st == 'hls' else ''
            ep_out['episode_number'] = getattr(rep_ep_obj, 'number', 1) or 1
            ep_out.pop('link_embed', None)
            if active_embed and embed_url_val:
                ep_out['link_embed'] = embed_url_val
            return ep_out

        server_sections_payload = []
        for node in active_nodes:
            node_id = str(node.get('_id') or node.get('server_id') or node.get('id') or '')
            n_audio_map = node_audio_buckets.get(node_id) or {}
            if not n_audio_map:
                continue

            sorted_n_meta = sorted(
                (node_audio_meta.get(node_id) or {}).values(),
                key=lambda g: (g['priority'], g['label']),
            )
            section_audio_groups = []
            section_combined = {}

            for n_grp in sorted_n_meta:
                a_label = n_grp['audio_type']
                a_prio = n_grp['priority']
                n_grp_buckets = n_audio_map.get(a_label) or {}
                n_grp_eps = []
                for ep_key in sorted(n_grp_buckets.keys(), key=lambda k: n_grp_buckets[k]['sort_key']):
                    bkt = n_grp_buckets[ep_key]
                    rep_ep = bkt['ep']
                    ep_ctx = {
                        'slug': movie_slug_ctx,
                        'ep': bkt['number'],
                        'episode': bkt['number'],
                        'season': bkt['season'],
                        'audio_type': a_label,
                        'audio': a_label,
                    }
                    raw_node_svs = build_episode_servers_payload(
                        bkt['m3u8'],
                        bkt['embed'],
                        client_ip=client_ip,
                        active_nodes=[node],
                        node_streams=bkt['node_streams'],
                        episode_context=ep_ctx,
                    )
                    if not raw_node_svs:
                        continue
                    ann_node_svs = _annotate_group_servers_with_audio(
                        raw_node_svs,
                        audio_label=a_label,
                        audio_priority=a_prio,
                    )
                    clean_node_svs = [
                        {k: v for k, v in sv.items() if not k.startswith('_')}
                        for sv in ann_node_svs
                    ]
                    rep_id = str(getattr(rep_ep, '_id', id(rep_ep)))
                    if rep_id not in ep_base_cache:
                        ep_base_cache[rep_id] = EpisodeSerializer(rep_ep, context=self.context).data
                    emb_sv = next((sv for sv in clean_node_svs if sv.get('stream_type') == 'embed' and sv.get('embed_url')), None)
                    emb_u = emb_sv['embed_url'] if emb_sv else ''
                    ep_entry = _assemble_ep_entry(ep_base_cache[rep_id], rep_ep, clean_node_svs, a_label, a_prio, emb_u)
                    n_grp_eps.append(ep_entry)
                    section_combined.setdefault(ep_key, []).append(
                        (a_prio, clean_node_svs, rep_id, rep_ep, [emb_u] if emb_u else [], bkt['sort_key'])
                    )

                if n_grp_eps:
                    section_audio_groups.append({
                        'key': n_grp['key'],
                        'audio_type': a_label,
                        'server_name': a_label,
                        'label': a_label,
                        'priority': a_prio,
                        'episode_count': len(n_grp_eps),
                        'episodes': n_grp_eps,
                    })

            section_episodes = []
            for ep_key in sorted(section_combined.keys(), key=lambda k: section_combined[k][0][5]):
                entries = sorted(section_combined[ep_key], key=lambda item: item[0])
                p_pri, _, p_rep_id, p_rep_ep, p_embeds, _ = entries[0]
                sec_merged_svs = []
                sec_seen = set()
                for _, sv_list, _, _, _, _ in entries:
                    for sv in sv_list:
                        pair = (str(sv.get('server_id') or sv.get('id')), sv.get('audio_type'))
                        if pair in sec_seen:
                            continue
                        sec_seen.add(pair)
                        sec_merged_svs.append(sv)
                if not sec_merged_svs:
                    continue
                first_audio = sec_merged_svs[0].get('audio_type') or 'Vietsub'
                section_episodes.append(
                    _assemble_ep_entry(
                        ep_base_cache[p_rep_id],
                        p_rep_ep,
                        sec_merged_svs,
                        first_audio,
                        p_pri,
                        p_embeds[0] if p_embeds else '',
                    )
                )

            if section_episodes:
                n_name = (node.get('name') or node.get('label') or '').strip()
                server_sections_payload.append({
                    'id': node_id,
                    'server_id': node_id,
                    'node_id': node_id,
                    'code': node.get('code') or '',
                    'name': n_name,
                    'label': n_name,
                    'display_badge': node.get('display_badge') or 'VIP',
                    'server_type': (node.get('server_type') or 'direct_hls').strip().lower(),
                    'priority': node.get('priority') if node.get('priority') is not None else 99,
                    'episode_count': len(section_episodes),
                    'episodes': section_episodes,
                    'audio_tracks': [g['audio_type'] for g in section_audio_groups],
                    'audio_groups': section_audio_groups,
                    'episodes_by_audio': {g['audio_type']: g['episodes'] for g in section_audio_groups},
                })

        tier1_servers = sorted(
            used_server_nodes.values(),
            key=lambda s: (s.get('priority') if s.get('priority') is not None else 99, s.get('name', '')),
        )

        audio_tracks_list = [g['audio_type'] for g in server_groups_payload]
        episodes_by_audio_map = {g['audio_type']: g['episodes'] for g in server_groups_payload}

        return {
            'episodes': sanitized_episodes,
            'server_groups': server_groups_payload,
            'server_sections': server_sections_payload,
            'audio_tracks': audio_tracks_list,
            'episodes_by_audio': episodes_by_audio_map,
            'servers': tier1_servers,
        }

    def get_server_groups(self, obj):
        return self._get_episodes_bundle(obj)['server_groups']

    def get_server_sections(self, obj):
        return self._get_episodes_bundle(obj).get('server_sections') or []

    def get_audio_tracks(self, obj):
        return self._get_episodes_bundle(obj).get('audio_tracks') or []

    def get_episodes_by_audio(self, obj):
        return self._get_episodes_bundle(obj).get('episodes_by_audio') or {}

    def get_servers(self, obj):
        bundle = self._get_episodes_bundle(obj)
        if _is_admin_request(self.context):
            return bundle['server_groups']

        active_nodes = get_active_server_nodes_config()
        if not active_nodes:
            return []

        tier1_servers = bundle.get('servers') or []
        if tier1_servers:
            return tier1_servers

        movie_hls = _extract_effective_hls(obj)
        movie_embed = _extract_effective_embed(obj)
        has_dynamic = any(_is_templated_or_dynamic_node(n) for n in active_nodes)
        if movie_hls or movie_embed or has_dynamic:
            client_ip = _extract_client_ip(self.context)
            movie_slug_ctx = str(getattr(obj, 'slug', '') or getattr(obj, '_id', '') or '').strip()
            return build_episode_servers_payload(
                [movie_hls] if movie_hls else [],
                [movie_embed] if movie_embed else [],
                client_ip=client_ip,
                active_nodes=active_nodes,
                episode_context={'slug': movie_slug_ctx, 'ep': 1, 'episode': 1, 'season': 1, 'audio_type': 'Vietsub'},
            )
        return []

    def get_reviews(self, obj):
        prefetched = getattr(obj, 'prefetched_visible_reviews', None)
        if prefetched is not None:
            serializer = ReviewSerializer(prefetched[:20], many=True)
            return serializer.data

        reviews = (
            obj.review_set.filter(is_hidden=False)
            .select_related('user')
            .order_by('-createdAt')[:20]
        )
        serializer = ReviewSerializer(reviews, many=True)
        return serializer.data

    def get_episodes(self, obj):
        return self._get_episodes_bundle(obj)['episodes']

    def get_signed_hls_url(self, obj):
        effective_hls = _extract_effective_hls(obj)
        if not effective_hls:
            return ''
        if _is_admin_request(self.context):
            return effective_hls
        if not get_active_server_nodes_config():
            return ''
        client_ip = _extract_client_ip(self.context)
        return _wrap_hls_for_public(effective_hls, client_ip=client_ip)

    def get_subtitles(self, obj):
        try:
            return json.loads(obj.subtitles_json or '[]')
        except Exception:
            return []

    def get_labels(self, obj):
        try:
            return json.loads(obj.labels_json or '["FHD","Vietsub"]')
        except Exception:
            return ['FHD', 'Vietsub']

    def get_schedule(self, obj):
        if not (obj.schedule_weekdays or obj.schedule_time or obj.schedule_note):
            return None
        weekdays = []
        if obj.schedule_weekdays:
            for w in obj.schedule_weekdays.split(','):
                w = w.strip()
                if w.isdigit():
                    weekdays.append(int(w))
        return {
            'weekdays': weekdays,
            'time': obj.schedule_time or '',
            'note': obj.schedule_note or '',
        }

    def get_seo(self, obj):
        seo_cfg = cache.get('seo_config_cache_v1')
        if not isinstance(seo_cfg, dict):
            seo_cfg = {
                'site_name': 'MeoPhim',
                'title_template': '',
                'description_template': '',
                'keywords_template': '',
                'og_image_default': '',
            }
            try:
                rows = dict(
                    SystemSetting.objects.filter(
                        key__in=[
                            'seo_site_name',
                            'site_title',
                            'site_name',
                            'seo_title_template',
                            'seo_description_template',
                            'seo_keywords_template',
                            'seo_og_image_default',
                        ]
                    ).values_list('key', 'value')
                )
                site_name = (rows.get('seo_site_name') or rows.get('site_title') or rows.get('site_name') or 'MeoPhim').strip()
                seo_cfg = {
                    'site_name': site_name or 'MeoPhim',
                    'title_template': (rows.get('seo_title_template') or '').strip(),
                    'description_template': (rows.get('seo_description_template') or '').strip(),
                    'keywords_template': (rows.get('seo_keywords_template') or '').strip(),
                    'og_image_default': (rows.get('seo_og_image_default') or '').strip(),
                }
                cache.set('seo_config_cache_v1', seo_cfg, timeout=300)
            except Exception:
                pass

        class _SafeFormatDict(dict):
            def __missing__(self, key):
                return ''

        labels_list = self.get_labels(obj)
        tpl_vars = _SafeFormatDict({
            'name': obj.name or '',
            'title': obj.name or '',
            'origin_name': obj.origin_name or obj.name or '',
            'year': str(obj.year or ''),
            'quality': obj.quality_status or 'FHD',
            'labels': ' '.join(labels_list) if isinstance(labels_list, list) else str(labels_list or ''),
            'genres': obj.genres or '',
            'country': obj.country or '',
            'description': (obj.description or '')[:160],
            'site_name': seo_cfg.get('site_name') or 'MeoPhim',
            'site_title': seo_cfg.get('site_name') or 'MeoPhim',
        })

        def _render_tpl(tpl_str: str, fallback: str) -> str:
            if not tpl_str:
                return fallback
            try:
                rendered = tpl_str.format_map(tpl_vars).strip()
                return rendered or fallback
            except Exception:
                return fallback

        default_title = f"Xem Phim {obj.name} ({obj.year}) Full HD Vietsub | {tpl_vars['site_name']}"
        default_desc = obj.description[:160] if obj.description else f"Xem phim {obj.name} ({obj.origin_name or obj.name}) Full HD Vietsub."
        default_kw = f"{obj.name}, xem phim {obj.name}, {obj.origin_name or obj.name}"

        return {
            'title': obj.seo_title or _render_tpl(seo_cfg.get('title_template', ''), default_title),
            'description': obj.seo_description or _render_tpl(seo_cfg.get('description_template', ''), default_desc),
            'keywords': obj.seo_keywords or _render_tpl(seo_cfg.get('keywords_template', ''), default_kw),
            'canonical': f"/movie/{obj.slug or obj._id}",
            'og_image': _normalize_poster_url(
                obj.poster_url or obj.backdrop_url or seo_cfg.get('og_image_default', ''),
                is_admin=_is_admin_request(self.context),
            ),
        }

    def get_stream_status(self, obj):
        is_adm = _is_admin_request(self.context)
        if not is_adm and not get_active_server_nodes_config():
            return 'MISSING'

        sync_st = getattr(obj, 'sync_status', '') or ''
        if sync_st == 'SYNCING':
            return 'SYNCING'
        if sync_st == 'TRAILER_ONLY':
            return 'TRAILER_ONLY'

        has_available = False
        try:
            episodes = self.get_episodes(obj)
            has_available = bool(episodes)
        except Exception:
            has_available = False

        if not has_available:
            try:
                servers = self.get_servers(obj)
                has_available = bool(servers)
            except Exception:
                has_available = False

        # B-M1: Only fall back to raw movie-level URLs for Admin views; NEVER report READY publicly when 0 playable servers/episodes exist!
        if not has_available and is_adm:
            hls = _extract_effective_hls(obj)
            embed = _extract_effective_embed(obj)
            if hls or embed:
                has_available = True

        if has_available:
            return 'READY'

        trailer = (getattr(obj, 'trailer_url', '') or '').strip()
        if trailer:
            return 'TRAILER_ONLY'

        # Distinguish movies whose DB episodes were all filtered out / disabled -> NO_SOURCE
        try:
            if obj.episode_set.exists():
                return 'NO_SOURCE'
        except Exception:
            pass

        return 'UNAVAILABLE'

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if not _is_admin_request(self.context):
            for img_field in (
                'poster_url', 'thumb_url', 'backdrop_url', 'hero_backdrop_url',
                'card_backdrop_url', 'title_logo_url', 'image',
            ):
                if data.get(img_field):
                    data[img_field] = _normalize_poster_url(data[img_field])

            active_nodes = get_active_server_nodes_config()
            # B-M12: NEVER leak raw movie.hls_url when all ServerNodes are disabled or 0 playable servers exist
            if not active_nodes:
                top_playback = ''
            else:
                ep_list = data.get('episodes') or []
                srv_list = data.get('servers') or []
                if ep_list and isinstance(ep_list[0], dict) and ep_list[0].get('playback_url'):
                    top_playback = ep_list[0]['playback_url']
                elif srv_list and isinstance(srv_list[0], dict) and srv_list[0].get('playback_url'):
                    top_playback = srv_list[0]['playback_url']
                elif srv_list and _has_active_hls_node(active_nodes):
                    client_ip = _extract_client_ip(self.context)
                    effective_hls = _extract_effective_hls(instance)
                    top_playback = _wrap_hls_for_public(effective_hls, client_ip=client_ip) if effective_hls else ''
                else:
                    top_playback = ''

            data['hls_url'] = top_playback
            data['signed_hls_url'] = top_playback
            data['playback_url'] = top_playback
            data['source_provider'] = 'MeoPhim VIP CDN'

            for k in _SENSITIVE_SOURCE_FIELDS + ('url',):
                data.pop(k, None)
        return data


class TVShowDetailSerializer(MovieDetailSerializer):
    pass
