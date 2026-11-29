/**
 * Cloudflare Worker: Xác thực Signed URL (HMAC-SHA256) & Phân phối luồng HLS (.m3u8, .ts, .vtt) & Video (.mp4) từ Cloudflare R2
 * Hardened for Production: Fail-closed signing, strict hex validation, method/HEAD/Range support, anti-traversal, strict CORS allowlist.
 */

const EXPOSED_CORS_HEADERS = 'Content-Length, Content-Range, Accept-Ranges, ETag';
const ALLOWED_EXTENSIONS = new Set(['m3u8', 'ts', 'vtt', 'mp4']);

function resolveCorsOrigin(request, env) {
    const rawAllowlist = (env.ALLOWED_ORIGINS || '').trim();
    if (!rawAllowlist) {
        return '*';
    }
    const allowed = rawAllowlist.split(',').map((s) => s.trim()).filter(Boolean);
    const origin = request.headers.get('Origin') || '';
    if (origin && allowed.includes(origin)) {
        return origin;
    }
    return '';
}

function applyCorsHeaders(headers, corsOrigin) {
    if (corsOrigin) {
        headers.set('Access-Control-Allow-Origin', corsOrigin);
        headers.set('Access-Control-Expose-Headers', EXPOSED_CORS_HEADERS);
        if (corsOrigin !== '*') {
            headers.set('Vary', 'Origin');
        }
    }
    return headers;
}

function makeResponse(body, status, corsOrigin, extraHeaders = {}) {
    const headers = new Headers(extraHeaders);
    applyCorsHeaders(headers, corsOrigin);
    return new Response(body, { status, headers });
}

export default {
    async fetch(request, env, ctx) {
        const corsOrigin = resolveCorsOrigin(request, env);

        // 1. Xử lý CORS Preflight & giới hạn HTTP methods
        if (request.method === 'OPTIONS') {
            const preflightHeaders = new Headers({
                'Access-Control-Allow-Methods': 'GET, HEAD, OPTIONS',
                'Access-Control-Allow-Headers': 'Range, Origin, Accept, Content-Type',
                'Access-Control-Max-Age': '86400',
            });
            applyCorsHeaders(preflightHeaders, corsOrigin);
            return new Response(null, { status: 204, headers: preflightHeaders });
        }

        if (request.method !== 'GET' && request.method !== 'HEAD') {
            return makeResponse('Method Not Allowed', 405, corsOrigin, {
                Allow: 'GET, HEAD, OPTIONS',
            });
        }

        if (!env.R2_BUCKET) {
            return makeResponse('Storage backend not configured', 503, corsOrigin);
        }

        const url = new URL(request.url);
        let decodedPath;
        try {
            decodedPath = decodeURIComponent(url.pathname);
        } catch {
            return makeResponse('Bad Request', 400, corsOrigin);
        }
        const searchParams = url.searchParams;

        // 2. Chống Path Traversal sau khi decode & kiểm tra phần mở rộng tệp (case-insensitive)
        if (decodedPath.includes('..') || decodedPath.includes('\\') || decodedPath.includes('\0')) {
            return makeResponse('Bad Request', 400, corsOrigin);
        }

        const lowerPath = decodedPath.toLowerCase();
        const extMatch = lowerPath.match(/\.([a-z0-9]+)$/);
        const ext = extMatch ? extMatch[1] : '';

        if (!ALLOWED_EXTENSIONS.has(ext)) {
            return makeResponse('File type not permitted', 403, corsOrigin);
        }

        const isM3u8 = ext === 'm3u8';
        const isTs = ext === 'ts';
        const isVtt = ext === 'vtt';
        const isMp4 = ext === 'mp4';

        // 3. Xác thực Signed Token (Fail-Closed cho .m3u8 trừ khi bật ALLOW_UNSIGNED_STREAM='true')
        const secret = (env.STREAM_SIGNING_SECRET || '').trim();
        const allowUnsigned = String(env.ALLOW_UNSIGNED_STREAM || 'false').toLowerCase() === 'true';
        const token = searchParams.get('token');
        const expires = searchParams.get('expires');

        const key = decodedPath.replace(/^\/+/, '');
        if (!key) {
            return makeResponse('Bad Request', 400, corsOrigin);
        }

        if (isM3u8 && !allowUnsigned) {
            if (!secret) {
                return makeResponse('Stream signing not configured', 503, corsOrigin);
            }
            if (!token || !expires) {
                return makeResponse('Missing signed token or expiration', 403, corsOrigin);
            }

            if (!/^\d+$/.test(expires)) {
                return makeResponse('Invalid expiration format', 403, corsOrigin);
            }

            const expSeconds = Number.parseInt(expires, 10);
            const now = Math.floor(Date.now() / 1000);
            if (!Number.isFinite(expSeconds) || expSeconds < now) {
                return makeResponse('Stream token has expired', 403, corsOrigin);
            }

            // Tính toán HMAC-SHA256
            const clientIp = request.headers.get('CF-Connecting-IP') || '';

            const isValid =
                (await verifyHmacToken(secret, `${key}:${expires}:${clientIp}`, token)) ||
                (await verifyHmacToken(secret, `${key}:${expires}:`, token));

            if (!isValid) {
                return makeResponse('Invalid stream signature', 403, corsOrigin);
            }
        }

        // 4. Lấy tệp từ R2 Bucket (HEAD dùng .head(), GET hỗ trợ Range -> 206 Partial Content)
        const isHead = request.method === 'HEAD';
        const hasRangeHeader = request.headers.has('Range');
        let object;
        try {
            object = isHead
                ? await env.R2_BUCKET.head(key)
                : await env.R2_BUCKET.get(key, hasRangeHeader ? { range: request.headers } : undefined);
        } catch (err) {
            if (hasRangeHeader) {
                const headObj = await env.R2_BUCKET.head(key).catch(() => null);
                if (headObj && typeof headObj.size === 'number') {
                    const errHeaders = new Headers({
                        'Content-Range': `bytes */${headObj.size}`,
                        'Accept-Ranges': 'bytes',
                    });
                    applyCorsHeaders(errHeaders, corsOrigin);
                    return new Response('Range Not Satisfiable', { status: 416, headers: errHeaders });
                }
            }
            throw err;
        }

        if (!object) {
            return makeResponse('Stream segment not found', 404, corsOrigin);
        }

        const headers = new Headers();
        object.writeHttpMetadata(headers);
        headers.set('ETag', object.httpEtag);
        headers.set('Accept-Ranges', 'bytes');
        headers.set('X-Content-Type-Options', 'nosniff');
        applyCorsHeaders(headers, corsOrigin);

        if (isM3u8) {
            headers.set('Content-Type', 'application/vnd.apple.mpegurl');
            // Signed playlist không được cache public trên CDN edge để tránh lộ/hết hạn token
            headers.set('Cache-Control', allowUnsigned ? 'public, max-age=60' : 'private, no-store');
        } else if (isTs) {
            headers.set('Content-Type', 'video/mp2t');
            headers.set('Cache-Control', 'public, max-age=31536000, immutable');
        } else if (isVtt) {
            headers.set('Content-Type', 'text/vtt; charset=utf-8');
            headers.set('Cache-Control', 'public, max-age=86400');
        } else if (isMp4) {
            headers.set('Content-Type', 'video/mp4');
            headers.set('Cache-Control', 'public, max-age=2592000, stale-while-revalidate=86400');
        }

        let status = 200;
        if (!isHead && hasRangeHeader && object.range && typeof object.size === 'number' && object.size > 0) {
            let start = 0;
            let end = object.size - 1;
            if (typeof object.range.offset === 'number') {
                start = object.range.offset;
                end = typeof object.range.length === 'number'
                    ? start + object.range.length - 1
                    : object.size - 1;
            } else if (typeof object.range.suffix === 'number') {
                start = Math.max(0, object.size - object.range.suffix);
                end = object.size - 1;
            }
            if (start >= object.size || start > end) {
                headers.set('Content-Range', `bytes */${object.size}`);
                return new Response('Range Not Satisfiable', { status: 416, headers });
            }
            end = Math.min(end, object.size - 1);
            headers.set('Content-Range', `bytes ${start}-${end}/${object.size}`);
            headers.set('Content-Length', String(end - start + 1));
            status = 206;
        } else if (isHead && hasRangeHeader && typeof object.size === 'number' && object.size > 0) {
            // Support Range headers on HEAD requests for video probe (e.g. Safari / Chrome MP4)
            const rangeHeader = request.headers.get('Range') || '';
            const match = rangeHeader.match(/^bytes=(\d*)-(\d*)$/);
            if (match) {
                const rStart = match[1] ? Number.parseInt(match[1], 10) : undefined;
                const rEnd = match[2] ? Number.parseInt(match[2], 10) : undefined;
                let start = 0;
                let end = object.size - 1;
                let valid = false;
                if (rStart !== undefined && !Number.isNaN(rStart)) {
                    start = rStart;
                    end = (rEnd !== undefined && !Number.isNaN(rEnd)) ? rEnd : object.size - 1;
                    valid = true;
                } else if (rEnd !== undefined && !Number.isNaN(rEnd)) {
                    start = Math.max(0, object.size - rEnd);
                    end = object.size - 1;
                    valid = true;
                }
                if (valid) {
                    if (start >= object.size || start > end) {
                        headers.set('Content-Range', `bytes */${object.size}`);
                        return new Response(null, { status: 416, headers });
                    }
                    end = Math.min(end, object.size - 1);
                    headers.set('Content-Range', `bytes ${start}-${end}/${object.size}`);
                    headers.set('Content-Length', String(end - start + 1));
                    status = 206;
                } else {
                    headers.set('Content-Length', String(object.size));
                }
            } else {
                headers.set('Content-Length', String(object.size));
            }
        } else if (typeof object.size === 'number') {
            headers.set('Content-Length', String(object.size));
        }

        return new Response(isHead ? null : object.body, { status, headers });
    },
};

async function verifyHmacToken(secret, message, tokenHex) {
    // Chặn token không phải chuỗi hex hợp lệ (SHA-256 = 64 ký tự hex) để tránh crash Worker
    if (typeof tokenHex !== 'string' || !/^[0-9a-fA-F]{64}$/.test(tokenHex)) {
        return false;
    }

    const encoder = new TextEncoder();
    const key = await crypto.subtle.importKey(
        'raw',
        encoder.encode(secret),
        { name: 'HMAC', hash: 'SHA-256' },
        false,
        ['verify']
    );

    const pairs = tokenHex.match(/.{2}/g);
    if (!pairs) {
        return false;
    }
    const tokenBytes = new Uint8Array(pairs.map((byte) => Number.parseInt(byte, 16)));

    return await crypto.subtle.verify(
        'HMAC',
        key,
        tokenBytes,
        encoder.encode(message)
    );
}
