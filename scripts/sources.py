"""Discover pinned Apple Silicon releases without mounting or running installers."""

import email.utils
import hashlib
import http.client
from html.parser import HTMLParser
import json
import re
import ssl
import struct
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from typing import BinaryIO, Optional


# Preserve upstream release URLs. CDN redirects can expire in minutes.
_RELEASES = {
    "bili23-downloader": (
        "ScottSloan/Bili23-Downloader", "Bili23-Downloader_{version}_macos_aarch64.dmg"
    ),
    "fladder": ("DonutWare/Fladder", "Fladder-macOS-{version}.dmg"),
    "manggo": ("Pylogmon/Manggo", "manggo-{version}-arm64.dmg"),
}
_STACHER_API = "https://api.stacher.io/api"
_STACHER_CDN = "https://s7-releases.stacher-cloud.com/s7-releases"
_MULTILOGIN = "https://cdn-mlx-prod.multiloginapp.com/desktop/latest/desktop-multilogin-arm64.pkg"
_PACKAGE_ID = "yt.desktop-mlx.desktop.pkg"
_META_LIMIT = 8 * 1024 * 1024
_PKG_LIMIT = 1024 ** 3
_XAR_HEADER = struct.Struct(">4sHHQQI")


def validate_version(version: str) -> str:
    if not isinstance(version, str) or len(version) > 128 or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)+", version):
        raise ValueError(f"Expected a dotted numeric version, got {version!r}")
    return version


def validate_sha256(sha: str) -> str:
    if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", sha):
        raise ValueError("Expected a 64-character SHA-256 digest")
    return sha.lower()


def stable_url(token: str, version: str) -> str:
    validate_version(version)
    if token == "multilogin":
        return _MULTILOGIN
    if token == "stacher7":
        return f"{_STACHER_CDN}/Stacher_Setup_{version}_arm64.dmg"
    if token not in _RELEASES:
        raise ValueError(f"Unknown cask: {token}")
    repo, template = _RELEASES[token]
    host, tag = ("gitcode.com", version) if token == "manggo" else ("github.com", f"v{version}")
    return f"https://{host}/{repo}/releases/download/{tag}/{template.format(version=version)}"


def _https(url):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username is not None:
        raise ValueError("Expected an HTTPS URL without credentials")


class _Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _https(newurl)
        # Stacher's first Location is the release URL. Avoid turning HEAD into a DMG GET.
        if req.get_method() == "HEAD":
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _request(url, method="GET"):
    _https(url)
    request = urllib.request.Request(url, method=method, headers={"User-Agent": "homebrew-tap-updater"})
    try:
        response = urllib.request.build_opener(_Redirects).open(request, timeout=90)
    except urllib.error.HTTPError as error:
        if method == "HEAD" and error.code in (301, 302, 303, 307, 308):
            return error
        raise
    if response.status != 200:
        response.close()
        raise ValueError(f"Unexpected HTTP {response.status} from {url}")
    return response


def _json(url):
    with _request(url) as response:
        raw = response.read(_META_LIMIT + 1)
    if len(raw) > _META_LIMIT:
        raise ValueError(f"Metadata exceeds size limit at {url}")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError(f"Expected a JSON object from {url}")
    return data


def _release(token):
    repo, _ = _RELEASES[token]
    gitcode = token == "manggo"
    api = "https://api.gitcode.com/api/v5" if gitcode else "https://api.github.com"
    # GitCode distinguishes "latest" from the last edited release ("updated").
    query = "?type=latest" if gitcode else ""
    release = _json(f"{api}/repos/{repo}/releases/latest{query}")
    if release.get("prerelease") is not False or release.get("draft", not gitcode) is not False:
        raise ValueError(f"{repo}: expected a published stable release")
    if gitcode and release.get("release_status") != "latest":
        raise ValueError(f"{repo}: GitCode release is not latest")
    tag = release.get("tag_name")
    if not isinstance(tag, str) or (not gitcode and not tag.startswith("v")):
        raise ValueError(f"{repo}: unexpected release tag {tag!r}")
    version = validate_version(tag if gitcode else tag[1:])
    url = stable_url(token, version)
    filename = url.rsplit("/", 1)[1]
    assets = release.get("assets")
    if not isinstance(assets, list) or not all(isinstance(a, dict) for a in assets):
        raise ValueError(f"{repo}: invalid release assets")
    matches = [a for a in assets if a.get("name") == filename]
    if len(matches) != 1:
        raise ValueError(f"{repo}: expected exactly one {filename}, found {len(matches)}")
    asset = matches[0]
    if gitcode and asset.get("type") != "attach":
        raise ValueError(f"{repo}: {filename} is not a release attachment")
    if asset.get("browser_download_url") != url:
        raise ValueError(f"{repo}: unexpected URL for {filename}")
    digest = asset.get("digest")
    if not isinstance(digest, str) or not digest.startswith("sha256:"):
        raise ValueError(f"{repo}: missing upstream SHA-256 for {filename}")
    return {"version": version, "sha256": validate_sha256(digest[7:]), "url": url}


def _stacher():
    with _request(f"{_STACHER_API}/update/mac/arm64/latest", "HEAD") as response:
        url = response.headers.get("Location", "")
    filename = url.rsplit("/", 1)[-1]
    match = re.fullmatch(r"Stacher_Setup_([0-9.]+)_arm64\.dmg", filename)
    if not match or url != stable_url("stacher7", match[1]):
        raise ValueError("Stacher: expected the official versioned arm64 DMG redirect")
    checksum = _json(f"{_STACHER_API}/checksum/{filename}/SHA-256")
    if checksum.get("filename") != filename or checksum.get("algorithm") != "SHA-256":
        raise ValueError("Stacher: checksum filename or algorithm does not match")
    return {"version": match[1], "sha256": validate_sha256(checksum.get("checksumValue")), "url": url}


class _ManggoDownloads(HTMLParser):
    """Use only complete ARM64 GitCode links listed by the vendor."""
    def __init__(self):
        super().__init__()
        self.versions = set()

    def handle_starttag(self, tag, attrs):
        if tag != "a":
            return
        url = dict(attrs).get("href") or ""
        match = re.search(r"/manggo-([0-9.]+)-arm64\.dmg$", url)
        if match and url == stable_url("manggo", match[1]):
            self.versions.add(match[1])


def _manggo(current_version):
    # The public GitCode API has a shared hourly quota. Reserve it for new releases.
    with _request("https://manggo.pylogmon.cn/download") as response:
        html = response.read(_META_LIMIT + 1)
    if len(html) > _META_LIMIT:
        raise ValueError("Manggo download page exceeds size limit")
    page = _ManggoDownloads()
    page.feed(html.decode("utf-8"))
    page.close()
    if len(page.versions) != 1:
        raise ValueError("Expected one official Manggo ARM64 download")
    version, = page.versions
    if version != current_version:
        release = _release("manggo")
        if release["version"] != version:
            raise ValueError("Manggo website and latest GitCode release disagree")
        return release

    url = stable_url("manggo", version)
    digest = hashlib.sha256()
    size = 0
    with _request(url) as response:
        while chunk := response.read(1024 * 1024):
            size += len(chunk)
            if size > _PKG_LIMIT:
                raise ValueError("Manggo download exceeds 1 GiB")
            digest.update(chunk)
    # The caller compares this with the already verified upstream digest.
    return {"version": version, "sha256": digest.hexdigest(), "url": url}


def _xml(raw, compressed, size):
    # Bound both the compressed input and inflated metadata before parsing untrusted XML.
    if not 0 < size <= _META_LIMIT:
        raise ValueError("Unexpected XAR metadata size")
    if compressed:
        stream = zlib.decompressobj(zlib.MAX_WBITS | 32)  # XAR uses zlib or gzip framing.
        try:
            raw = stream.decompress(raw, size + 1)
        except zlib.error as error:
            raise ValueError("Invalid compressed XAR metadata") from error
        if not stream.eof or stream.unused_data:
            raise ValueError("Truncated or oversized XAR metadata")
    if len(raw) != size or b"<!DOCTYPE" in raw:
        raise ValueError("Unexpected XAR XML size or document type")
    try:
        return ET.fromstring(raw.decode("utf-8"))
    except ET.ParseError as error:
        raise ValueError("Invalid XAR XML") from error


def _number(data, key):
    value = data.findtext(key, "")
    if not re.fullmatch(r"[0-9]{1,20}", value):
        raise ValueError(f"Invalid XAR {key}")
    return int(value)


def _package_version(package: BinaryIO) -> str:
    """Read PackageInfo directly from the XAR heap. Never extract paths or run scripts."""
    end = package.seek(0, 2)
    package.seek(0)
    if end < _XAR_HEADER.size:
        raise ValueError("Truncated XAR header")
    magic, header, fmt, length, size, _ = _XAR_HEADER.unpack(package.read(_XAR_HEADER.size))
    heap = header + length
    if (magic != b"xar!" or fmt != 1 or header < _XAR_HEADER.size
            or not 0 < length <= _META_LIMIT or heap >= end):
        raise ValueError("Invalid XAR header")
    package.seek(header)
    root = _xml(package.read(length), True, size)
    if root.tag != "xar" or len(root.findall("toc")) != 1:
        raise ValueError("Invalid XAR table of contents")
    files = root.findall("./toc//file")
    matches = [item for item in files if item.findtext("name") == "PackageInfo"]
    if len(matches) != 1 or matches[0].findtext("type") != "file":
        raise ValueError("Expected exactly one PackageInfo file in the PKG")
    data = matches[0].find("data")
    if data is None:
        raise ValueError("Missing PackageInfo data")
    offset = heap + _number(data, "offset")
    length = _number(data, "length")
    if not 0 < length <= _META_LIMIT or offset + length > end:
        raise ValueError("Invalid PackageInfo bounds")
    encoding = data.find("encoding")
    style = encoding.get("style") if encoding is not None else "application/octet-stream"
    if style not in ("application/octet-stream", "application/x-gzip"):
        raise ValueError(f"Unsupported PackageInfo compression: {style}")
    package.seek(offset)
    info = _xml(package.read(length), style == "application/x-gzip", _number(data, "size"))
    if info.tag != "pkg-info" or info.get("identifier") != _PACKAGE_ID:
        raise ValueError("Unexpected Multilogin package identifier")
    return validate_version(info.get("version"))


def _multilogin(current_sha256):
    # The /latest URL is mutable. Neither headers nor receipts identify the downloaded bytes.
    digest = hashlib.sha256()
    with tempfile.TemporaryFile() as package:
        with _request(_MULTILOGIN) as response:
            while chunk := response.read(1024 * 1024):
                if package.tell() + len(chunk) > _PKG_LIMIT:
                    raise ValueError("Multilogin download exceeds 1 GiB")
                digest.update(chunk)
                package.write(chunk)
        sha = digest.hexdigest()
        if sha == current_sha256:
            return None
        version = _package_version(package)
    return {"version": version, "sha256": sha, "url": _MULTILOGIN}


def _retry_delay(error, fallback):
    if isinstance(error, urllib.error.HTTPError):
        error.close()
        if error.code != 429 and not 500 <= error.code < 600:
            return None
        after = (error.headers or {}).get("Retry-After", "").strip()
        if after.isascii() and after.isdigit():
            return int(after)
        if after:
            try:
                return max(0, email.utils.parsedate_to_datetime(after).timestamp() - time.time())
            except (ValueError, TypeError, OverflowError):
                pass
    elif isinstance(getattr(error, "reason", None), ssl.SSLCertVerificationError):
        return None
    return fallback


def discover(token: str, current_sha256: str, current_version: Optional[str] = None) -> Optional[dict]:
    """Return a release candidate, or None only for a byte-identical Multilogin PKG."""
    current_sha256 = validate_sha256(current_sha256)
    # Restart the source on a broken response, including a fresh hash and file for PKGs.
    # Never retry earlier than Retry-After, and bound total sleep per source to one minute.
    remaining = 60
    for fallback in (10, 20, None):
        try:
            if token == "multilogin":
                return _multilogin(current_sha256)
            if token == "stacher7":
                return _stacher()
            if token == "manggo" and current_version is not None:
                return _manggo(current_version)
            if token not in _RELEASES:
                raise ValueError(f"Unknown cask: {token}")
            return _release(token)
        except (urllib.error.URLError, ConnectionError, TimeoutError, http.client.IncompleteRead) as error:
            delay = _retry_delay(error, fallback)
            if fallback is None or delay is None or delay > remaining:
                raise
            time.sleep(delay)
            remaining -= delay
