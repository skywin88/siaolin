import Document, { Html, Head, Main, NextScript, DocumentContext } from 'next/document'
import React from 'react'

function computeBypassToken(rawKey: string): string {
    const input = `${String(rawKey || '').trim()}::meophim_bypass_v1`
    let h1 = 0x811c9dc5
    let h2 = 0x9e3779b9
    for (let i = 0; i < input.length; i += 1) {
        const ch = input.charCodeAt(i)
        h1 ^= ch
        h1 = Math.imul(h1, 0x01000193)
        h2 ^= ch + (i << 5)
        h2 = Math.imul(h2, 0x85ebca6b)
    }
    return `${(h1 >>> 0).toString(16).padStart(8, '0')}${(h2 >>> 0).toString(16).padStart(8, '0')}`
}

function getConfiguredBypassToken(): string {
    const key = (process.env.NEXT_PUBLIC_DEVTOOLS_BYPASS_KEY || '').trim()
    return key ? computeBypassToken(key) : ''
}

function shouldRedirectToBlankOnLockdown(): boolean {
    return process.env.NEXT_PUBLIC_ANTIDEVTOOLS_BLANK_REDIRECT === 'true'
}

const UNICODE_VI =
    'U+0102-0103, U+0110-0111, U+0128-0129, U+0168-0169, U+01A0-01A1, U+01AF-01B0, U+0300-0301, U+0303-0304, U+0308-0309, U+0323, U+0329, U+1EA0-1EF9, U+20AB'
const UNICODE_LATIN_EXT =
    'U+0100-02BA, U+02BD-02C5, U+02C7-02CC, U+02CE-02D7, U+02DD-02FF, U+0304, U+0308, U+0329, U+1D00-1DBF, U+1E00-1E9F, U+1EF2-1EFF, U+2020, U+20A0-20AB, U+20AD-20C4, U+2113, U+2C60-2C7F, U+A720-A7FF'
const UNICODE_LATIN =
    'U+0000-00FF, U+0131, U+0152-0153, U+02BB-02BC, U+02C6, U+02DA, U+02DC, U+0304, U+0308, U+0329, U+2000-206F, U+20AC, U+2122, U+2191, U+2193, U+2212, U+2215, U+FEFF, U+FFFD'
const UNICODE_CYRILLIC = 'U+0301, U+0400-045F, U+0490-0491, U+04B0-04B1, U+2116'

const FONT_FACE_DEFS: Array<[string, number, string, string]> = [
    ['Be Vietnam Pro', 400, 'font-1.woff2', UNICODE_VI],
    ['Be Vietnam Pro', 400, 'font-2.woff2', UNICODE_LATIN_EXT],
    ['Be Vietnam Pro', 400, 'font-3.woff2', UNICODE_LATIN],
    ['Be Vietnam Pro', 500, 'font-4.woff2', UNICODE_VI],
    ['Be Vietnam Pro', 500, 'font-5.woff2', UNICODE_LATIN_EXT],
    ['Be Vietnam Pro', 500, 'font-6.woff2', UNICODE_LATIN],
    ['Be Vietnam Pro', 600, 'font-7.woff2', UNICODE_VI],
    ['Be Vietnam Pro', 600, 'font-8.woff2', UNICODE_LATIN_EXT],
    ['Be Vietnam Pro', 600, 'font-9.woff2', UNICODE_LATIN],
    ['Be Vietnam Pro', 700, 'font-10.woff2', UNICODE_VI],
    ['Be Vietnam Pro', 700, 'font-11.woff2', UNICODE_LATIN_EXT],
    ['Be Vietnam Pro', 700, 'font-12.woff2', UNICODE_LATIN],
    ['Be Vietnam Pro', 800, 'font-13.woff2', UNICODE_VI],
    ['Be Vietnam Pro', 800, 'font-14.woff2', UNICODE_LATIN_EXT],
    ['Be Vietnam Pro', 800, 'font-15.woff2', UNICODE_LATIN],
    ['Be Vietnam Pro', 900, 'font-16.woff2', UNICODE_VI],
    ['Be Vietnam Pro', 900, 'font-17.woff2', UNICODE_LATIN_EXT],
    ['Be Vietnam Pro', 900, 'font-18.woff2', UNICODE_LATIN],
    ['Playfair Display', 700, 'font-19.woff2', UNICODE_CYRILLIC],
    ['Playfair Display', 700, 'font-20.woff2', UNICODE_VI],
    ['Playfair Display', 700, 'font-21.woff2', UNICODE_LATIN_EXT],
    ['Playfair Display', 700, 'font-22.woff2', UNICODE_LATIN],
    ['Playfair Display', 800, 'font-19.woff2', UNICODE_CYRILLIC],
    ['Playfair Display', 800, 'font-20.woff2', UNICODE_VI],
    ['Playfair Display', 800, 'font-21.woff2', UNICODE_LATIN_EXT],
    ['Playfair Display', 800, 'font-22.woff2', UNICODE_LATIN],
]

function buildSelfHostedFontCss(cdnPrefix: string): string {
    return FONT_FACE_DEFS.map(
        ([family, weight, file, range]) =>
            `@font-face{font-family:'${family}';font-style:normal;font-weight:${weight};font-display:swap;src:url('${cdnPrefix}/fonts/${file}') format('woff2');unicode-range:${range};}`
    ).join('')
}

function buildPrehydrationAntidevtoolsScript(bypassToken: string, _redirectToBlank?: boolean): string {
    const safeBt = JSON.stringify(bypassToken || '')
    return `(function(){try{if(typeof navigator!=='undefined'&&/googlebot|bingbot|yandexbot|duckduckbot|facebookexternalhit|twitterbot|zalo|google-inspectiontool|adsbot-google/i.test(navigator.userAgent))return;try{if(window.sessionStorage)window.sessionStorage.removeItem('antidevtools_locked');}catch(e){}var p=((window.location&&window.location.pathname)||'').toLowerCase();if(p.indexOf('/mralex')===0||p.indexOf('/admin')===0)return;var bt=${safeBt};if(bt){var h=function(k){var s=String(k||'').trim()+'::meophim_bypass_v1',h1=0x811c9dc5,h2=0x9e3779b9,i=0,c;for(;i<s.length;i++){c=s.charCodeAt(i);h1^=c;h1=Math.imul(h1,0x01000193);h2^=c+(i<<5);h2=Math.imul(h2,0x85ebca6b);}return ('00000000'+(h1>>>0).toString(16)).slice(-8)+('00000000'+(h2>>>0).toString(16)).slice(-8);};try{var qs=window.location&&window.location.search;if(qs&&typeof URLSearchParams!=='undefined'){var q=new URLSearchParams(qs).get('mp_debug');if(q&&h(q)===bt){try{if(window.sessionStorage){window.sessionStorage.setItem('meophim_devtools_bypass',bt);}}catch(e){}return;}}}catch(e){}try{if(window.sessionStorage&&window.sessionStorage.getItem('meophim_devtools_bypass')===bt)return;}catch(e){}}}catch(e){}})();`
}

class MyDocument extends Document {
    static async getInitialProps(ctx: DocumentContext) {
        const initialProps = await Document.getInitialProps(ctx)
        return { ...initialProps }
    }

    render() {
        const rawCdn = (process.env.NEXT_PUBLIC_CDN_URL || '').trim().replace(/\/+$/, '')
        let cdnPrefix = ''
        if (rawCdn && !/cdn\.yourdomain\.com/i.test(rawCdn)) {
            try {
                const parsed = new URL(rawCdn)
                if (
                    (parsed.protocol === 'https:' || parsed.protocol === 'http:') &&
                    !/cdn\.yourdomain\.com/i.test(parsed.hostname)
                ) {
                    const cleanPath = parsed.pathname.replace(/\/+$/, '')
                    cdnPrefix = cleanPath ? `${parsed.origin}${cleanPath}` : parsed.origin
                }
            } catch {
                cdnPrefix = ''
            }
        }
        const fontFaceCss = buildSelfHostedFontCss(cdnPrefix)
        const prehydrationGuardScript = buildPrehydrationAntidevtoolsScript(
            getConfiguredBypassToken(),
            shouldRedirectToBlankOnLockdown()
        )

        return (
            <Html lang="vi">
                <Head>
                    <meta
                        name="viewport"
                        content="width=device-width, initial-scale=1, viewport-fit=cover"
                    />
                    <script
                        id="antidevtools-prehydration-guard"
                        dangerouslySetInnerHTML={{ __html: prehydrationGuardScript }}
                    />
                    <meta name="referrer" content="strict-origin-when-cross-origin" />
                    <meta name="theme-color" content="#0d1017" />
                    <meta name="apple-mobile-web-app-capable" content="yes" />
                    <meta name="apple-mobile-web-app-status-bar-style" content="black-translucent" />
                    <meta name="view-transition" content="same-origin" />
                    {cdnPrefix && <link rel="preconnect" href={cdnPrefix} crossOrigin="anonymous" />}
                    <link
                        rel="preload"
                        as="font"
                        type="font/woff2"
                        crossOrigin="anonymous"
                        href={`${cdnPrefix}/fonts/font-1.woff2`}
                    />
                    <link
                        rel="preload"
                        as="font"
                        type="font/woff2"
                        crossOrigin="anonymous"
                        href={`${cdnPrefix}/fonts/font-10.woff2`}
                    />
                    <style id="self-hosted-fonts" dangerouslySetInnerHTML={{ __html: fontFaceCss }} />
                    <link rel="icon" href={`${cdnPrefix}/branding/favicon.ico`} />
                    <link rel="shortcut icon" href={`${cdnPrefix}/branding/favicon.ico`} />
                    <link rel="icon" type="image/png" sizes="192x192" href={`${cdnPrefix}/branding/icon-192.png`} />
                    <link rel="apple-touch-icon" sizes="180x180" href={`${cdnPrefix}/branding/apple-touch-icon.png`} />
                    <link rel="manifest" href="/manifest.json" />
                    <meta property="og:image" content={`${cdnPrefix}/branding/meo-avatar.webp`} />
                </Head>
                <body className="bg-[var(--bg-page,#0d1017)] text-[#F8FAFC] selection:bg-[var(--accent,#FF5500)] selection:text-white">
                    <Main />
                    <NextScript />
                </body>
            </Html>
        )
    }
}

export default MyDocument
