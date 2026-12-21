"""The HTTP 206 subset of Chromium net/disk_cache/simple, v5 + sparse v9.

Use simple_entry_format.h and SimpleSynchronousEntry::ScanSparseFile for the
layout. Reject unchecksummed, overlapping and truncated ranges. Never retain
keys, response headers or content after validating the current pair.
"""

from __future__ import annotations

import hashlib
import os
import re
import struct
import time
import zlib

_HEADER = struct.Struct("<QIIII")
_RANGE = struct.Struct("<QQQII")
_INITIAL = 0xFCFB6D1BA7725C30
_FINAL = 0xF4FA6F45970D41D8
_RANGE_MAGIC = 0xEB97BF016553676B


def _response(dense: bytes) -> tuple[bytes, int, int, int, int]:
    """Accept a committed stream 0, empty stream 1 and no additional stream 2."""
    if len(dense) < 104:
        raise ValueError
    magic, version, length, _, pad = _HEADER.unpack_from(dense)
    if (magic, version, pad) != (_INITIAL, 5, 0) or not 0 < length <= 65536:
        raise ValueError
    key = dense[24 : 24 + length]
    if dense[24 + length : 48 + length] != _HEADER.pack(_FINAL, 1, 0, 0, 0):
        raise ValueError
    metadata = dense[48 + length : -56]
    if not metadata or dense[-56:-24] != hashlib.sha256(key).digest():
        raise ValueError
    if dense[-24:] != _HEADER.pack(_FINAL, 3, zlib.crc32(metadata), len(metadata), 0):
        raise ValueError
    # The response info Pickle embeds NUL-separated HTTP headers. Its length
    # and Content-Range bound the offsets of *all* subsequent partial requests.
    if len(metadata) < 4 or int.from_bytes(metadata[:4], "little") != len(metadata) - 4:
        raise ValueError
    status = re.search(rb"HTTP/\d\.\d 206 [^\0]{0,256}\0", metadata)
    if not status:
        raise ValueError
    headers, end, _ = metadata[status.end() :].partition(b"\0\0")
    ranges = [
        header for header in headers.lower().split(b"\0") if header.startswith(b"content-range:")
    ]
    if not end or len(ranges) != 1:
        raise ValueError
    match = re.fullmatch(rb"content-range: *bytes (\d{1,19})-(\d{1,19})/(\d{1,19})", ranges[0])
    if not match:
        raise ValueError
    first, last, total = map(int, match.groups())
    if not first <= last < total < 2**63:
        raise ValueError
    return key, len(metadata), first, last, total


def validate(dense: bytes, handle: int, size: int, deadline: float) -> int:
    """Verify the companion of an already key-checked _0 and return its index charge."""
    key, metadata_bytes, first, last, total = _response(dense)
    offset = _HEADER.size + len(key)
    # Both headers contain the same PersistentHash and key. Only the versions
    # differ. The dense entry's key also matched the filename and SHA-256.
    expected = dense[:8] + struct.pack("<I", 9) + dense[12:offset]
    if os.pread(handle, offset, 0) != expected:
        raise ValueError

    spans: list[tuple[int, int]] = []
    payload = 0
    while offset < size:
        raw = os.pread(handle, _RANGE.size, offset)
        if len(raw) != _RANGE.size:
            raise ValueError
        magic, start, length, crc, pad = _RANGE.unpack(raw)
        offset += _RANGE.size
        if (
            magic != _RANGE_MAGIC
            or pad
            or not crc
            or not length
            or start + length > total
            or offset + length > size
        ):
            raise ValueError
        if len(spans) >= 65536:
            raise TimeoutError
        spans.append((start, start + length))
        payload += length
        end = offset + length
        actual = 0
        while offset < end:
            if time.monotonic() >= deadline:
                raise TimeoutError
            data = os.pread(handle, min(256 * 1024, end - offset), offset)
            if not data:
                raise ValueError
            actual = zlib.crc32(data, actual)
            offset += len(data)
        if crc != actual:
            raise ValueError
    # Require the original 206 range to be covered, even when Chrome split it
    # across several adjacent disk records. A missing fragment is ambiguous.
    covered = first
    previous = 0
    for start, stop in sorted(spans):
        if start < previous:
            raise ValueError
        previous = stop
        if start <= covered < stop:
            covered = stop
    if covered <= last:
        raise ValueError

    # SimpleEntryImpl::GetDiskUsage counts three logical streams, including
    # the two empty ones, plus sparse payload. EntryMetadata rounds up to 256.
    charge = 3 * (48 + len(key)) + metadata_bytes + payload
    return (charge + 255) & ~255
