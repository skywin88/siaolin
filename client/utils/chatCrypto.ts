/**
 * Client-Side Zero-Knowledge E2EE Passphrase Cipher (PBKDF2-SHA256 + AES-256-GCM via Web Crypto API)
 * Fail-closed when passphrase or crypto.subtle is unavailable.
 */

const E2EE_CLIENT_PREFIX_V2 = 'E2EE_LOCK::v2::'
const E2EE_CLIENT_PREFIX_V1 = 'E2EE_LOCK::v1::'
const PBKDF2_ITERATIONS = 310_000
const SALT_LENGTH = 16
const IV_LENGTH = 12

function getWebCrypto(): Crypto {
  const c = typeof globalThis !== 'undefined' ? globalThis.crypto : undefined
  if (!c || !c.subtle || typeof c.getRandomValues !== 'function') {
    throw new Error('Web Crypto API (crypto.subtle) không khả dụng trong môi trường hiện tại.')
  }
  return c
}

function bytesToHex(bytes: Uint8Array): string {
  let hex = ''
  for (let i = 0; i < bytes.length; i++) {
    hex += bytes[i].toString(16).padStart(2, '0')
  }
  return hex
}

function hexToBytes(hex: string): Uint8Array | null {
  const clean = hex.trim()
  if (!clean || clean.length % 2 !== 0 || !/^[0-9a-fA-F]+$/.test(clean)) return null
  const out = new Uint8Array(clean.length / 2)
  for (let i = 0; i < out.length; i++) {
    out[i] = parseInt(clean.slice(i * 2, i * 2 + 2), 16)
  }
  return out
}

async function deriveAesGcmKey(
  subtle: SubtleCrypto,
  passphrase: string,
  salt: Uint8Array,
  usage: 'encrypt' | 'decrypt'
): Promise<CryptoKey> {
  const keyMaterial = await subtle.importKey(
    'raw',
    new TextEncoder().encode(passphrase),
    'PBKDF2',
    false,
    ['deriveKey']
  )
  return subtle.deriveKey(
    {
      name: 'PBKDF2',
      salt: salt as BufferSource,
      iterations: PBKDF2_ITERATIONS,
      hash: 'SHA-256',
    },
    keyMaterial,
    { name: 'AES-GCM', length: 256 },
    false,
    [usage]
  )
}

export function isClientE2eeLocked(content: string): boolean {
  return Boolean(
    content &&
      (content.startsWith(E2EE_CLIENT_PREFIX_V2) || content.startsWith(E2EE_CLIENT_PREFIX_V1))
  )
}

export async function encryptClientE2ee(plaintext: string, passphrase: string): Promise<string> {
  const key = (passphrase || '').trim()
  if (!key) {
    throw new Error('Thiếu Khóa Mật Mã Riêng E2EE — không thể mã hóa tin nhắn.')
  }
  if (!plaintext) {
    throw new Error('Nội dung tin nhắn rỗng.')
  }

  const webCrypto = getWebCrypto()
  const salt = webCrypto.getRandomValues(new Uint8Array(SALT_LENGTH))
  const iv = webCrypto.getRandomValues(new Uint8Array(IV_LENGTH))
  const aesKey = await deriveAesGcmKey(webCrypto.subtle, key, salt, 'encrypt')
  const cipherBuffer = await webCrypto.subtle.encrypt(
    { name: 'AES-GCM', iv: iv as BufferSource },
    aesKey,
    new TextEncoder().encode(plaintext)
  )
  return `${E2EE_CLIENT_PREFIX_V2}${bytesToHex(salt)}::${bytesToHex(iv)}::${bytesToHex(
    new Uint8Array(cipherBuffer)
  )}`
}

export async function decryptClientE2ee(
  content: string,
  passphrase: string
): Promise<{ locked: boolean; unlocked: boolean; text: string }> {
  if (!isClientE2eeLocked(content)) {
    return { locked: false, unlocked: true, text: content }
  }
  const key = (passphrase || '').trim()
  if (!key) {
    return {
      locked: true,
      unlocked: false,
      text: '🔒 [Tin nhắn khóa E2EE đầu-cuối — Nhập Khóa Mật Mã Riêng để giải mã]',
    }
  }
  if (!content.startsWith(E2EE_CLIENT_PREFIX_V2)) {
    return {
      locked: true,
      unlocked: false,
      text: '🔒 [Bản mã E2EE phiên bản cũ không còn được hỗ trợ vì lý do bảo mật]',
    }
  }

  let webCrypto: Crypto
  try {
    webCrypto = getWebCrypto()
  } catch {
    return {
      locked: true,
      unlocked: false,
      text: '🔒 [Trình duyệt không hỗ trợ Web Crypto API (HTTPS) để giải mã E2EE]',
    }
  }

  try {
    const parts = content.slice(E2EE_CLIENT_PREFIX_V2.length).split('::')
    if (parts.length !== 3) {
      return { locked: true, unlocked: false, text: '🔒 [Định dạng bản mã E2EE không hợp lệ]' }
    }
    const salt = hexToBytes(parts[0])
    const iv = hexToBytes(parts[1])
    const cipherBytes = hexToBytes(parts[2])
    if (!salt || salt.length !== SALT_LENGTH || !iv || iv.length !== IV_LENGTH || !cipherBytes) {
      return { locked: true, unlocked: false, text: '🔒 [Định dạng bản mã E2EE không hợp lệ]' }
    }

    const aesKey = await deriveAesGcmKey(webCrypto.subtle, key, salt, 'decrypt')
    const plainBuffer = await webCrypto.subtle.decrypt(
      { name: 'AES-GCM', iv: iv as BufferSource },
      aesKey,
      cipherBytes as BufferSource
    )
    return {
      locked: true,
      unlocked: true,
      text: new TextDecoder().decode(plainBuffer),
    }
  } catch {
    return {
      locked: true,
      unlocked: false,
      text: '🔒 [Sai Khóa Mật Mã Riêng E2EE — Không thể giải mã nội dung]',
    }
  }
}

export function formatEphemeralTtlLabel(seconds: number): string {
  if (!seconds || seconds <= 0) return 'Không tự hủy (Lưu bảo mật)'
  if (seconds <= 300) return 'Tự hủy sau 5 Phút'
  if (seconds <= 3600) return 'Tự hủy sau 1 Giờ'
  if (seconds <= 86400) return 'Tự hủy sau 24 Giờ'
  return 'Tự hủy sau 7 Ngày'
}
