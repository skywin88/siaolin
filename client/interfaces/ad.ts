export interface Advertisement {
    _id: string
    title: string
    position:
        | 'header_banner'
        | 'footer_banner'
        | 'sticky_bottom'
        | 'sticky_top'
        | 'sticky_left'
        | 'sticky_right'
        | 'sidebar_banner'
        | 'native_infeed'
        | 'native_category'
        | 'sponsor_strip'
        | 'hero_trigger'
        | 'hero_slide'
        | 'poster_watermark'
        | 'player_pause'
        | 'next_ep_card'
        | 'player_preroll'
        | 'player_midroll'
        | 'player_postroll'
        | 'player_overlay'
        | 'popunder'
        | 'interstitial'
        | string
    media_type:
        | 'image'
        | 'animated_image'
        | 'video'
        | 'lottie'
        | 'custom_html'
        | 'iframe'
        | 'vast_xml'
        | 'html'
        | 'script'
        | 'vast'
        | string
    media_url: string
    target_url?: string
    html_content?: string
    script_url?: string
    vast_url?: string
    skip_delay_seconds: number
    midroll_at_seconds?: number
    hide_for_vip?: boolean
    is_active: boolean
    impressions: number
    clicks: number
    animation_preset?: 'none' | 'ad-glow-pulse' | 'ad-shimmer' | 'ad-shake' | 'ad-hover-zoom' | string
    object_fit?: 'fill' | 'cover' | 'contain'
    width_px?: number | null
    height_px?: number | null
    max_width_px?: number | null
    size_preset?: string
    custom_css_class?: string
    open_in_new_tab?: boolean
    allow_close?: boolean
    frequency_capping_minutes?: number
    createdAt?: string
}
