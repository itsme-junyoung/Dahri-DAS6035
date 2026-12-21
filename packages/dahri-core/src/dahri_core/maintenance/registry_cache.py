"""Local evidence for public registry responses. Unknown formats stay on disk."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import stat
import time
import zlib
from typing import BinaryIO


def _object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def _json(data: bytes) -> dict[str, object]:
    try:
        result = json.loads(data.decode(), object_pairs_hook=_object)
    except RecursionError as exc:
        raise ValueError from exc
    if not isinstance(result, dict):
        raise ValueError
    return result


def _headers(stream: BinaryIO) -> dict[str, str]:
    """Only the flat MessagePack string maps written by CacheControl v4."""

    def number(width: int = 1) -> int:
        data = stream.read(width)
        if len(data) != width:
            raise ValueError
        return int.from_bytes(data)

    def string() -> str:
        marker = number()
        if 0xA0 <= marker <= 0xBF:
            length = marker - 0xA0
        elif marker in (0xD9, 0xDA):
            length = number(1 if marker == 0xD9 else 2)
        else:
            raise ValueError
        data = stream.read(length)
        if len(data) != length:
            raise ValueError
        return data.decode()

    marker = number()
    if 0x80 <= marker <= 0x8F:
        count = marker - 0x80
    elif marker == 0xDE:
        count = number(2)
    else:
        raise ValueError
    if count > 128:
        raise ValueError
    headers: dict[str, str] = {}
    for _ in range(count):
        key = string().lower()
        if key in headers:
            raise ValueError
        headers[key] = string()
    return headers


def public_pypi(key: str, metadata: bytes, body: bytes) -> bool:
    # A separate body and a successful HTTP/1.1 response in the v4 serializer.
    prefix = b"cc=4,\x82\xa8response\x86\xa4body\xc4\x00\xa7headers"
    suffix = b"\xa6status\xcc\xc8\xa7version\x0b\xa6reason\xa2OK\xaedecode_content\xc2\xa4vary"
    stream = io.BytesIO(metadata)
    if stream.read(len(prefix)) != prefix:
        return False
    headers = _headers(stream)
    if (
        stream.read(len(suffix)) != suffix
        or _headers(stream).keys() - {"accept", "accept-encoding"}
        or stream.read(1)
        or headers.get("content-type", "").split(";")[0] != "application/vnd.pypi.simple.v1+json"
        or headers.get("content-length", str(len(body))) != str(len(body))
        or headers.keys() & {"location", "set-cookie", "authorization", "cookie"}
        or re.search(r"private|no-store", headers.get("cache-control", ""), re.I)
    ):
        return False
    if headers.get("content-encoding") == "gzip":
        decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
        try:
            body = decoder.decompress(body, 4 * 1024**2)
        except zlib.error:
            return False
        if not decoder.eof or decoder.unused_data:
            return False
    elif "content-encoding" in headers:
        return False
    listing = _json(body)
    name, meta, files = listing.get("name"), listing.get("meta"), listing.get("files")
    if (
        not isinstance(name, str)
        or not re.fullmatch(r"[a-zA-Z0-9](?:[-._a-zA-Z0-9]*[a-zA-Z0-9])?", name)
        or not isinstance(meta, dict)
        or not isinstance(meta.get("api-version"), str)
        or not re.fullmatch(r"1\.[0-9]+", meta["api-version"])
        or not isinstance(files, list)
        or not files
    ):
        return False
    normalized = re.sub("[-_.]+", "-", name).lower()
    url = f"https://pypi.org/simple/{normalized}/"
    return hashlib.sha224(url.encode()).hexdigest() == key and all(
        isinstance(item, dict)
        and isinstance(item.get("filename"), str)
        and isinstance(item.get("url"), str)
        and re.fullmatch(
            r"https://files\.pythonhosted\.org/packages/(?:[0-9a-f]{2}/){2}[0-9a-f]{60}/[a-zA-Z0-9_.+-]+",
            item["url"],
        )
        and item["url"].rsplit("/", 1)[1] == item["filename"]
        and isinstance(item.get("hashes"), dict)
        and isinstance(item["hashes"].get("sha256"), str)
        and re.fullmatch("[a-f0-9]{64}", item["hashes"]["sha256"])
        for item in files
    )


class NpmStore:
    """The command clears the entire store, including otherwise unreachable blobs."""

    def __init__(self) -> None:
        self._references: set[tuple[str, int]] = set()
        self._contents: set[tuple[str, int]] = set()

    def _index(self, record: bytes, bucket: str) -> None:
        checksum, _, data = record.partition(b"\t")
        if checksum != hashlib.sha1(data).hexdigest().encode():
            raise ValueError
        entry = _json(data)
        metadata = entry.get("metadata")
        if not isinstance(metadata, dict):
            raise ValueError
        url = metadata.get("url")
        if not isinstance(url, str):
            raise ValueError
        key = f"make-fetch-happen:request-cache:{url}"
        request, response = metadata.get("reqHeaders"), metadata.get("resHeaders")
        integrity, size = entry.get("integrity"), entry.get("size")
        # Scoped packages on the official host may still be private.
        if (
            not re.fullmatch(
                r"https://registry\.npmjs\.org/([a-z0-9][a-z0-9._-]*)(?:/-/\1-[0-9][a-zA-Z0-9.+_-]*\.tgz)?",
                url,
            )
            or entry.get("key") != key
            or hashlib.sha256(key.encode()).hexdigest() != bucket
            or metadata.get("status", 200) != 200
            or not isinstance(request, dict)
            or request.keys()
            - {"accept", "accept-encoding", "accept-language", "accept-charset", "cache-control"}
            or not isinstance(response, dict)
            or any(name != name.lower() for name in response)
            or response.keys() & {"location", "set-cookie", "authorization", "cookie"}
            or not isinstance(response.get("cache-control"), str)
            or not re.fullmatch(
                r"public(?:,\s*(?:max-age=[0-9]+|immutable))*",
                response["cache-control"],
                re.I,
            )
            or not isinstance(integrity, str)
            or not re.fullmatch("sha512-[A-Za-z0-9+/]{86}==", integrity)
            or type(size) is not int
            or size <= 0
        ):
            raise ValueError
        self._references.add((base64.b64decode(integrity[7:], validate=True).hex(), size))

    def inspect(self, fd: int, path: str, info: os.stat_result, deadline: float) -> None:
        if stat.S_ISDIR(info.st_mode):
            if not re.fullmatch(
                r"tmp|content-v2|(?:content-v2/sha512|index-v5)(?:/[a-f0-9]{2}){0,2}", path
            ):
                raise ValueError
            return
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not info.st_size:
            raise ValueError
        name = path.rsplit("/", 1)[-1]
        handle = os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=fd)
        with os.fdopen(handle, "rb") as stream:
            if not os.path.samestat(info, os.fstat(handle)):
                raise ValueError
            if path == "_lastverified":
                if not re.fullmatch(rb"[0-9]{13}", stream.read(14)):
                    raise ValueError
            elif re.fullmatch(r"index-v5/(?:[0-9a-f]{2}/){2}[0-9a-f]{60}", path):
                data = stream.read(1024**2 + 1)
                if len(data) > 1024**2 or not data.startswith(b"\n"):
                    raise ValueError
                bucket = "".join(path.split("/")[1:])
                for record in data[1:].split(b"\n"):
                    self._index(record, bucket)
            elif re.fullmatch(r"content-v2/sha512/(?:[0-9a-f]{2}/){2}[0-9a-f]{124}", path):
                expected = "".join(path.split("/")[2:])
                if (expected, info.st_size) not in self._references:
                    raise ValueError
                digest = hashlib.sha512()
                while chunk := stream.read(1024**2):
                    if time.monotonic() >= deadline:
                        raise TimeoutError
                    digest.update(chunk)
                if digest.hexdigest() != expected:
                    raise ValueError
                self._contents.add((expected, info.st_size))
            else:
                raise ValueError

    def verified(self) -> bool:
        return bool(self._contents) and self._contents == self._references
