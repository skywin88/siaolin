import React from 'react'
import { cdnAssetUrl } from 'lib/cdn'

export interface IconProps extends React.SVGProps<SVGSVGElement> {
    size?: number | string
    strokeWidth?: number
}

export interface HeartIconProps extends IconProps {
    filled?: boolean
}

const DEFAULT_SIZE = 20
const DEFAULT_STROKE_WIDTH = 1.85

const baseSvgProps = (
    size: number | string = DEFAULT_SIZE,
    strokeWidth: number = DEFAULT_STROKE_WIDTH,
    props: React.SVGProps<SVGSVGElement>
): React.SVGProps<SVGSVGElement> => ({
    xmlns: 'http://www.w3.org/2000/svg',
    width: size,
    height: size,
    viewBox: '0 0 24 24',
    fill: 'none',
    stroke: 'currentColor',
    strokeWidth,
    strokeLinecap: 'round',
    strokeLinejoin: 'round',
    'aria-hidden': true,
    ...props,
})

/* ============================================================================
 * Utility / Navigation Icons
 * ============================================================================ */

export const HomeIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <path d="M15 21v-8a1 1 0 0 0-1-1h-4a1 1 0 0 0-1 1v8" />
        <path d="M3 10a2 2 0 0 1 .709-1.528l7-5.999a2 2 0 0 1 2.582 0l7 5.999A2 2 0 0 1 21 10v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" />
    </svg>
)

export const SearchIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <circle cx="11" cy="11" r="8" />
        <path d="m21 21-4.3-4.3" />
    </svg>
)

export const BellIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9" />
        <path d="M10.3 21a1.94 1.94 0 0 0 3.4 0" />
    </svg>
)

export const TvIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <rect width="20" height="15" x="2" y="7" rx="2" ry="2" />
        <polyline points="17 2 12 7 7 2" />
    </svg>
)

export const CrownIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <path d="M11.562 3.266a.5.5 0 0 1 .876 0L15.39 8.87a1 1 0 0 0 1.516.294L21.183 5.5a.5.5 0 0 1 .798.519l-2.834 10.246a1 1 0 0 1-.956.734H5.81a1 1 0 0 1-.957-.734L2.02 6.02a.5.5 0 0 1 .798-.519l4.276 3.664a1 1 0 0 0 1.516-.294z" />
        <path d="M5 21h14" />
    </svg>
)

export const ChevronDownIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <path d="m6 9 6 6 6-6" />
    </svg>
)

export const ChevronRightIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <path d="m9 18 6-6-6-6" />
    </svg>
)

export const ChevronLeftIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <path d="m15 18-6-6 6-6" />
    </svg>
)

export const MenuIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <line x1="4" x2="20" y1="6" y2="6" />
        <line x1="4" x2="20" y1="12" y2="12" />
        <line x1="4" x2="20" y1="18" y2="18" />
    </svg>
)

export const XIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <path d="M18 6 6 18" />
        <path d="m6 6 12 12" />
    </svg>
)

export const FlameIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <path d="M8.5 14.5A2.5 2.5 0 0 0 11 12c0-1.38-.5-2-1-3-1.072-2.143-.224-4.054 2-6 .5 2.5 2 4.9 4 6.5 2 1.6 3 3.5 3 5.5a7 7 0 1 1-14 0c0-1.153.433-2.294 1-3a2.5 2.5 0 0 0 2.5 2.5z" />
    </svg>
)

export const SpinnerIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    className = '',
    ...props
}) => (
    <svg
        {...baseSvgProps(size, strokeWidth, {
            ...props,
            className: `animate-spin ${className}`.trim(),
        })}
    >
        <path d="M21 12a9 9 0 1 1-6.219-8.56" />
    </svg>
)

/* ============================================================================
 * Tier 2 Category Icons
 * ============================================================================ */

export const MonitorTvIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <rect width="20" height="14" x="2" y="3" rx="2" />
        <line x1="8" x2="16" y1="21" y2="21" />
        <line x1="12" x2="12" y1="17" y2="21" />
    </svg>
)

export const TrophyIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <path d="M6 9H4.5a2.5 2.5 0 0 1 0-5H6" />
        <path d="M18 9h1.5a2.5 2.5 0 0 0 0-5H18" />
        <path d="M4 22h16" />
        <path d="M10 14.66V17c0 .55-.47.98-.97 1.21C7.85 18.75 7 20.24 7 22" />
        <path d="M14 14.66V17c0 .55.47.98.97 1.21C16.15 18.75 17 20.24 17 22" />
        <path d="M18 2H6v7a6 6 0 0 0 12 0V2Z" />
    </svg>
)

export const ClapperboardIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <path d="M20.2 6 3 11l-.9-2.4c-.3-1.1.3-2.2 1.3-2.5l13.5-4c1.1-.3 2.2.3 2.5 1.3Z" />
        <path d="m6.2 5.3 3.1 3.9" />
        <path d="m12.4 3.4 3.1 4" />
        <path d="M3 11h18v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z" />
    </svg>
)

export const SparklesIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <path d="M9.937 15.5A2 2 0 0 0 8.5 14.063l-6.135-1.582a.5.5 0 0 1 0-.962L8.5 9.936A2 2 0 0 0 9.937 8.5l1.582-6.135a.5.5 0 0 1 .963 0L14.063 8.5A2 2 0 0 0 15.5 9.937l6.135 1.581a.5.5 0 0 1 0 .964L15.5 14.063a2 2 0 0 0-1.437 1.437l-1.582 6.135a.5.5 0 0 1-.963 0z" />
        <path d="M20 3v4" />
        <path d="M22 5h-4" />
        <path d="M4 17v2" />
        <path d="M5 18H3" />
    </svg>
)

export const SmileIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <circle cx="12" cy="12" r="10" />
        <path d="M8 14s1.5 2 4 2 4-2 4-2" />
        <line x1="9" x2="9.01" y1="9" y2="9" />
        <line x1="15" x2="15.01" y1="9" y2="9" />
    </svg>
)

export const FilmIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <rect width="18" height="18" x="3" y="3" rx="2" />
        <path d="M7 3v18" />
        <path d="M3 7.5h4" />
        <path d="M3 12h18" />
        <path d="M3 16.5h4" />
        <path d="M17 3v18" />
        <path d="M17 7.5h4" />
        <path d="M17 16.5h4" />
    </svg>
)

export const MusicIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <path d="M9 18V5l12-2v13" />
        <circle cx="6" cy="18" r="3" />
        <circle cx="18" cy="16" r="3" />
    </svg>
)

export const Gamepad2Icon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <line x1="6" x2="10" y1="11" y2="11" />
        <line x1="8" x2="8" y1="9" y2="13" />
        <line x1="15" x2="15.01" y1="12" y2="12" />
        <line x1="18" x2="18.01" y1="10" y2="10" />
        <path d="M17.32 5H6.68a4 4 0 0 0-3.978 3.59c-.006.052-.01.101-.017.152C2.604 9.416 2 14.456 2 16a3 3 0 0 0 3 3c1 0 1.5-.5 2-1l1.414-1.414A2 2 0 0 1 9.828 16h4.344a2 2 0 0 1 1.414.586L17 18c.5.5 1 1 2 1a3 3 0 0 0 3-3c0-1.545-.604-6.584-.685-7.258-.007-.05-.011-.1-.017-.151A4 4 0 0 0 17.32 5z" />
    </svg>
)

export const RadioIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <path d="M4.9 19.1C1 15.2 1 8.8 4.9 4.9" />
        <path d="M7.8 16.2c-2.3-2.3-2.3-6.1 0-8.5" />
        <circle cx="12" cy="12" r="2" />
        <path d="M16.2 7.8c2.3 2.3 2.3 6.1 0 8.5" />
        <path d="M19.1 4.9C23 8.8 23 15.1 19.1 19" />
    </svg>
)

export const TicketIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <path d="M2 9a3 3 0 0 1 0 6v2a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-2a3 3 0 0 1 0-6V7a2 2 0 0 0-2-2H4a2 2 0 0 0-2 2Z" />
        <path d="M13 5v2" />
        <path d="M13 17v2" />
        <path d="M13 11v2" />
    </svg>
)

/* ============================================================================
 * Actions / Media Icons
 * ============================================================================ */

export const PlayIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg
        {...baseSvgProps(size, strokeWidth, {
            fill: 'currentColor',
            stroke: 'currentColor',
            ...props,
        })}
    >
        <path d="M6.5 4.75a1 1 0 0 1 1.52-.85l11.2 7.25a1 1 0 0 1 0 1.7l-11.2 7.25A1 1 0 0 1 6.5 19.25V4.75z" />
    </svg>
)

export const HeartIcon: React.FC<HeartIconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    filled = false,
    ...props
}) => (
    <svg
        {...baseSvgProps(size, strokeWidth, {
            fill: filled ? 'currentColor' : 'none',
            ...props,
        })}
    >
        <path d="M19 14c1.49-1.46 3-3.21 3-5.5A5.5 5.5 0 0 0 16.5 3c-1.76 0-3 .5-4.5 2-1.5-1.5-2.74-2-4.5-2A5.5 5.5 0 0 0 2 8.5c0 2.3 1.5 4.05 3 5.5l7 7Z" />
    </svg>
)

export const Share2Icon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <circle cx="18" cy="5" r="3" />
        <circle cx="6" cy="12" r="3" />
        <circle cx="18" cy="19" r="3" />
        <line x1="8.59" x2="15.42" y1="13.51" y2="17.49" />
        <line x1="15.41" x2="8.59" y1="6.51" y2="10.49" />
    </svg>
)

export const Volume2Icon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <path d="M11 5 6 9H2v6h4l5 4V5Z" />
        <path d="M15.54 8.46a5 5 0 0 1 0 7.07" />
        <path d="M19.07 4.93a10 10 0 0 1 0 14.14" />
    </svg>
)

export const VolumeXIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <path d="M11 5 6 9H2v6h4l5 4V5Z" />
        <line x1="22" x2="16" y1="9" y2="15" />
        <line x1="16" x2="22" y1="9" y2="15" />
    </svg>
)

export const StarIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg
        {...baseSvgProps(size, strokeWidth, {
            fill: 'currentColor',
            stroke: 'currentColor',
            ...props,
        })}
    >
        <polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2" />
    </svg>
)

export const CheckIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <path d="M20 6 9 17l-5-5" />
    </svg>
)

export const CopyIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <rect width="14" height="14" x="8" y="8" rx="2" ry="2" />
        <path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2" />
    </svg>
)

export const ExternalLinkIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <path d="M15 3h6v6" />
        <path d="M10 14 21 3" />
        <path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6" />
    </svg>
)

export const DiceIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <rect width="18" height="18" x="3" y="3" rx="2" ry="2" />
        <path d="M16 8h.01" />
        <path d="M8 8h.01" />
        <path d="M8 16h.01" />
        <path d="M16 16h.01" />
        <path d="M12 12h.01" />
    </svg>
)

export const BookmarkIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <path d="m19 21-7-4-7 4V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v16z" />
    </svg>
)

export const SlidersIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <line x1="21" x2="14" y1="4" y2="4" />
        <line x1="10" x2="3" y1="4" y2="4" />
        <line x1="21" x2="12" y1="12" y2="12" />
        <line x1="8" x2="3" y1="12" y2="12" />
        <line x1="21" x2="16" y1="20" y2="20" />
        <line x1="12" x2="3" y1="20" y2="20" />
        <line x1="14" x2="14" y1="2" y2="6" />
        <line x1="8" x2="8" y1="10" y2="14" />
        <line x1="16" x2="16" y1="18" y2="22" />
    </svg>
)

export const SunIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <circle cx="12" cy="12" r="4" />
        <path d="M12 2v2" />
        <path d="M12 20v2" />
        <path d="m4.93 4.93 1.41 1.41" />
        <path d="m17.66 17.66 1.41 1.41" />
        <path d="M2 12h2" />
        <path d="M20 12h2" />
        <path d="m6.34 17.66-1.41 1.41" />
        <path d="m19.07 4.93-1.41 1.41" />
    </svg>
)

export const MoonIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z" />
    </svg>
)

export const UserIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <path d="M19 21v-2a4 4 0 0 0-4-4H9a4 4 0 0 0-4 4v2" />
        <circle cx="12" cy="7" r="4" />
    </svg>
)

export const HistoryIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8" />
        <path d="M3 3v5h5" />
        <path d="M12 7v5l4 2" />
    </svg>
)

export const MessageSquareIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
    </svg>
)

export const SettingsIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z" />
        <circle cx="12" cy="12" r="3" />
    </svg>
)

export const HeadphonesIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <path d="M3 14h3a2 2 0 0 1 2 2v3a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-7a9 9 0 0 1 18 0v7a2 2 0 0 1-2 2h-1a2 2 0 0 1-2-2v-3a2 2 0 0 1 2-2h3" />
    </svg>
)

export const LogOutIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4" />
        <polyline points="16 17 21 12 16 7" />
        <line x1="21" x2="9" y1="12" y2="12" />
    </svg>
)

export const ArrowLeftIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <path d="m12 19-7-7 7-7" />
        <path d="M19 12H5" />
    </svg>
)

export const MailIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <rect width="20" height="16" x="2" y="4" rx="2" />
        <path d="m22 7-8.97 5.7a1.94 1.94 0 0 1-2.06 0L2 7" />
    </svg>
)

export const LockIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <rect width="18" height="11" x="3" y="11" rx="2" ry="2" />
        <path d="M7 11V7a5 5 0 0 1 10 0v4" />
    </svg>
)

export const EyeIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <path d="M2.062 12.348a1 1 0 0 1 0-.696 10.75 10.75 0 0 1 19.876 0 1 1 0 0 1 0 .696 10.75 10.75 0 0 1-19.876 0" />
        <circle cx="12" cy="12" r="3" />
    </svg>
)

export const EyeOffIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <path d="M10.733 5.076a10.744 10.744 0 0 1 11.205 6.575 1 1 0 0 1 0 .696 10.747 10.747 0 0 1-1.444 2.49" />
        <path d="M14.084 14.158a3 3 0 0 1-4.242-4.242" />
        <path d="M17.479 17.499a10.75 10.75 0 0 1-15.417-5.151 1 1 0 0 1 0-.696 10.75 10.75 0 0 1 4.446-5.143" />
        <path d="m2 2 20 20" />
    </svg>
)

export const CameraIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <path d="M14.5 4h-5L7 7H4a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V9a2 2 0 0 0-2-2h-3l-2.5-3z" />
        <circle cx="12" cy="13" r="3" />
    </svg>
)

export const CalendarIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <path d="M8 2v4" />
        <path d="M16 2v4" />
        <rect width="18" height="18" x="3" y="4" rx="2" />
        <path d="M3 10h18" />
    </svg>
)

export const ActivityIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <path d="M22 12h-2.48a2 2 0 0 0-1.93 1.46l-2.35 8.36a.25.25 0 0 1-.48 0L9.24 2.18a.25.25 0 0 0-.48 0l-2.35 8.36A2 2 0 0 1 4.49 12H2" />
    </svg>
)

export const CoinsIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <circle cx="8" cy="8" r="6" />
        <path d="M18.09 10.37A6 6 0 1 1 10.34 18" />
        <path d="M7 6h1v4" />
        <path d="m16.71 13.88.7.71-2.82 2.82" />
    </svg>
)

export const TrashIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <path d="M3 6h18" />
        <path d="M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6" />
        <path d="M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2" />
    </svg>
)

/**
 * Compact FPT Play-style golden/orange VIP Shield emblem for clean poster top-right corners.
 * Uses pure geometric paths (no global SVG defs/id collisions).
 */
export const VipShieldIcon: React.FC<{ size?: number | string; className?: string }> = ({
    size = 18,
    className = '',
}) => (
    <svg
        xmlns="http://www.w3.org/2000/svg"
        width={size}
        height={size}
        viewBox="0 0 24 24"
        fill="none"
        aria-hidden="true"
        className={className}
    >
        <path
            d="M12 2.2 4.2 5.4v5.7c0 5.1 3.3 9.4 7.8 10.8 4.5-1.4 7.8-5.7 7.8-10.8V5.4L12 2.2Z"
            fill="#F59E0B"
            stroke="#FEF3C7"
            strokeWidth="1.2"
            strokeLinejoin="round"
        />
        <path
            d="M12 3.8 5.8 6.4v4.7c0 4.2 2.6 7.8 6.2 9.1 3.6-1.3 6.2-4.9 6.2-9.1V6.4L12 3.8Z"
            fill="#EA580C"
        />
        <path
            d="M8.6 9.1 12 16.2l3.4-7.1h-2.1L12 12.4l-1.3-3.3H8.6Z"
            fill="#FFFBEB"
        />
    </svg>
)

export const PremierLeagueIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <path d="M5 8.5L8 4l4 3 4-3 3 4.5v3c0 4.8-3.2 8.5-7 10-3.8-1.5-7-5.2-7-10v-3z" />
        <circle cx="9.5" cy="11.5" r="1" fill="currentColor" stroke="none" />
        <circle cx="14.5" cy="11.5" r="1" fill="currentColor" stroke="none" />
        <path d="M10 14.5c1 .6 3 .6 4 0" />
    </svg>
)

export const BasketballIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <circle cx="12" cy="12" r="10" />
        <path d="M2.1 10.5A10 10 0 0 1 10.5 2.1" />
        <path d="M21.9 13.5a10 10 0 0 1-8.4 8.4" />
        <path d="M2 12h20" />
        <path d="M12 2v20" />
    </svg>
)

export const VideoCountIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <rect width="16" height="12" x="2" y="6" rx="2" />
        <path d="m9.5 9.5 5 2.5-5 2.5v-5z" fill="currentColor" stroke="none" />
        <path d="M6 3h12" />
    </svg>
)

export const LayersIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <path d="m12.83 2.18a2 2 0 0 0-1.66 0L2.6 6.08a1 1 0 0 0 0 1.83l8.58 3.91a2 2 0 0 0 1.66 0l8.58-3.9a1 1 0 0 0 0-1.83Z" />
        <path d="m22 17.65-9.17 4.16a2 2 0 0 1-1.66 0L2 17.65" />
        <path d="m22 12.65-9.17 4.16a2 2 0 0 1-1.66 0L2 12.65" />
    </svg>
)

export const GhostIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <path d="M9 10h.01" />
        <path d="M15 10h.01" />
        <path d="M12 2a8 8 0 0 0-8 8v12l3-3 2.5 2.5L12 19l2.5 2.5L17 19l3 3V10a8 8 0 0 0-8-8z" />
    </svg>
)

export const CompassIcon: React.FC<IconProps> = ({
    size = DEFAULT_SIZE,
    strokeWidth = DEFAULT_STROKE_WIDTH,
    ...props
}) => (
    <svg {...baseSvgProps(size, strokeWidth, props)}>
        <circle cx="12" cy="12" r="10" />
        <polygon points="16.24 7.76 14.12 14.12 7.76 16.24 9.88 9.88 16.24 7.76" />
    </svg>
)

/* ============================================================================
 * Brand Mark
 * ============================================================================ */

export const MeoPhimLogo: React.FC<{ size?: 'sm' | 'md' | 'lg'; className?: string }> = ({
    size = 'md',
    className = '',
}) => {
    const isSmall = size === 'sm'
    const isLarge = size === 'lg'
    return (
        <span
            className={`inline-flex items-center select-none shrink-0 ${
                isLarge ? 'gap-2.5' : isSmall ? 'gap-2' : 'gap-1.5 sm:gap-2.5'
            } ${className}`.trim()}
        >
            <span
                className={`relative inline-flex items-center justify-center rounded-full overflow-hidden ring-1.5 ring-white/20 bg-gradient-to-br from-[#FF5500] to-[#FF7315] shadow-[0_6px_20px_-3px_rgba(255,85,0,0.5)] shrink-0 ${
                    isLarge ? 'w-9 h-9' : isSmall ? 'w-7 h-7' : 'w-7 h-7 sm:w-8 sm:h-8'
                }`}
            >
                <img
                    src={cdnAssetUrl('/branding/meo-avatar.webp')}
                    onError={(e: any) => {
                        e.currentTarget.onerror = null
                        e.currentTarget.src = cdnAssetUrl('/branding/meo-avatar.png')
                    }}
                    alt="MeoPhim"
                    className="w-full h-full object-cover rounded-full"
                    width={isLarge ? 36 : isSmall ? 28 : 32}
                    height={isLarge ? 36 : isSmall ? 28 : 32}
                />
            </span>
            <span
                className={`font-black tracking-tight text-white leading-none font-['Outfit'] hidden min-[360px]:inline ${
                    isLarge ? 'text-2xl' : isSmall ? 'text-[17px]' : 'text-[15px] sm:text-[19px]'
                }`}
            >
                MeoPhim
            </span>
        </span>
    )
}
