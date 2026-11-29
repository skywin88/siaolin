"""
Single Source of Truth (SSOT) for HTML sanitization, Unicode NFC normalization,
Vietnamese accent stripping, CSV text normalization, and search intent query normalization.
"""

from __future__ import annotations

import html
import re
import unicodedata
from typing import Any

_SCRIPT_STYLE_RE = re.compile(r'<(script|style)\b[^>]*>.*?</\1>', re.IGNORECASE | re.DOTALL)
_HTML_COMMENT_RE = re.compile(r'<!--.*?-->', re.DOTALL)
_BLOCK_BREAK_TAG_RE = re.compile(r'</?(?:br|p|div|li|tr|h[1-6])\b[^>]*>', re.IGNORECASE)
_ANY_HTML_TAG_RE = re.compile(r'</?[a-zA-Z!][^>]*>')


def nfc_str(value: Any) -> str:
    """Normalize string value to Unicode NFC and strip surrounding whitespace."""
    if value is None:
        return ''
    return unicodedata.normalize('NFC', str(value)).strip()


_nfc_str = nfc_str


def remove_accents(input_str: str) -> str:
    """Strip Vietnamese diacritics via NFKD decomposition and map đ/Đ to d/D."""
    if not input_str:
        return ''
    nfkd_form = unicodedata.normalize('NFKD', str(input_str))
    res = ''.join(c for c in nfkd_form if not unicodedata.combining(c))
    return res.replace('đ', 'd').replace('Đ', 'D')


def normalize_intent_query(query_str: str) -> str:
    """Normalize query text: strip accents using NFKD, lowercase, collapse whitespace."""
    if not query_str:
        return ''
    return ' '.join(remove_accents(str(query_str)).lower().split())


def clean_html_text(raw: Any) -> str:
    """
    Strip HTML tags and dangerous script/style blocks safely while preserving
    human-readable line breaks and normalizing Vietnamese Unicode to NFC.
    Idempotent on already-cleaned plain text.
    """
    if raw is None:
        return ''
    text = str(raw)
    if not text.strip():
        return ''

    for _ in range(2):
        unescaped = html.unescape(text)
        if unescaped == text:
            break
        text = unescaped

    text = _SCRIPT_STYLE_RE.sub('', text)
    text = _HTML_COMMENT_RE.sub('', text)
    text = _BLOCK_BREAK_TAG_RE.sub('\n', text)
    text = _ANY_HTML_TAG_RE.sub('', text)

    text = text.replace('\r\n', '\n').replace('\r', '\n').replace('\xa0', ' ')
    lines = [re.sub(r'[ \t]+', ' ', ln).strip() for ln in text.split('\n')]

    cleaned: list[str] = []
    prev_blank = False
    for ln in lines:
        if not ln:
            if cleaned and not prev_blank:
                cleaned.append('')
                prev_blank = True
        else:
            cleaned.append(ln)
            prev_blank = False

    while cleaned and not cleaned[-1]:
        cleaned.pop()

    return nfc_str('\n'.join(cleaned))


def extract_csv_text(raw_val: Any, default: str = '') -> str:
    """Convert raw string or list of dicts/strings into deduplicated NFC comma-separated text."""
    if not raw_val:
        return nfc_str(default)
    if isinstance(raw_val, list):
        parts: list[str] = []
        for entry in raw_val:
            if isinstance(entry, dict):
                txt = nfc_str(entry.get('name') or '')
            else:
                txt = nfc_str(entry or '')
            if txt and txt not in parts:
                parts.append(txt)
        return ', '.join(parts) if parts else nfc_str(default)
    return nfc_str(raw_val) or nfc_str(default)


__all__ = [
    '_nfc_str',
    'clean_html_text',
    'extract_csv_text',
    'nfc_str',
    'normalize_intent_query',
    'remove_accents',
]
