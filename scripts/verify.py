"""Verify a downloaded macOS release without installing or launching it."""

import argparse
import hashlib
import os
from pathlib import Path
import plistlib
import re
import subprocess
import tempfile
from contextlib import contextmanager
from xml.etree import ElementTree


# Trust anchors are independent of release metadata and Cask updates.
APPS = {
    "bili23-downloader": ("Bili23-Downloader.app", "com.scottsloan.bili23", "HL5Q4Z2BB5"),
    "fladder": ("Fladder.app", "nl.jknaapen.fladder", None),
    "manggo": ("Manggo.app", "com.pylogmon.Manggo", "4PG7LZYJY7"),
    "stacher7": ("Stacher7.app", "com.electron.stacher7", "46FJA2VHL4"),
    "multilogin": ("Multilogin.app", "yt.desktop-mlx.desktop", "98Y48GDG5M"),
}
PKG_ID = "yt.desktop-mlx.desktop.pkg"


def _run(*args):
    result = subprocess.run(
        args, env={**os.environ, "LC_ALL": "C", "LANG": "C"},
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, errors="replace", timeout=300,
    )
    if result.returncode:
        raise ValueError(f"{args[0]} {args[1]} failed: {result.stdout.strip()}")
    return result.stdout


@contextmanager
def _mount(path):
    # Never recursively clean a mount point when detaching fails.
    mount = Path(tempfile.mkdtemp(prefix="tap-mount-"))
    attached = False
    try:
        _run("/usr/bin/hdiutil", "attach", "-readonly", "-nobrowse", "-noautoopen",
             "-verify", "-mountpoint", mount, path)
        attached = True
        yield mount
    finally:
        if attached or mount.is_mount():
            _run("/usr/bin/hdiutil", "detach", mount)
        if mount.exists():
            mount.rmdir()


def _assess(path, kind):
    assessment = _run("/usr/sbin/spctl", "--assess", "--type", kind, "--verbose=4", path)
    if "source=Notarized Developer ID" not in assessment.splitlines():
        raise ValueError(f"{path.name} lacks a notarized Developer ID assessment")


def _check_app(token, root, version):
    name, bundle, team = APPS[token]
    app = root / name
    if app.is_symlink() or not app.is_dir() or name not in os.listdir(root):
        raise ValueError(f"Expected {name} in {root}")
    contents = app / "Contents"
    info = contents / "Info.plist"
    info.resolve(strict=True).relative_to(app.resolve())
    with info.open("rb") as stream:
        metadata = plistlib.load(stream)
    if metadata.get("CFBundleIdentifier") != bundle:
        raise ValueError(f"{name} bundle ID mismatch")
    if metadata.get("CFBundleShortVersionString") != version:
        raise ValueError(f"{name} version mismatch (expected {version})")
    executable = metadata.get("CFBundleExecutable")
    if not executable or Path(executable).name != executable:
        raise ValueError(f"{name} has an invalid executable name")
    binary = contents / "MacOS" / executable
    binary.resolve(strict=True).relative_to(app.resolve())
    if token == "bili23-downloader":
        # The launcher is a shell script. Inspect the actual Mach-O behind it.
        binary = contents / "Resources/bili23-downloader"
        binary.resolve(strict=True).relative_to(app.resolve())
    arches = _run("/usr/bin/lipo", "-archs", binary).split()
    if "arm64" not in arches:
        raise ValueError(f"{name} has no arm64 slice")

    verify = ("/usr/bin/codesign", "--verify", "--deep", "--strict")
    if token == "fladder":
        _run(*verify, app)
        for arch in arches:
            details = _run("/usr/bin/codesign", "--display", "--verbose=4", "--arch", arch, app)
            if not {"Signature=adhoc", "TeamIdentifier=not set"}.issubset(details.splitlines()):
                raise ValueError(f"Fladder {arch} must have an ad-hoc signature without Team ID")
        return
    requirement = f'=anchor apple generic and certificate leaf[subject.OU] = "{team}"'
    _run(*verify, "-R", requirement, app)
    # For the PKG, Gatekeeper assesses the signed installer, not its internal launcher.
    if token != "multilogin":
        _assess(app, "execute")


def _check_pkg(path, version):
    signature = _run("/usr/sbin/pkgutil", "--check-signature", path)
    team = APPS["multilogin"][2]
    if ("Status: signed by a developer certificate issued by Apple for distribution" not in signature
            or not re.search(rf"^\s*1\. Developer ID Installer: .+ \({team}\)$", signature, re.M)):
        raise ValueError("Multilogin installer signature or Team ID mismatch")
    _assess(path, "install")
    with tempfile.TemporaryDirectory(prefix="tap-pkg-") as directory:
        root = Path(directory) / "expanded"
        _run("/usr/sbin/pkgutil", "--expand-full", path, root)
        components = list(root.rglob("PackageInfo"))
        if len(components) != 1:
            raise ValueError("Expected exactly one Multilogin package component")
        component = components[0]
        metadata = ElementTree.parse(component).getroot()
        if metadata.tag != "pkg-info" or metadata.get("identifier") != PKG_ID:
            raise ValueError("Multilogin package ID mismatch")
        if metadata.get("version") != version:
            raise ValueError(f"Multilogin package version mismatch (expected {version})")
        _check_app("multilogin", component.parent / "Payload", version)


def verify_package(token: str, path: Path, version: str, sha256: str) -> None:
    """Raise on any unrecognized or inconsistent identity before updating a pin."""
    if token not in APPS:
        raise ValueError(f"Unknown Cask token: {token}")
    path = path.resolve(strict=True)
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    if digest.hexdigest() != sha256:
        raise ValueError(f"{token} SHA-256 mismatch")
    if token == "multilogin":
        _check_pkg(path, version)
    else:
        with _mount(path) as root:
            _check_app(token, root, version)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("token", choices=APPS)
    parser.add_argument("path", type=Path)
    parser.add_argument("version")
    parser.add_argument("sha256")
    args = parser.parse_args()
    try:
        verify_package(**vars(args))
    except (ValueError, OSError, subprocess.SubprocessError, ElementTree.ParseError) as error:
        parser.exit(1, f"{args.token}: {error}\n")
