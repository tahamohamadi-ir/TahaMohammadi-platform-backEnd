"""Pure-Python avatar validation & metadata stripping (ADR-0013)."""

from __future__ import annotations

import struct

from django.core.files.base import ContentFile

from apps.media.models import Media
from apps.media.sniff import sniff_mime

MAX_AVATAR_BYTES = 2 * 1024 * 1024
ALLOWED_AVATAR_MIMES = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}

_PNG_SIG = b"\x89PNG\r\n\x1a\n"
_PNG_KEEP_CHUNKS = {b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"gAMA", b"sRGB", b"cHRM"}


class InvalidAvatarError(Exception):
    """Raised when uploaded bytes are oversized, wrong format, or malformed."""


def _strip_jpeg_metadata(data: bytes) -> bytes:
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        raise InvalidAvatarError("Malformed JPEG image.")
    out = bytearray(b"\xff\xd8")
    pos = 2
    n = len(data)
    while pos < n:
        if data[pos] != 0xFF:
            raise InvalidAvatarError("Malformed JPEG marker.")
        while pos < n and data[pos] == 0xFF:
            pos += 1
        if pos >= n:
            break
        marker = data[pos]
        pos += 1
        if marker == 0xD9:  # EOI
            out.extend((0xFF, 0xD9))
            break
        if marker == 0x00 or (0xD0 <= marker <= 0xD7):
            out.extend((0xFF, marker))
            continue
        if marker == 0xDA:  # SOS -> copy rest of entropy stream to end
            out.extend((0xFF, marker))
            out.extend(data[pos:])
            return bytes(out)
        if pos + 2 > n:
            raise InvalidAvatarError("Truncated JPEG segment.")
        seg_len = struct.unpack(">H", data[pos : pos + 2])[0]
        if seg_len < 2 or pos + seg_len > n:
            raise InvalidAvatarError("Invalid JPEG segment length.")
        # Drop APP1..APP15 (EXIF/XMP/ICC) and COM (0xFE)
        if (0xE1 <= marker <= 0xEF) or marker == 0xFE:
            pos += seg_len
            continue
        out.extend((0xFF, marker))
        out.extend(data[pos : pos + seg_len])
        pos += seg_len
    return bytes(out)


def _strip_png_metadata(data: bytes) -> bytes:
    if len(data) < 24 or data[:8] != _PNG_SIG:
        raise InvalidAvatarError("Malformed PNG image.")
    out = bytearray(_PNG_SIG)
    pos = 8
    n = len(data)
    saw_ihdr = False
    saw_iend = False
    while pos + 12 <= n:
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        chunk_type = data[pos + 4 : pos + 8]
        end = pos + 12 + length
        if end > n:
            raise InvalidAvatarError("Truncated PNG chunk.")
        if chunk_type == b"IHDR":
            saw_ihdr = True
        if chunk_type in _PNG_KEEP_CHUNKS:
            out.extend(data[pos:end])
        if chunk_type == b"IEND":
            saw_iend = True
            break
        pos = end
    if not saw_ihdr or not saw_iend:
        raise InvalidAvatarError("Incomplete PNG image.")
    return bytes(out)


def _strip_webp_metadata(data: bytes) -> bytes:
    if len(data) < 20 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise InvalidAvatarError("Malformed WebP image.")
    chunks: list[bytes] = []
    pos = 12
    n = len(data)
    while pos + 8 <= n:
        fourcc = data[pos : pos + 4]
        size = struct.unpack("<I", data[pos + 4 : pos + 8])[0]
        padded = size + (size & 1)
        end = pos + 8 + padded
        if end > n:
            raise InvalidAvatarError("Truncated WebP chunk.")
        if fourcc not in (b"EXIF", b"XMP "):
            chunks.append(data[pos:end])
        pos = end
    if not chunks:
        raise InvalidAvatarError("Empty WebP image.")
    payload = b"".join(chunks)
    riff_size = struct.pack("<I", 4 + len(payload))
    return b"RIFF" + riff_size + b"WEBP" + payload


def sanitize_avatar_bytes(raw: bytes) -> tuple[bytes, str, str]:
    """Validate magic bytes & size, strip metadata, and return ``(clean_bytes, mime, ext)``."""
    if not raw or len(raw) > MAX_AVATAR_BYTES:
        raise InvalidAvatarError("Avatar must be non-empty and at most 2 MB.")
    mime = sniff_mime(raw)
    if mime not in ALLOWED_AVATAR_MIMES:
        raise InvalidAvatarError("Avatar must be JPEG, PNG, or WebP.")
    if mime == "image/jpeg":
        clean = _strip_jpeg_metadata(raw)
    elif mime == "image/png":
        clean = _strip_png_metadata(raw)
    else:
        clean = _strip_webp_metadata(raw)
    return clean, mime, ALLOWED_AVATAR_MIMES[mime]


def save_member_avatar(account, raw_bytes: bytes) -> Media:
    """Persist a sanitized avatar as an active ``Media`` row and attach it."""
    clean, mime, ext = sanitize_avatar_bytes(raw_bytes)
    old = account.avatar
    media = Media(
        title=f"avatar-{account.pk}",
        alt_text=account.display_name or f"Member {account.pk}",
        mime=mime,
        is_active=True,
    )
    media.file.save(f"avatar-{account.pk}{ext}", ContentFile(clean), save=True)
    account.avatar = media
    account.save(update_fields=["avatar", "updated_at"])
    if old is not None and old.pk != media.pk and old.title == f"avatar-{account.pk}":
        old.is_active = False
        old.save(update_fields=["is_active", "updated_at"])
    return media
