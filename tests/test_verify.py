"""Offline release verification tests. No real images, installers or macOS tools."""

import hashlib
import plistlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import verify


class VerificationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.file = self.root / "release"
        self.file.write_bytes(b"fixture")
        self.sha = hashlib.sha256(b"fixture").hexdigest()
        self.arches = "x86_64 arm64"
        self.adhoc = "Signature=adhoc\nTeamIdentifier=not set\n"
        self.spctl = "source=Notarized Developer ID\n"
        self.signature = (
            "Status: signed by a developer certificate issued by Apple for distribution\n"
            "   1. Developer ID Installer: Multilogin (98Y48GDG5M)\n"
        )
        self.component = '<pkg-info identifier="yt.desktop-mlx.desktop.pkg" version="1.2.3"/>'
        runner = patch.object(verify, "_run", side_effect=self.mac_command)
        self.run_tool = runner.start()
        self.addCleanup(runner.stop)

    @staticmethod
    def app(root, token, **kwargs):
        name, bundle, _ = verify.APPS[token]
        contents = root / name / "Contents"
        metadata = dict(CFBundleIdentifier=bundle, CFBundleShortVersionString="1.2.3",
                        CFBundleExecutable="app")
        metadata.update(kwargs)
        (contents / "MacOS").mkdir(parents=True)
        (contents / "MacOS/app").touch()
        if token == "bili23-downloader":
            (contents / "Resources").mkdir()
            (contents / "Resources/bili23-downloader").touch()
        (contents / "Info.plist").write_bytes(plistlib.dumps(metadata))
        return contents

    def mac_command(self, tool, flag, *args):
        if flag == "--expand-full":
            self.app(args[-1] / "Payload", "multilogin")
            (args[-1] / "PackageInfo").write_text(self.component)
        elif flag in ("attach", "detach", "--verify"):
            return ""
        else:
            return {"--display": self.adhoc, "--assess": self.spctl, "-archs": self.arches,
                    "--check-signature": self.signature}[flag]

    def test_hash_checked_before_using_tools(self):
        for token in verify.APPS:
            with self.subTest(token=token), self.assertRaisesRegex(ValueError, "SHA-256"):
                verify.verify_package(token, self.file, "1.2.3", "0" * 64)
        self.run_tool.assert_not_called()

    def test_mount_is_read_only_and_detached_on_error(self):
        with self.assertRaisesRegex(ValueError, "Manggo.app"):
            verify.verify_package("manggo", self.file, "1.2.3", self.sha)
        attach, detach = self.run_tool.call_args_list
        self.assertIn("-readonly", attach.args)
        self.assertIn("-verify", attach.args)
        self.assertEqual(detach.args, ("/usr/bin/hdiutil", "detach", attach.args[-2]))
        self.assertFalse(attach.args[-2].exists())

    def test_signed_apps_pin_the_team_and_require_gatekeeper(self):
        for token, team in [("manggo", "4PG7LZYJY7"), ("stacher7", "46FJA2VHL4"),
                            ("bili23-downloader", "HL5Q4Z2BB5")]:
            with self.subTest(token=token):
                contents = self.app(self.root, token)
                self.run_tool.reset_mock()
                verify._check_app(token, self.root, "1.2.3")
                arch, check, assess = self.run_tool.call_args_list
                if token == "bili23-downloader":
                    self.assertEqual(arch.args[-1], contents / "Resources/bili23-downloader")
                self.assertIn("--strict", check.args)
                self.assertIn("--deep", check.args)
                self.assertIn(team, check.args[-2])
                self.assertIn("execute", assess.args)
        self.spctl = "source=Developer ID"
        with self.assertRaisesRegex(ValueError, "notarized"):
            verify._check_app("manggo", self.root, "1.2.3")

    def test_bad_metadata_or_architecture(self):
        self.app(self.root, "fladder", CFBundleIdentifier="different.app")
        with self.assertRaisesRegex(ValueError, "bundle ID"):
            verify._check_app("fladder", self.root, "1.2.3")
        self.app(self.root, "stacher7")
        with self.assertRaisesRegex(ValueError, "version"):
            verify._check_app("stacher7", self.root, "1.2.4")
        self.arches = "x86_64"
        with self.assertRaisesRegex(ValueError, "arm64"):
            verify._check_app("stacher7", self.root, "1.2.3")

    def test_fladder_only_allows_valid_ad_hoc_signatures(self):
        self.app(self.root, "fladder")
        verify._check_app("fladder", self.root, "1.2.3")
        self.assertIn("--strict", self.run_tool.call_args_list[1].args)
        self.assertEqual([call.args[-2] for call in self.run_tool.call_args_list[2:]],
                         ["x86_64", "arm64"])
        for details in ("", "TeamIdentifier=not set", "Signature=adhoc\nTeamIdentifier=123"):
            self.adhoc = details
            with self.assertRaisesRegex(ValueError, "ad-hoc"):
                verify._check_app("fladder", self.root, "1.2.3")

    def test_multilogin_checks_package_then_payload(self):
        verify.verify_package("multilogin", self.file, "1.2.3", self.sha)
        calls = self.run_tool.call_args_list
        self.assertEqual([call.args[1] for call in calls],
                         ["--check-signature", "--assess", "--expand-full", "-archs", "--verify"])
        self.assertIn("install", calls[1].args)
        self.assertIn("98Y48GDG5M", calls[-1].args[-2])
        self.assertFalse(calls[2].args[-1].exists())

    def test_multilogin_rejects_unexpected_receipt_and_installer(self):
        with self.assertRaisesRegex(ValueError, "package version"):
            verify.verify_package("multilogin", self.file, "1.2.2", self.sha)
        self.component = self.component.replace("desktop.pkg", "other.pkg")
        with self.assertRaisesRegex(ValueError, "package ID"):
            verify.verify_package("multilogin", self.file, "1.2.3", self.sha)
        self.signature = self.signature.replace("98Y48GDG5M", "INVALID")
        with self.assertRaisesRegex(ValueError, "Team ID"):
            verify.verify_package("multilogin", self.file, "1.2.3", self.sha)
