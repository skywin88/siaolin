/**
 * ==============================================================================
 * MEOPHIM ENTERPRISE - PM2 PRODUCTION ECOSYSTEM CONFIGURATION (Next.js)
 * Zero-Downtime Reload: pm2 startOrReload ecosystem.config.js --env production --update-env
 * ==============================================================================
 */
const fs = require('fs');
const path = require('path');

const ROOT_DIR = path.resolve(__dirname);
const LOGS_DIR = path.resolve(ROOT_DIR, 'logs');
const CLIENT_DIR = path.resolve(__dirname, 'client');
const STANDALONE_ROOT = path.resolve(CLIENT_DIR, '.next', 'standalone');

/**
 * Auto-detect Next.js standalone server.js up to depth 3 (excluding node_modules and .next).
 * Supports both flat `.next/standalone/server.js` and nested monorepo output paths.
 */
function findStandaloneServer(baseDir, maxDepth = 3) {
  if (!fs.existsSync(baseDir)) return null;

  const direct = path.join(baseDir, 'server.js');
  try {
    if (fs.existsSync(direct) && fs.statSync(direct).isFile()) {
      return direct;
    }
  } catch {
    return null;
  }

  const queue = [{ dir: baseDir, depth: 0 }];
  while (queue.length > 0) {
    const { dir, depth } = queue.shift();
    if (depth >= maxDepth) continue;

    let entries;
    try {
      entries = fs
        .readdirSync(dir, { withFileTypes: true })
        .sort((a, b) => a.name.localeCompare(b.name));
    } catch {
      continue;
    }

    for (const entry of entries) {
      if (!entry.isDirectory()) continue;
      if (entry.name === 'node_modules' || entry.name === '.next') continue;

      const subdir = path.join(dir, entry.name);
      const candidate = path.join(subdir, 'server.js');
      try {
        if (fs.existsSync(candidate) && fs.statSync(candidate).isFile()) {
          return candidate;
        }
      } catch {
        // Ignore unreadable entries and continue scanning
      }

      if (depth + 1 < maxDepth) {
        queue.push({ dir: subdir, depth: depth + 1 });
      }
    }
  }

  return null;
}

const STANDALONE_SERVER = findStandaloneServer(STANDALONE_ROOT, 3);
const USE_STANDALONE = Boolean(STANDALONE_SERVER);

const PLACEHOLDER_SECRET_REGEX =
  /^(?:replace_with_|change[-_]?me|placeholder|your[-_]?(?:secret|revalidate)|default[-_]?secret|insecure|example|django-insecure-)/i;
const PLACEHOLDER_CDN_REGEX = /cdn\.yourdomain\.com/i;

function parseEnvFile(filePath) {
  const result = {};
  if (!fs.existsSync(filePath)) return result;
  try {
    const raw = fs.readFileSync(filePath, 'utf8');
    for (const rawLine of raw.split(/\r?\n/)) {
      const line = rawLine.trim();
      if (!line || line.startsWith('#')) continue;
      const eqIdx = line.indexOf('=');
      if (eqIdx <= 0) continue;
      const key = line.slice(0, eqIdx).trim();
      let val = line.slice(eqIdx + 1).trim();
      if (
        val.length >= 2 &&
        ((val.startsWith('"') && val.endsWith('"')) ||
          (val.startsWith("'") && val.endsWith("'")))
      ) {
        val = val.slice(1, -1).trim();
      }
      if (key) {
        result[key] = val;
      }
    }
  } catch {
    // Ignore unreadable .env files and rely on process.env/defaults
  }
  return result;
}

const rootEnv = parseEnvFile(path.join(ROOT_DIR, '.env'));
const serverEnv = parseEnvFile(path.join(ROOT_DIR, 'server', '.env'));
const clientProdEnv = parseEnvFile(path.join(CLIENT_DIR, '.env.production'));

function resolveFirstNonEmpty(keys, fallback = '', validator = null) {
  const sources = [process.env, clientProdEnv, serverEnv, rootEnv];
  for (const key of keys) {
    for (const src of sources) {
      if (!src || typeof src[key] !== 'string') continue;
      const trimmed = src[key].trim();
      if (!trimmed) continue;
      if (validator && !validator(trimmed)) continue;
      return trimmed;
    }
  }
  return fallback;
}

function isUsableSecret(val) {
  return Boolean(val) && !PLACEHOLDER_SECRET_REGEX.test(val);
}

function isUsableCdnUrl(val) {
  return Boolean(val) && !PLACEHOLDER_CDN_REGEX.test(val);
}

function resolveBooleanString(keys, fallback = 'true') {
  const sources = [process.env, clientProdEnv, serverEnv, rootEnv];
  for (const key of keys) {
    for (const src of sources) {
      if (!src || typeof src[key] !== 'string') continue;
      const lower = src[key].trim().toLowerCase();
      if (['false', '0', 'no', 'off'].includes(lower)) return 'false';
      if (['true', '1', 'yes', 'on'].includes(lower)) return 'true';
    }
  }
  return fallback;
}

// Respect explicit empty string in process.env or client/.env.production for NEXT_PUBLIC_CDN_URL
function resolveCdnBaseUrl() {
  if (typeof process.env.NEXT_PUBLIC_CDN_URL === 'string') {
    const val = process.env.NEXT_PUBLIC_CDN_URL.trim();
    return isUsableCdnUrl(val) ? val : '';
  }
  if (Object.prototype.hasOwnProperty.call(clientProdEnv, 'NEXT_PUBLIC_CDN_URL')) {
    const val = clientProdEnv.NEXT_PUBLIC_CDN_URL.trim();
    return isUsableCdnUrl(val) ? val : '';
  }
  return resolveFirstNonEmpty(
    ['NEXT_PUBLIC_CDN_URL', 'CDN_PUBLIC_DOMAIN'],
    '',
    isUsableCdnUrl
  );
}

fs.mkdirSync(LOGS_DIR, { recursive: true });

// Default to 2 cluster instances for zero-downtime `pm2 reload`; override via PM2_INSTANCES
const parsedInstances = parseInt(process.env.PM2_INSTANCES || '2', 10);
const INSTANCES = Number.isFinite(parsedInstances) && parsedInstances >= 1 ? parsedInstances : 2;

const SITE_URL = resolveFirstNonEmpty(['NEXT_PUBLIC_SITE_URL'], '');
const CDN_URL = resolveCdnBaseUrl();
const INTERNAL_API = resolveFirstNonEmpty(['INTERNAL_API_URL'], 'http://127.0.0.1:8000');
const REVALIDATE_SECRET = resolveFirstNonEmpty(['REVALIDATE_SECRET'], '', isUsableSecret);
const INTERNAL_SYNC_SECRET = resolveFirstNonEmpty(['INTERNAL_SYNC_SECRET'], '', isUsableSecret);
const TURNSTILE_SITE_KEY = resolveFirstNonEmpty(['NEXT_PUBLIC_TURNSTILE_SITE_KEY'], '');
const CDN_PROXY_IMAGES = resolveBooleanString(
  ['NEXT_PUBLIC_CDN_PROXY_IMAGES', 'CDN_PROXY_IMAGES'],
  'true'
);
const CDN_PROXY_HLS = resolveBooleanString(
  ['NEXT_PUBLIC_CDN_PROXY_HLS', 'CDN_PROXY_HLS'],
  'true'
);

const sharedEnv = {
  NODE_ENV: 'production',
  HOSTNAME: '127.0.0.1',
  PORT: '3000',
  NEXT_TELEMETRY_DISABLED: '1',
  INTERNAL_API_URL: INTERNAL_API,
  BACKEND_URL: resolveFirstNonEmpty(['BACKEND_URL'], INTERNAL_API),
  BASE_URL: resolveFirstNonEmpty(['BASE_URL'], SITE_URL),
  NEXT_PUBLIC_SITE_URL: SITE_URL,
  NEXT_PUBLIC_CDN_URL: CDN_URL,
  NEXT_PUBLIC_CDN_PROXY_IMAGES: CDN_PROXY_IMAGES,
  NEXT_PUBLIC_CDN_PROXY_HLS: CDN_PROXY_HLS,
  NEXT_PUBLIC_API_URL: resolveFirstNonEmpty(['NEXT_PUBLIC_API_URL'], '/api'),
  ...(REVALIDATE_SECRET ? { REVALIDATE_SECRET } : {}),
  ...(INTERNAL_SYNC_SECRET ? { INTERNAL_SYNC_SECRET } : {}),
  ...(TURNSTILE_SITE_KEY
    ? { NEXT_PUBLIC_TURNSTILE_SITE_KEY: TURNSTILE_SITE_KEY }
    : {}),
};

module.exports = {
  apps: [
    {
      name: 'meophim-frontend',
      cwd: USE_STANDALONE ? path.dirname(STANDALONE_SERVER) : CLIENT_DIR,
      script: USE_STANDALONE
        ? 'server.js'
        : path.join(CLIENT_DIR, 'node_modules', 'next', 'dist', 'bin', 'next'),
      args: USE_STANDALONE ? '' : 'start -H 127.0.0.1 -p 3000',
      exec_mode: 'cluster',
      instances: INSTANCES,
      autorestart: true,
      watch: false,
      max_memory_restart: '800M',
      kill_timeout: 20000,
      listen_timeout: 15000,
      exp_backoff_restart_delay: 100,
      min_uptime: '10s',
      max_restarts: 10,
      merge_logs: true,
      log_date_format: 'YYYY-MM-DD HH:mm:ss Z',
      out_file: path.join(LOGS_DIR, 'pm2-frontend-out.log'),
      error_file: path.join(LOGS_DIR, 'pm2-frontend-error.log'),
      env: { ...sharedEnv },
      env_production: { ...sharedEnv },
    },
  ],
};
