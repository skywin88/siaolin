import assert from 'node:assert/strict'
import { extractStrictYouTubeId, parseHeroVideoSource } from '../client/utils/heroVideo.ts'

interface TestCase {
    name: string
    input: any
    expectedId: string | null
    expectedKind?: 'youtube' | 'hls' | 'video' | null
    expectedUrl?: string
}

console.log('=================================================================')
console.log('🧪 TEST SUITE 1: HERO VIDEO URL PARSER & YOUTUBE ID EXTRACTION')
console.log('=================================================================\n')

const testCases: TestCase[] = [
    // 1. YouTube Short URL with tracking query params
    {
        name: 'YouTube youtu.be URL with tracking param ?si=',
        input: 'https://youtu.be/OiR_lMNlJko?si=_FBOtzotMRMBNgvO',
        expectedId: 'OiR_lMNlJko',
        expectedKind: 'youtube',
        expectedUrl: 'https://www.youtube.com/watch?v=OiR_lMNlJko',
    },
    // 2. YouTube standard watch URL with extra query params
    {
        name: 'YouTube watch URL with extra param &t=10s',
        input: 'https://www.youtube.com/watch?v=OiR_lMNlJko&t=10s',
        expectedId: 'OiR_lMNlJko',
        expectedKind: 'youtube',
        expectedUrl: 'https://www.youtube.com/watch?v=OiR_lMNlJko',
    },
    // 3. YouTube Shorts URL
    {
        name: 'YouTube Shorts URL',
        input: 'https://www.youtube.com/shorts/OiR_lMNlJko',
        expectedId: 'OiR_lMNlJko',
        expectedKind: 'youtube',
        expectedUrl: 'https://www.youtube.com/watch?v=OiR_lMNlJko',
    },
    // 4. YouTube Embed URL
    {
        name: 'YouTube Embed URL',
        input: 'https://www.youtube.com/embed/OiR_lMNlJko',
        expectedId: 'OiR_lMNlJko',
        expectedKind: 'youtube',
        expectedUrl: 'https://www.youtube.com/watch?v=OiR_lMNlJko',
    },
    // 5. Protocol-less youtu.be URL with query param
    {
        name: 'Protocol-less youtu.be URL with param',
        input: 'youtu.be/OiR_lMNlJko?si=abc',
        expectedId: 'OiR_lMNlJko',
        expectedKind: 'youtube',
        expectedUrl: 'https://www.youtube.com/watch?v=OiR_lMNlJko',
    },
    // 6. Bare 11-char YouTube Video ID
    {
        name: 'Bare 11-character YouTube Video ID',
        input: 'OiR_lMNlJko',
        expectedId: 'OiR_lMNlJko',
        expectedKind: 'youtube',
        expectedUrl: 'https://www.youtube.com/watch?v=OiR_lMNlJko',
    },
    // 7. Security & XSS & Malicious Injection & Invalid
    {
        name: 'Blocked Scheme: javascript:alert(1)',
        input: 'javascript:alert(1)',
        expectedId: null,
        expectedKind: null,
    },
    {
        name: 'Unsafe Characters Injection: https://youtu.be/<script>',
        input: 'https://youtu.be/<script>',
        expectedId: null,
        expectedKind: null,
    },
    {
        name: 'Imposter Domain: https://not-youtube.com/watch?v=OiR_lMNlJko',
        input: 'https://not-youtube.com/watch?v=OiR_lMNlJko',
        expectedId: null,
        expectedKind: null,
    },
    {
        name: 'Invalid Length (14 chars > 11): OiR_lMNlJko123',
        input: 'OiR_lMNlJko123',
        expectedId: null,
        expectedKind: null,
    },
    {
        name: 'Invalid Length (3 chars < 11): abc',
        input: 'abc',
        expectedId: null,
        expectedKind: null,
    },
    {
        name: 'Blocked Scheme: data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg==',
        input: 'data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg==',
        expectedId: null,
        expectedKind: null,
    },
    {
        name: 'Blocked Scheme: vbscript:msgbox(1)',
        input: 'vbscript:msgbox(1)',
        expectedId: null,
        expectedKind: null,
    },
    {
        name: 'Blocked Scheme: file:///etc/passwd',
        input: 'file:///etc/passwd',
        expectedId: null,
        expectedKind: null,
    },
    {
        name: 'Null input',
        input: null,
        expectedId: null,
        expectedKind: null,
    },
    {
        name: 'Undefined input',
        input: undefined,
        expectedId: null,
        expectedKind: null,
    },
    {
        name: 'Empty string input',
        input: '',
        expectedId: null,
        expectedKind: null,
    },
    {
        name: 'Whitespace-only string input',
        input: '    ',
        expectedId: null,
        expectedKind: null,
    },
    // 8. Direct Video & HLS Stream Recognition
    {
        name: 'Direct MP4 Video: https://example.com/video.mp4',
        input: 'https://example.com/video.mp4',
        expectedId: null,
        expectedKind: 'video',
        expectedUrl: 'https://example.com/video.mp4',
    },
    {
        name: 'HLS Playlist Stream: https://example.com/stream.m3u8',
        input: 'https://example.com/stream.m3u8',
        expectedId: null,
        expectedKind: 'hls',
        expectedUrl: 'https://example.com/stream.m3u8',
    },
    {
        name: 'HTTP Direct Video upgraded to HTTPS: http://cdn.example.com/video.webm',
        input: 'http://cdn.example.com/video.webm',
        expectedId: null,
        expectedKind: 'video',
        expectedUrl: 'https://cdn.example.com/video.webm',
    },
    {
        name: 'Safe relative local media: /media/hero_previews/sample.mp4',
        input: '/media/hero_previews/sample.mp4',
        expectedId: null,
        expectedKind: 'video',
        expectedUrl: '/media/hero_previews/sample.mp4',
    },
    {
        name: 'Safe relative local HLS: /media/sample.m3u8',
        input: '/media/sample.m3u8',
        expectedId: null,
        expectedKind: 'hls',
        expectedUrl: '/media/sample.m3u8',
    },
    {
        name: 'Path Traversal attempt blocked: /media/../etc/passwd',
        input: '/media/../etc/passwd',
        expectedId: null,
        expectedKind: null,
    },
    // 9. Bunny.net Stream recognition & auto-normalization
    {
        name: 'Bunny Stream /play/ URL normalized to /embed/ with autoplay and loop',
        input: 'https://player.mediadelivery.net/play/816614/47702c6a-aef1-4bad-88f5-4d03c75197c9',
        expectedId: null,
        expectedKind: 'bunny',
        expectedUrl:
            'https://player.mediadelivery.net/embed/816614/47702c6a-aef1-4bad-88f5-4d03c75197c9?autoplay=true&loop=true&preload=true&responsive=true',
    },
    {
        name: 'Bunny Stream /embed/ URL preserved with optimal parameters',
        input: 'https://iframe.mediadelivery.net/embed/816614/47702c6a-aef1-4bad-88f5-4d03c75197c9',
        expectedId: null,
        expectedKind: 'bunny',
        expectedUrl:
            'https://iframe.mediadelivery.net/embed/816614/47702c6a-aef1-4bad-88f5-4d03c75197c9?autoplay=true&loop=true&preload=true&responsive=true',
    },
    // 10. CDN Signed URLs with token & expires query parameters
    {
        name: 'CDN Direct MP4 with signed security query params',
        input: 'https://cdn.mediastore.com/trailers/teaser-720p.mp4?token=sec_abc123&expires=1735689600',
        expectedId: null,
        expectedKind: 'video',
        expectedUrl:
            'https://cdn.mediastore.com/trailers/teaser-720p.mp4?token=sec_abc123&expires=1735689600',
    },
    {
        name: 'CDN HLS m3u8 with signed security query params',
        input: 'https://edge.video-cdn.net/hls/master.m3u8?auth_token=eyJhbGciOi...&sign=999',
        expectedId: null,
        expectedKind: 'hls',
        expectedUrl:
            'https://edge.video-cdn.net/hls/master.m3u8?auth_token=eyJhbGciOi...&sign=999',
    },
    // 11. HTML <iframe ...> Embed Code extraction & sanitization
    {
        name: 'Safe HTML <iframe> embed code with Bunny player',
        input: '<iframe src="https://player.mediadelivery.net/play/816614/47702c6a-aef1-4bad-88f5-4d03c75197c9" loading="lazy" style="border:0;" allow="autoplay; fullscreen" allowfullscreen></iframe>',
        expectedId: null,
        expectedKind: 'bunny',
        expectedUrl:
            'https://player.mediadelivery.net/embed/816614/47702c6a-aef1-4bad-88f5-4d03c75197c9?autoplay=true&loop=true&preload=true&responsive=true',
    },
    {
        name: 'Safe HTML <iframe> embed code with general embed URL',
        input: '<iframe src="https://player.vimeo.com/video/123456789" width="640" height="360" frameborder="0" allow="autoplay; fullscreen"></iframe>',
        expectedId: null,
        expectedKind: 'embed',
        expectedUrl: 'https://player.vimeo.com/video/123456789',
    },
    {
        name: 'Malicious <iframe> with javascript: scheme rejected',
        input: '<iframe src="javascript:alert(1)"></iframe>',
        expectedId: null,
        expectedKind: null,
    },
    {
        name: 'Malicious <iframe> with embedded <script> rejected',
        input: '<iframe src="https://example.com/embed"><script>alert(1)</script></iframe>',
        expectedId: null,
        expectedKind: null,
    },
]

let passed = 0
let failed = 0

for (let i = 0; i < testCases.length; i++) {
    const tc = testCases[i]
    try {
        const actualId = extractStrictYouTubeId(tc.input)
        assert.equal(
            actualId,
            tc.expectedId,
            `extractStrictYouTubeId failed for "${tc.input}". Expected: ${tc.expectedId}, Actual: ${actualId}`
        )

        const parsed = parseHeroVideoSource(tc.input)
        if (tc.expectedKind === null || tc.expectedKind === undefined) {
            assert.equal(
                parsed,
                null,
                `parseHeroVideoSource expected null for "${tc.input}", got ${JSON.stringify(parsed)}`
            )
        } else {
            assert.notEqual(
                parsed,
                null,
                `parseHeroVideoSource expected ${tc.expectedKind} for "${tc.input}", got null`
            )
            assert.equal(
                parsed?.kind,
                tc.expectedKind,
                `kind mismatch for "${tc.input}". Expected: ${tc.expectedKind}, Actual: ${parsed?.kind}`
            )
            if (tc.expectedUrl) {
                assert.equal(
                    parsed?.url,
                    tc.expectedUrl,
                    `url mismatch for "${tc.input}". Expected: ${tc.expectedUrl}, Actual: ${parsed?.url}`
                )
            }
            if (tc.expectedKind === 'youtube') {
                assert.equal(
                    (parsed as any)?.videoId,
                    tc.expectedId,
                    `videoId mismatch for "${tc.input}". Expected: ${tc.expectedId}, Actual: ${(parsed as any)?.videoId}`
                )
            }
        }

        console.log(`  ✅ [PASS ${i + 1}/${testCases.length}] ${tc.name}`)
        passed++
    } catch (err: any) {
        console.error(`  ❌ [FAIL ${i + 1}/${testCases.length}] ${tc.name}: ${err.message}`)
        failed++
    }
}

console.log('\n-----------------------------------------------------------------')
console.log(`Results: ${passed} passed, ${failed} failed out of ${testCases.length} total`)
console.log('-----------------------------------------------------------------\n')

if (failed > 0) {
    process.exit(1)
} else {
    console.log('🎉 ALL FRONTEND HERO VIDEO UNIT TESTS PASSED!')
}
