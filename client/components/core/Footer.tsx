import React, { FunctionComponent, useMemo } from 'react'
import {
    FaShieldAlt,
    FaEnvelope,
    FaTelegramPlane,
    FaPhoneAlt,
    FaCommentDots,
    FaFacebookF,
    FaHeadset,
    FaTiktok,
    FaYoutube,
    FaApple,
    FaGooglePlay,
    FaTv,
} from 'react-icons/fa'
import Link from 'next/link'
import { useSiteConfig, sanitizeHttpUrl } from 'utils'
import { MeoPhimLogo } from './Icons'

const resolveTelegramHref = (raw?: string): string => {
    const val = (raw || '').trim()
    if (!val) return ''
    const direct = sanitizeHttpUrl(val)
    if (direct) return direct
    const handle = val.replace(/^@+/, '').trim()
    if (!handle || /^[a-z][a-z0-9+.-]*:/i.test(handle) || handle.startsWith('//')) return ''
    return `https://t.me/${encodeURIComponent(handle)}`
}

const resolveZaloHref = (raw?: string): string => {
    const val = (raw || '').trim()
    if (!val) return ''
    const direct = sanitizeHttpUrl(val)
    if (direct) return direct
    if (/^[a-z][a-z0-9+.-]*:/i.test(val) || val.startsWith('//')) return ''
    return `https://zalo.me/${encodeURIComponent(val)}`
}

const Footer: FunctionComponent = () => {
    const { config: siteConfig, footerConfig } = useSiteConfig()
    const siteName = siteConfig.site_name || 'MeoPhim'

    const socialLinks = useMemo(() => {
        const fb = sanitizeHttpUrl(footerConfig.socials.facebook)
        const tt = sanitizeHttpUrl(footerConfig.socials.tiktok)
        const yt = sanitizeHttpUrl(footerConfig.socials.youtube)
        const tg = resolveTelegramHref(footerConfig.socials.telegram)
        const zl = resolveZaloHref(footerConfig.socials.zalo)

        return [
            fb && {
                key: 'facebook',
                label: 'Facebook',
                href: fb,
                icon: <FaFacebookF className="text-xs" />,
                hoverClass: 'hover:bg-[#1877F2]',
            },
            tt && {
                key: 'tiktok',
                label: 'TikTok',
                href: tt,
                icon: <FaTiktok className="text-xs" />,
                hoverClass: 'hover:bg-[var(--accent)]',
            },
            yt && {
                key: 'youtube',
                label: 'YouTube',
                href: yt,
                icon: <FaYoutube className="text-xs" />,
                hoverClass: 'hover:bg-[#E50914]',
            },
            tg && {
                key: 'telegram',
                label: 'Telegram',
                href: tg,
                icon: <FaTelegramPlane className="text-xs" />,
                hoverClass: 'hover:bg-sky-500',
            },
            zl && {
                key: 'zalo',
                label: 'Zalo',
                href: zl,
                icon: <FaCommentDots className="text-xs" />,
                hoverClass: 'hover:bg-blue-600',
            },
        ].filter(Boolean) as Array<{
            key: string
            label: string
            href: string
            icon: React.ReactNode
            hoverClass: string
        }>
    }, [footerConfig.socials])

    const visibleColumns = useMemo(() => {
        return (footerConfig.columns || [])
            .map((col, idx) => ({
                id: col.id || `col-${idx}`,
                title: (col.title || '').trim(),
                items: (col.items || [])
                    .map((item) => ({
                        ...item,
                        href: sanitizeHttpUrl(item.href, true),
                    }))
                    .filter((item) => item.is_visible !== false && item.label.trim() && item.href),
            }))
            .filter((col) => col.title || col.items.length > 0)
    }, [footerConfig.columns])

    const appPlatforms = useMemo(() => {
        const appStore = sanitizeHttpUrl(footerConfig.app_store_url)
        const googlePlay = sanitizeHttpUrl(footerConfig.google_play_url)
        const smartTv = sanitizeHttpUrl(footerConfig.smart_tv_url)
        return [
            appStore && {
                key: 'app_store',
                href: appStore,
                eyebrow: 'Tải trên',
                title: 'App Store',
                icon: <FaApple className="text-xl text-white shrink-0" />,
            },
            googlePlay && {
                key: 'google_play',
                href: googlePlay,
                eyebrow: 'Khám phá trên',
                title: 'Google Play',
                icon: <FaGooglePlay className="text-lg text-[var(--accent)] shrink-0" />,
            },
            smartTv && {
                key: 'smart_tv',
                href: smartTv,
                eyebrow: 'Hỗ trợ',
                title: 'Smart TV / Android TV',
                icon: <FaTv className="text-lg text-emerald-400 shrink-0" />,
            },
        ].filter(Boolean) as Array<{
            key: string
            href: string
            eyebrow: string
            title: string
            icon: React.ReactNode
        }>
    }, [footerConfig.app_store_url, footerConfig.google_play_url, footerConfig.smart_tv_url])

    const showAppsBlock = Boolean(
        footerConfig.apps_enabled &&
            (footerConfig.apps_title || footerConfig.apps_description || appPlatforms.length > 0)
    )

    const safeEmail = (footerConfig.support_email || '').replace(/[\s?&]+/g, '')
    const safeTelegram = resolveTelegramHref(footerConfig.support_telegram)
    const rawHotline = (footerConfig.support_hotline || '').trim()
    const safeHotlineHref = rawHotline.replace(/[^+\d.-]/g, '')
    const safeZalo = resolveZaloHref(footerConfig.support_zalo)
    const safeFanpage = sanitizeHttpUrl(footerConfig.support_fanpage)

    const hasSupportContacts = Boolean(
        safeEmail ||
            safeTelegram ||
            (rawHotline && safeHotlineHref) ||
            safeZalo ||
            safeFanpage
    )

    const showSupportBar = Boolean(
        hasSupportContacts || footerConfig.support_title || footerConfig.support_subtitle
    )

    const showBottomRow = Boolean(footerConfig.copyright_text || footerConfig.dmca_text)

    // Dynamic grid column count: 1 brand + N link cols + optional 1 apps col
    const totalCols = 1 + visibleColumns.length + (showAppsBlock ? 1 : 0)
    const gridColsClass =
        totalCols >= 5
            ? 'lg:grid-cols-5'
            : totalCols === 4
            ? 'lg:grid-cols-4'
            : totalCols === 3
            ? 'lg:grid-cols-3'
            : 'lg:grid-cols-2'

    return (
        <footer
            id="site-footer"
            className="bg-[#0A0B0F] pt-14 pb-12 border-t border-white/[0.06] text-slate-400 text-sm mt-16"
        >
            <div className="w-full max-w-[1640px] mx-auto px-5 sm:px-8 lg:px-12">
                {/* Main Footer Grid */}
                <div className={`grid grid-cols-1 sm:grid-cols-2 ${gridColsClass} gap-8 mb-10`}>
                    {/* Brand Column */}
                    <div className="space-y-4 sm:col-span-2 lg:col-span-1">
                        <Link href="/phimhay">
                            <a className="inline-flex items-center gap-2.5 group" aria-label={siteName}>
                                <MeoPhimLogo size="md" />
                            </a>
                        </Link>
                        {footerConfig.tagline && (
                            <p className="text-slate-400 text-xs leading-relaxed">
                                {footerConfig.tagline}
                            </p>
                        )}
                        {socialLinks.length > 0 && (
                            <div className="flex flex-wrap gap-2.5 pt-1">
                                {socialLinks.map((social) => (
                                    <a
                                        key={social.key}
                                        href={social.href}
                                        target="_blank"
                                        rel="noopener noreferrer"
                                        aria-label={social.label}
                                        title={social.label}
                                        className={`w-9 h-9 rounded-xl bg-white/[0.04] ${social.hoverClass} hover:text-white flex items-center justify-center text-slate-400 hover:-translate-y-0.5 active:scale-95 transition-all duration-300`}
                                    >
                                        {social.icon}
                                    </a>
                                ))}
                            </div>
                        )}
                    </div>

                    {/* Dynamic Link Columns */}
                    {visibleColumns.map((col) => (
                        <div key={col.id}>
                            {col.title && (
                                <h4 className="font-bold text-white mb-4 uppercase tracking-wider text-xs">
                                    {col.title}
                                </h4>
                            )}
                            {col.items.length > 0 && (
                                <ul className="space-y-2.5 text-xs text-slate-400">
                                    {col.items.map((item, idx) => {
                                        const isExternal = /^https?:\/\//i.test(item.href)
                                        return (
                                            <li key={`${col.id}-${idx}`}>
                                                {isExternal ? (
                                                    <a
                                                        href={item.href}
                                                        target="_blank"
                                                        rel="noopener noreferrer"
                                                        className="hover:text-[var(--accent)] transition-colors duration-200"
                                                    >
                                                        {item.label}
                                                    </a>
                                                ) : (
                                                    <Link href={item.href}>
                                                        <a className="hover:text-[var(--accent)] transition-colors duration-200">
                                                            {item.label}
                                                        </a>
                                                    </Link>
                                                )}
                                            </li>
                                        )
                                    })}
                                </ul>
                            )}
                        </div>
                    ))}

                    {/* App Platforms Block */}
                    {showAppsBlock && (
                        <div>
                            {footerConfig.apps_title && (
                                <h4 className="font-bold text-white mb-4 uppercase tracking-wider text-xs">
                                    {footerConfig.apps_title}
                                </h4>
                            )}
                            {footerConfig.apps_description && (
                                <p className="text-xs text-slate-400 mb-3">
                                    {footerConfig.apps_description}
                                </p>
                            )}
                            {appPlatforms.length > 0 && (
                                <div className="space-y-2">
                                    {appPlatforms.map((app) => (
                                        <a
                                            key={app.key}
                                            href={app.href}
                                            target="_blank"
                                            rel="noopener noreferrer"
                                            className="bg-white/[0.03] hover:bg-white/[0.08] border border-white/[0.06] hover:border-[var(--accent)]/40 rounded-xl p-2.5 flex items-center gap-3 transition-all duration-300 hover:-translate-y-0.5 active:scale-95"
                                        >
                                            {app.icon}
                                            <div className="min-w-0">
                                                <p className="text-[9px] text-slate-400 uppercase leading-none">
                                                    {app.eyebrow}
                                                </p>
                                                <p className="text-xs font-bold text-white mt-0.5 truncate">
                                                    {app.title}
                                                </p>
                                            </div>
                                        </a>
                                    ))}
                                </div>
                            )}
                        </div>
                    )}
                </div>

                {/* Support & Hotline Bar */}
                {showSupportBar && (
                    <div className="mb-8 p-4 sm:p-5 rounded-2xl bg-white/[0.02] border border-white/[0.06] flex flex-col md:flex-row items-start md:items-center justify-between gap-4">
                        <div className="flex items-center space-x-3.5">
                            <div className="w-10 h-10 rounded-xl bg-[var(--accent)]/15 border border-[var(--accent)]/30 flex items-center justify-center text-[var(--accent)] shrink-0 shadow-[0_2px_12px_rgba(255,85,0,0.2)]">
                                <FaHeadset className="text-base" />
                            </div>
                            <div>
                                {footerConfig.support_title && (
                                    <h5 className="text-xs sm:text-sm font-bold text-white uppercase tracking-wider">
                                        {footerConfig.support_title}
                                    </h5>
                                )}
                                {footerConfig.support_subtitle && (
                                    <p className="text-[11px] text-slate-400 mt-0.5">
                                        {footerConfig.support_subtitle}
                                    </p>
                                )}
                            </div>
                        </div>

                        {hasSupportContacts && (
                            <div className="flex flex-wrap items-center gap-2 text-xs font-medium w-full md:w-auto">
                                {safeEmail && (
                                    <a
                                        href={`mailto:${safeEmail}`}
                                        className="flex items-center space-x-1.5 px-3 py-1.5 rounded-xl bg-white/[0.04] hover:bg-white/[0.08] text-white border border-white/[0.06] hover:border-[var(--accent)]/40 transition-all hover:-translate-y-0.5 active:scale-95"
                                    >
                                        <FaEnvelope className="text-[var(--accent)] text-xs shrink-0" />
                                        <span>{safeEmail}</span>
                                    </a>
                                )}
                                {safeTelegram && (
                                    <a
                                        href={safeTelegram}
                                        target="_blank"
                                        rel="noopener noreferrer"
                                        className="flex items-center space-x-1.5 px-3 py-1.5 rounded-xl bg-white/[0.04] hover:bg-white/[0.08] text-sky-400 border border-white/[0.06] hover:border-[var(--accent)]/40 transition-all hover:-translate-y-0.5 active:scale-95"
                                    >
                                        <FaTelegramPlane className="text-xs shrink-0" />
                                        <span>Telegram</span>
                                    </a>
                                )}
                                {rawHotline && safeHotlineHref && (
                                    <a
                                        href={`tel:${safeHotlineHref}`}
                                        className="flex items-center space-x-1.5 px-3 py-1.5 rounded-xl bg-white/[0.04] hover:bg-white/[0.08] text-emerald-400 border border-white/[0.06] hover:border-[var(--accent)]/40 transition-all hover:-translate-y-0.5 active:scale-95"
                                    >
                                        <FaPhoneAlt className="text-xs shrink-0" />
                                        <span>Hotline: {rawHotline}</span>
                                    </a>
                                )}
                                {safeZalo && (
                                    <a
                                        href={safeZalo}
                                        target="_blank"
                                        rel="noopener noreferrer"
                                        className="flex items-center space-x-1.5 px-3 py-1.5 rounded-xl bg-white/[0.04] hover:bg-white/[0.08] text-blue-400 border border-white/[0.06] hover:border-[var(--accent)]/40 transition-all hover:-translate-y-0.5 active:scale-95"
                                    >
                                        <FaCommentDots className="text-xs shrink-0" />
                                        <span>Zalo</span>
                                    </a>
                                )}
                                {safeFanpage && (
                                    <a
                                        href={safeFanpage}
                                        target="_blank"
                                        rel="noopener noreferrer"
                                        className="flex items-center space-x-1.5 px-3 py-1.5 rounded-xl bg-white/[0.04] hover:bg-white/[0.08] text-indigo-400 border border-white/[0.06] hover:border-[var(--accent)]/40 transition-all hover:-translate-y-0.5 active:scale-95"
                                    >
                                        <FaFacebookF className="text-xs shrink-0" />
                                        <span>Fanpage</span>
                                    </a>
                                )}
                            </div>
                        )}
                    </div>
                )}

                {/* Bottom Copyright & DMCA Row */}
                {showBottomRow && (
                    <div className="pt-6 border-t border-white/[0.06] flex flex-col md:flex-row items-center justify-between gap-3 text-xs text-slate-500">
                        {footerConfig.copyright_text ? (
                            <div className="flex items-center space-x-2">
                                <FaShieldAlt className="text-[var(--accent)] shrink-0" />
                                <span>{footerConfig.copyright_text}</span>
                            </div>
                        ) : (
                            <div />
                        )}
                        {footerConfig.dmca_text && (
                            <p className="text-center md:text-right">{footerConfig.dmca_text}</p>
                        )}
                    </div>
                )}
            </div>
        </footer>
    )
}

export default Footer
