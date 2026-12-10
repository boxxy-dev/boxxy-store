"""Pure-stdlib magic-byte and image dimension reader (PNG, WebP, JPEG)."""

from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ImageInfo:
    fmt: str  # "png", "webp", or "jpeg"
    width: int
    height: int
    size_bytes: int


def inspect_image(path: Path) -> ImageInfo:
    """Detect image format from magic bytes and parse width/height from headers."""
    data = path.read_bytes()
    size_bytes = len(data)
    if size_bytes < 12:
        raise ValueError("file is too small to be a valid image")

    # PNG: 8-byte signature + IHDR chunk (width, height at bytes 16..24)
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        if size_bytes < 24 or data[12:16] != b"IHDR":
            raise ValueError("corrupted PNG header (missing IHDR)")
        width, height = struct.unpack(">II", data[16:24])
        return ImageInfo("png", width, height, size_bytes)

    # WebP: RIFF....WEBP followed by VP8 , VP8L, or VP8X chunk
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        width, height = _parse_webp_dimensions(data)
        return ImageInfo("webp", width, height, size_bytes)

    # JPEG: SOI marker 0xFFD8
    if data[:2] == b"\xff\xd8":
        width, height = _parse_jpeg_dimensions(data)
        return ImageInfo("jpeg", width, height, size_bytes)

    raise ValueError("unsupported or unrecognized image format (expected PNG, WebP, or JPEG)")


def _parse_webp_dimensions(data: bytes) -> tuple[int, int]:
    if len(data) < 30:
        raise ValueError("truncated WebP header")
    chunk_fourcc = data[12:16]

    if chunk_fourcc == b"VP8X":
        # Extended WebP: 24-bit little-endian (width - 1) at bytes 24..27, (height - 1) at 27..30
        width = 1 + int.from_bytes(data[24:27], "little")
        height = 1 + int.from_bytes(data[27:30], "little")
        return width, height

    if chunk_fourcc == b"VP8L":
        # Lossless WebP: signature byte 0x2F at offset 20, followed by 14-bit w-1 and 14-bit h-1
        if data[20] != 0x2F:
            raise ValueError("invalid VP8L signature byte")
        bits = struct.unpack("<I", data[21:25])[0]
        width = (bits & 0x3FFF) + 1
        height = ((bits >> 14) & 0x3FFF) + 1
        return width, height

    if chunk_fourcc == b"VP8 ":
        # Lossy WebP: start code 0x9D 0x01 0x2A at offset 23..26, then 16-bit LE width & height
        if data[23:26] != b"\x9d\x01\x2a":
            raise ValueError("invalid VP8 frame start code")
        raw_w, raw_h = struct.unpack("<HH", data[26:30])
        return raw_w & 0x3FFF, raw_h & 0x3FFF

    raise ValueError(f"unsupported WebP chunk type: {chunk_fourcc!r}")


def _parse_jpeg_dimensions(data: bytes) -> tuple[int, int]:
    i = 2
    n = len(data)
    sof_markers = {
        0xC0, 0xC1, 0xC2, 0xC3,
        0xC5, 0xC6, 0xC7,
        0xC9, 0xCA, 0xCB,
        0xCD, 0xCE, 0xCF,
    }
    while i + 1 < n:
        if data[i] != 0xFF:
            raise ValueError("corrupted JPEG marker stream")
        while i < n and data[i] == 0xFF:
            i += 1
        if i >= n:
            break
        marker = data[i]
        i += 1
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
            continue
        if i + 2 > n:
            break
        seg_len = struct.unpack(">H", data[i : i + 2])[0]
        if seg_len < 2 or i + seg_len > n:
            raise ValueError("truncated JPEG segment")
        if marker in sof_markers:
            if seg_len < 7:
                raise ValueError("truncated JPEG SOF segment")
            height, width = struct.unpack(">HH", data[i + 3 : i + 7])
            return width, height
        i += seg_len
    raise ValueError("JPEG missing Start-Of-Frame dimensions")
