import React, { FunctionComponent } from 'react'
import AdSlot, { AdSlotProps } from 'components/shared/AdSlot'

export interface AdBannerProps {
    position:
        | 'header_banner'
        | 'footer_banner'
        | 'catfish_bottom'
        | 'sticky_bottom'
        | 'floating_corner'
        | 'sidebar_banner'
        | 'native_infeed'
        | 'watch_below_player'
        | 'next_ep_card'
        | 'popup_overlay'
        | 'interstitial'
        | 'popup_interstitial'
        | string
    className?: string
    maxItems?: number
}

const AdBanner: FunctionComponent<AdBannerProps> = ({ position, className = '', maxItems }) => {
    return <AdSlot position={position as AdSlotProps['position']} className={className} maxItems={maxItems} />
}

export default AdBanner
