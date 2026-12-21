"""The HTTP 206 subset of Chromium net/disk_cache/simple, v5 + sparse v9.

Use simple_entry_format.h and SimpleSynchronousEntry::ScanSparseFile for the
layout. Reject unchecksummed, overlapping and truncated ranges. Never retain
keys, response headers or content after validating the current pair.
"""

from __future__ import annotations

import hashlib
import ipaddress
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


def _persistent_hash(key: bytes) -> int:
    """Chromium base::PersistentHash (Paul Hsieh's SuperFastHash) for ASCII cache keys."""
    if not key.isascii():
        raise ValueError
    mask = 0xFFFFFFFF
    value = len(key)
    boundary = len(key) & ~3
    for low, high in struct.iter_unpack("<HH", key[:boundary]):
        value += low
        value = (value ^ (value << 16) ^ (high << 11)) & mask
        value = (value + (value >> 11)) & mask

    tail = key[boundary:]
    if tail:
        value += int.from_bytes(tail[:2], "little")
        left, right = ((10, 1), (11, 17), (16, 11))[len(tail) - 1]
        value = (value ^ (value << left)) & mask
        if len(tail) == 3:
            value ^= tail[2] << 18
        value = (value + (value >> right)) & mask

    for left, right in ((3, 5), (4, 17), (25, 6)):
        value = (value ^ (value << left)) & mask
        value = (value + (value >> right)) & mask
    return value


def _field(data: bytes, at: int) -> tuple[bytes, int]:
    """A bounded Pickle byte string, including its four-byte length and alignment."""
    if at + 4 > len(data):
        raise ValueError
    end = at + 4 + struct.unpack_from("<I", data, at)[0]
    aligned = (end + 3) & ~3
    if aligned > len(data) or any(data[end:aligned]):
        raise ValueError
    return data[at + 4 : end], aligned


def _headers(metadata: bytes) -> list[bytes]:
    # HttpResponseInfo::MakePickle, version 3. Only the layout verified on
    # both isolated apps: HTTP/1.1, original response time and a direct proxy
    # chain. Other flags change the field layout and must fail closed.
    if len(metadata) < 40:
        raise ValueError
    length, flags, extra, request, response, original = struct.unpack_from("<IIIqqq", metadata)
    if (length, flags, extra) != (len(metadata) - 4, 0x80040003, 6):
        raise ValueError
    if min(request, response, original) <= 0:
        raise ValueError
    raw, cursor = _field(metadata, 36)
    host, cursor = _field(metadata, cursor)
    if len(host) > 45 or len(metadata) - cursor != 16:
        raise ValueError
    ipaddress.ip_address(host.decode("ascii"))
    port, padding, connection, chain_id, proxies = struct.unpack_from("<HHiii", metadata, cursor)
    if not port or (padding, connection, chain_id, proxies) != (0, 1, -1, 0):
        raise ValueError
    if not raw.endswith(b"\0\0") or b"\r" in raw or b"\n" in raw:
        raise ValueError
    status, *headers = raw[:-2].split(b"\0")
    if not re.fullmatch(rb"HTTP/1\.1 206 [^\0]{0,256}", status):
        raise ValueError
    if any(not h.partition(b":")[0] or b":" not in h for h in headers):
        raise ValueError
    return [header.lower() for header in headers]


def requires_sparse(dense: bytes) -> bool:
    """An empty-body 206 without its sparse companion is never a complete store."""
    if len(dense) < 72:
        return False
    start = 48 + struct.unpack_from("<I", dense, 12)[0]
    # This is a deny-only check. Even an unsupported Pickle or damaged
    # response containing a partial status must not authorize an orphan.
    return re.search(rb"HTTP/[0-9.]+ 206\b", dense[start:-24]) is not None


def _response(dense: bytes) -> tuple[bytes, int, int, int, int]:
    """Accept a committed stream 0, empty stream 1 and no additional stream 2."""
    if len(dense) < 104:
        raise ValueError
    magic, version, length, key_hash, pad = _HEADER.unpack_from(dense)
    if (magic, version, pad) != (_INITIAL, 5, 0) or not 0 < length <= 65536:
        raise ValueError
    key = dense[24 : 24 + length]
    if _persistent_hash(key) != key_hash:
        raise ValueError
    if dense[24 + length : 48 + length] != _HEADER.pack(_FINAL, 1, 0, 0, 0):
        raise ValueError
    metadata = dense[48 + length : -56]
    if not metadata or dense[-56:-24] != hashlib.sha256(key).digest():
        raise ValueError
    if dense[-24:] != _HEADER.pack(_FINAL, 3, zlib.crc32(metadata), len(metadata), 0):
        raise ValueError
    headers = _headers(metadata)
    ranges = [h for h in headers if h.startswith(b"content-range:")]
    if len(ranges) != 1:
        raise ValueError
    match = re.fullmatch(rb"content-range: *bytes (\d{1,19})-(\d{1,19})/(\d{1,19})", ranges[0])
    if not match:
        raise ValueError
    first, last, total = map(int, match.groups())
    if not first <= last < total < 2**63:
        raise ValueError
    lengths = [h for h in headers if h.startswith(b"content-length:")]
    if lengths != [b"content-length: " + str(total).encode()]:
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
