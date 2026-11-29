export interface Actor {
    _id: string
    user?: string
    name: string
    birth?: string
    sex?: boolean
    image?: string
    description?: string
    createdAt?: string
}

export interface SubtitleTrack {
    lang: string
    label: string
    url: string
}

export interface EpisodeStreamServer {
    id: string
    server_id?: string
    node_id?: string
    code?: string
    label: string
    name?: string
    display_badge?: string
    playback_url: string
    m3u8_url?: string
    hls_url?: string
    embed_url?: string
    stream_type?: 'hls' | 'embed' | 'mp4' | string
    server_type?: string
    requires_resolve?: boolean
    resolve_url?: string
    priority?: number
    is_active?: boolean
}

export interface Episode {
    _id: string
    movie?: string
    season?: number
    number: number
    name: string
    server_name: string
    stream_type: 'hls' | 'embed' | 'mp4' | string
    url: string
    hls_url: string
    link_embed?: string
    embed_url?: string
    signed_hls_url?: string
    playback_url?: string
    servers?: EpisodeStreamServer[]
    subtitles_json?: string
    subtitles?: SubtitleTrack[]
    createdAt?: string
}

export interface Review {
    _id: string
    user?: string
    name: string
    rating: number
    comment: string
    createdAt: string
}

export interface Movie {
    _id: string
    user?: string
    name: string
    slug?: string
    origin_name?: string
    tmdb_id?: string
    genres: string
    country?: string
    year?: number
    quality_status?: string
    total_episodes?: number
    episode_current?: string
    labels?: string[]
    image?: string
    poster_url?: string
    thumb_url?: string
    description: string
    actors: Array<Actor>
    trailer_url?: string
    preview_video_url?: string
    video_url?: string
    resolved_video_url?: string
    releasedAt?: string
    times: number
    url: string
    hls_url?: string
    signed_hls_url?: string
    playback_url?: string
    servers?: any[]
    stream_type?: 'hls' | 'embed' | 'mp4' | string
    qualities?: string
    subtitles_json?: string
    subtitles?: SubtitleTrack[]
    is_encrypted?: boolean
    source_provider?: string
    isMovie: boolean
    views: number
    rating: number
    numReviews: number
    reviews?: Array<Review>
    episodes?: Array<Episode>
    server_groups?: Array<any>
    server_sections?: Array<any>
    audio_tracks?: string[]
    episodes_by_audio?: Record<string, Array<Episode>>
    createdAt?: string
    // Hero Banner visual & alignment attributes
    custom_backdrop?: string
    hero_backdrop_url?: string
    card_backdrop_url?: string
    title_logo_url?: string
    title_logo_x?: number
    title_logo_y?: number
    title_logo_scale?: number
    hero_focal_x?: number
    hero_focal_y?: number
    image_focal_x?: number
    image_focal_y?: number
    image_scale?: number
    image_resolution?: string
    image_sharpness_score?: number
    is_sharp?: boolean
    // Hero Banner Video Pipeline (R2 & Cloudflare Faststart)
    hero_video_source_url?: string
    hero_video_desktop_url?: string
    hero_video_mobile_url?: string
    hero_video_status?: 'pending' | 'processing' | 'ready' | 'failed' | 'disabled' | 'PENDING' | 'PROCESSING' | 'READY' | 'FAILED' | 'DISABLED'
    hero_video_start_time?: number
    hero_video_duration?: number
    hero_video_error?: string
    hero_video_processed_at?: string
    hero_video_task_id?: string
    crop_transform?: {
        scale?: number
        offsetX?: number
        offsetY?: number
        aspectRatio?: string
        focal_x?: number
        focal_y?: number
    }
}

export interface HeroBannerItem {
    id: string
    _id?: string
    movie_id?: string
    movie?: Movie
    title?: string
    subtitle?: string
    custom_backdrop?: string
    hero_backdrop_url?: string
    title_logo_url?: string
    title_logo_x?: number
    title_logo_y?: number
    title_logo_scale?: number
    badge?: string
    hero_focal_x?: number
    hero_focal_y?: number
    image_focal_x?: number
    image_focal_y?: number
    image_scale?: number
    crop_transform?: {
        scale?: number
        offsetX?: number
        offsetY?: number
        aspectRatio?: string
        focal_x?: number
        focal_y?: number
    }
    preview_video_url?: string
    preview_file_name?: string
    preview_start_sec?: number
    preview_duration_sec?: number
    preview_start?: number
    preview_end?: number
    video_url?: string
    resolved_video_url?: string
    teaser_url?: string
    // Hero Banner Video Pipeline (R2 & Cloudflare Faststart)
    hero_video_source_url?: string
    hero_video_desktop_url?: string
    hero_video_mobile_url?: string
    hero_video_status?: 'pending' | 'processing' | 'ready' | 'failed' | 'disabled' | 'PENDING' | 'PROCESSING' | 'READY' | 'FAILED' | 'DISABLED'
    hero_video_start_time?: number
    hero_video_duration?: number
    hero_video_error?: string
    hero_video_processed_at?: string
    hero_video_task_id?: string
    order?: number
    is_active?: boolean
    is_pinned?: boolean
    image_resolution?: string
    image_sharpness_score?: number
    is_sharp?: boolean
    created_at?: string
    updated_at?: string
}

export interface HeroBannerSettings {
    auto_swap_slides?: boolean
    swap_interval_sec?: number
    auto_fill_enabled?: boolean
    auto_scan_enabled?: boolean
    scan_progress?: {
        scanned: number
        total: number
        sharp_count: number
        rejected_count: number
    }
}

export interface HeroBannerResponse {
    settings?: HeroBannerSettings
    items?: HeroBannerItem[]
}

export interface MovieDetail extends Movie {
    reviews: Array<Review>
    episodes: Array<Episode>
}

export interface MovieList {
    movies: Movie[]
    pages: number
    page: number
}

export interface CreateReviewInput {
    rating: number
    comment: string
}

export interface WatchHistory {
    _id: string
    movie: string
    episode_number: number
    current_time: number
    duration: number
    updatedAt: string
}
