"""Offline fixtures for the five release sources and the mutable Multilogin URL."""

import hashlib
import io
import json
import struct
import unittest
import urllib.error
import urllib.request
import zlib
from unittest.mock import call, patch

from scripts import sources


BASELINE = "0" * 64
SHA = "ab" * 32


class Response(io.BytesIO):
    def __init__(self, data=b"", headers=None, status=200):
        super().__init__(data)
        self.headers = headers or {}
        self.status = status


def release(url, tag, gitcode=False):
    item = {
        "name": url.rsplit("/", 1)[1],
        "browser_download_url": url,
        "digest": f"sha256:{SHA}",
    }
    result = {"tag_name": tag, "prerelease": False, "assets": [item]}
    if gitcode:
        item["type"] = "attach"
        result["release_status"] = "latest"
    else:
        result["draft"] = False
    return result


class ReleaseTests(unittest.TestCase):
    bili = ("https://github.com/ScottSloan/Bili23-Downloader/releases/download/"
            "v2.22.1/Bili23-Downloader_2.22.1_macos_aarch64.dmg")
    fladder = "https://github.com/DonutWare/Fladder/releases/download/v0.12.1/Fladder-macOS-0.12.1.dmg"
    manggo = "https://gitcode.com/Pylogmon/Manggo/releases/download/1.4.1/manggo-1.4.1-arm64.dmg"

    def test_bili23_selects_arm64_and_fladder_selects_universal(self):
        for token, url, repo, version in (
            ("bili23-downloader", self.bili, "ScottSloan/Bili23-Downloader", "2.22.1"),
            ("fladder", self.fladder, "DonutWare/Fladder", "0.12.1"),
        ):
            data = release(url, "v" + version)
            data["assets"].insert(0, {"name": "Bili23-Downloader_2.22.1_macos_x86_64.dmg"})
            with self.subTest(token=token), patch.object(
                sources, "_request", return_value=Response(json.dumps(data).encode())
            ) as request:
                self.assertEqual(sources.discover(token, SHA), {"version": version, "url": url, "sha256": SHA})
                request.assert_called_once_with(f"https://api.github.com/repos/{repo}/releases/latest")

    def test_manggo_pins_gitcode_attachment_not_delta_or_signed_cdn(self):
        data = release(self.manggo, "1.4.1", True)
        data["assets"].extend([
            {"name": "manggo-1.4.0-to-1.4.1-darwin-arm64.delta"},
            {"name": "manggo-1.4.1-amd64.dmg"},
        ])
        with patch.object(sources, "_json", return_value=data) as request:
            self.assertEqual(sources.discover("manggo", BASELINE),
                             {"version": "1.4.1", "url": self.manggo, "sha256": SHA})
            request.assert_called_once_with("https://api.gitcode.com/api/v5/repos/Pylogmon/Manggo/releases/latest?type=latest")

    def test_manggo_rechecks_existing_bytes_without_using_api_quota(self):
        page = f'<a href="{self.manggo}"></a><a href="{self.manggo.replace("arm64","amd64")}"></a>'
        blob = b"current release bytes"
        with patch.object(sources, "_request", side_effect=[Response(page.encode()), Response(blob)]) as req:
            pin = sources.discover("manggo", BASELINE, "1.4.1")
        self.assertEqual(pin["sha256"], hashlib.sha256(blob).hexdigest())
        self.assertEqual(req.call_args_list, [call("https://manggo.pylogmon.cn/download"), call(self.manggo)])

    def test_manggo_requires_matching_release_and_digest_before_update(self):
        page = f'<a href="{self.manggo}"></a>'.encode()
        data = release(self.manggo, "1.4.1", True)
        with patch.object(sources, "_request", return_value=Response(page)), patch.object(
            sources, "_json", return_value=data
        ):
            self.assertEqual(sources.discover("manggo", BASELINE, "1.4.0")["sha256"], SHA)
        data["assets"][0].pop("digest")
        with patch.object(sources, "_request", return_value=Response(page)), patch.object(
            sources, "_json", return_value=data
        ), self.assertRaisesRegex(ValueError, "missing upstream"):
            sources.discover("manggo", BASELINE, "1.4.0")
        with patch.object(sources, "_request", return_value=Response(page)), patch.object(
            sources, "_release", return_value={"version": "1.4.2"}
        ), self.assertRaisesRegex(ValueError, "disagree"):
            sources.discover("manggo", BASELINE, "1.4.0")
        with patch.object(sources, "_request", return_value=Response(b"<html>login</html>")), self.assertRaises(ValueError):
            sources.discover("manggo", BASELINE, "1.4.0")

    def test_rejects_unpublished_or_ambiguous_releases(self):
        for changes in ({"draft": True}, {"prerelease": True}, {"tag_name": "v0.12.1-rc1"},
                        {"tag_name": "v0.12.2"}, {"assets": []}, {"assets": None},
                        {"assets": release(self.fladder, "")["assets"] * 2}):
            data = {**release(self.fladder, "v0.12.1"), **changes}
            with self.subTest(changes=changes), patch.object(sources, "_json", return_value=data):
                with self.assertRaises(ValueError):
                    sources.discover("fladder", BASELINE)

    def test_gitcode_rejects_asset_mismatch_or_invalid_digest(self):
        for changes in ({"type": "source"}, {"name": "manggo-1.4.1-amd64.dmg"},
                        {"browser_download_url": self.manggo + "?temporary=1"},
                        {"browser_download_url": self.manggo.replace("https:", "http:")},
                        {"digest": None}, {"digest": "sha256:abc"}, {"digest": "md5:" + SHA}):
            data = release(self.manggo, "1.4.1", True)
            data["assets"][0].update(changes)
            with self.subTest(changes=changes), patch.object(sources, "_json", return_value=data):
                with self.assertRaises(ValueError):
                    sources.discover("manggo", BASELINE)

    def test_gitcode_requires_latest(self):
        data = release(self.manggo, "1.4.1", True)
        data["release_status"] = "draft"
        with patch.object(sources, "_json", return_value=data), self.assertRaises(ValueError):
            sources.discover("manggo", BASELINE)

    def test_rejects_invalid_pins_and_unknown_tokens_before_network(self):
        with patch.object(sources, "_request") as request:
            for token, digest in (("fladder", ""), ("manggo", "g" * 64), ("other", SHA)):
                with self.assertRaises(ValueError):
                    sources.discover(token, digest)
            request.assert_not_called()
        for version in ("v1.0", "1.2.3-rc", "1.2\n", "1/2", "1..0", None):
            with self.assertRaises(ValueError):
                sources.validate_version(version)


def http_error(code, after=None):
    headers = {"Retry-After": after} if after else {}
    return urllib.error.HTTPError("https://api.gitcode.com", code, "error", headers, io.BytesIO())


@patch("scripts.sources.time.sleep")
class RetryTests(unittest.TestCase):
    def test_recovers_from_rate_limit_and_connection_reset(self, sleep):
        data = release(ReleaseTests.manggo, "1.4.1", True)
        with patch.object(sources, "_json", side_effect=[http_error(429, "15"), ConnectionResetError(), data]):
            self.assertEqual(sources.discover("manggo", SHA)["version"], "1.4.1")
        self.assertEqual(sleep.call_args_list, [call(15), call(20)])

    def test_respects_http_date_and_combined_sleep_budget(self, sleep):
        errors = [http_error(503, "Thu, 01 Jan 1970 00:00:50 GMT"), http_error(429, "11")]
        with patch.object(sources, "_json", side_effect=errors), patch("scripts.sources.time.time", return_value=0):
            with self.assertRaises(urllib.error.HTTPError):
                sources.discover("manggo", SHA)
        sleep.assert_called_once_with(50)

    def test_no_retry_for_404_or_excessive_delay(self, sleep):
        for error in (http_error(404), http_error(429, "90")):
            with patch.object(sources, "_json", side_effect=error), self.assertRaises(urllib.error.HTTPError):
                sources.discover("manggo", SHA)
        sleep.assert_not_called()

    def test_stops_after_three_attempts(self, sleep):
        errors = [urllib.error.URLError("network error"), TimeoutError(), http_error(500)]
        with patch.object(sources, "_json", side_effect=errors) as request:
            with self.assertRaises(urllib.error.HTTPError):
                sources.discover("manggo", SHA)
        self.assertEqual(request.call_count, 3)
        self.assertEqual(sleep.call_args_list, [call(10), call(20)])


class StacherTests(unittest.TestCase):
    filename = "Stacher_Setup_7.1.14_arm64.dmg"
    location = "https://s7-releases.stacher-cloud.com/s7-releases/" + filename
    checksum = {"algorithm": "SHA-256", "filename": filename, "checksumValue": SHA.upper()}

    def test_resolves_303_without_downloading_dmg(self):
        url = "https://api.stacher.io/api/update/mac/arm64/latest"
        redirect = urllib.error.HTTPError(url, 303, "See Other", {"Location": self.location}, io.BytesIO())
        with patch("urllib.request.build_opener") as factory:
            opener = factory.return_value
            opener.open.side_effect = [redirect, Response(json.dumps(self.checksum).encode())]
            self.assertEqual(sources.discover("stacher7", BASELINE),
                             {"version": "7.1.14", "url": self.location, "sha256": SHA})
            requests = [call.args[0] for call in opener.open.call_args_list]
            self.assertEqual([(r.get_method(), r.full_url) for r in requests], [
                ("HEAD", url),
                ("GET", f"https://api.stacher.io/api/checksum/{self.filename}/SHA-256"),
            ])

    def test_rejects_wrong_architecture_or_host(self):
        for url in (self.location.replace("arm64", "x64"), self.location.replace("https:", "http:"),
                    self.location.replace("stacher-cloud.com", "invalid.example"), ""):
            with patch.object(sources, "_request", return_value=Response(headers={"Location": url})):
                with self.assertRaises(ValueError):
                    sources.discover("stacher7", BASELINE)

    def test_requires_matching_algorithm_filename_and_digest(self):
        for changes in ({"filename": "other.dmg"}, {"algorithm": "SHA-1"}, {"checksumValue": None}):
            with patch.object(sources, "_request", return_value=Response(headers={"Location": self.location})):
                with patch.object(sources, "_json", return_value={**self.checksum, **changes}):
                    with self.assertRaises(ValueError):
                        sources.discover("stacher7", BASELINE)


def xar(version="12.19.0", identifier="yt.desktop-mlx.desktop.pkg", count=1, compressed=True):
    """Minimal flat XAR with a nonzero heap offset and no executable payload."""
    info = f'<pkg-info identifier="{identifier}" version="{version}"/>'.encode()
    data = zlib.compress(info) if compressed else info
    encoding = "application/x-gzip" if compressed else "application/octet-stream"
    member = (f"<file><name>PackageInfo</name><type>file</type><data><offset>3</offset>"
              f"<size>{len(info)}</size><length>{len(data)}</length>"
              f'<encoding style="{encoding}"/></data></file>')
    toc = f"<xar><toc>{member * count}</toc></xar>".encode()
    packed = zlib.compress(toc)
    header = struct.pack(">4sHHQQI", b"xar!", 28, 1, len(packed), len(toc), 0)
    return header + packed + b"pad" + data


class MultiloginTests(unittest.TestCase):
    url = "https://cdn-mlx-prod.multiloginapp.com/desktop/latest/desktop-multilogin-arm64.pkg"

    def test_new_bytes_win_even_with_stale_missing_or_misleading_headers(self):
        data = xar()
        sha = hashlib.sha256(data).hexdigest()
        for headers in ({}, {"ETag": BASELINE, "Last-Modified": "unchanged"},
                        {"Content-Length": "0", "Content-Disposition": 'attachment; filename="12.17.0.pkg"'}):
            with self.subTest(headers=headers), patch.object(
                sources, "_request", return_value=Response(data, headers)
            ) as request:
                self.assertEqual(sources.discover("multilogin", BASELINE),
                                 {"version": "12.19.0", "url": self.url, "sha256": sha})
                request.assert_called_once_with(self.url)

    def test_identical_bytes_skip_metadata_even_if_headers_change(self):
        data = xar()
        with patch.object(sources, "_request", return_value=Response(data, {"ETag": "changed"})):
            with patch.object(sources, "_package_version") as parse:
                self.assertIsNone(sources.discover("multilogin", hashlib.sha256(data).hexdigest()))
                parse.assert_not_called()

    def test_limits_actual_bytes_instead_of_trusting_advertised_size(self):
        with patch.object(sources, "_PKG_LIMIT", 100):
            with patch.object(sources, "_request", return_value=Response(xar(), {"Content-Length": "1"})):
                with self.assertRaisesRegex(ValueError, "download exceeds"):
                    sources.discover("multilogin", BASELINE)

    def test_raw_member_is_supported(self):
        self.assertEqual(sources._package_version(io.BytesIO(xar(compressed=False))), "12.19.0")

    def test_rejects_invalid_or_unexpected_components(self):
        for data in (b"", b"<html>Invalid package</html>", xar()[:-1], xar(identifier="other"),
                     xar(count=0), xar(count=2), xar(version="12.19.1-beta"), b"bad!" + xar()[4:]):
            with patch.object(sources, "_request", return_value=Response(data)):
                with self.assertRaises(ValueError):
                    sources.discover("multilogin", BASELINE)

    def test_refuses_partial_response_and_insecure_redirects(self):
        with patch("urllib.request.build_opener") as factory:
            factory.return_value.open.return_value = Response(xar(), status=206)
            with self.assertRaises(ValueError):
                sources.discover("multilogin", BASELINE)
        with self.assertRaises(ValueError):
            sources._Redirects().redirect_request(
                urllib.request.Request(self.url), None, 302, "", {}, "http://example.invalid/file.pkg"
            )


if __name__ == "__main__":
    unittest.main()
