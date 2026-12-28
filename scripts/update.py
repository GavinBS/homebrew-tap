#!/usr/bin/env python3
"""Discover, verify and publish pinned Cask releases. Requires Python 3.9+."""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from sources import discover, stable_url, validate_sha256, validate_version
from verify import APPS, verify_package

ROOT = Path(__file__).resolve().parents[1]
TOKENS = sorted(APPS)
VERSION = re.compile(r'^  version "([0-9.]+)"$', re.M)
SHA = re.compile(r'^  sha256 "([0-9a-f]{64})"$', re.M)


def cask(token):
    if token not in TOKENS:
        raise ValueError("Unknown Cask")
    return ROOT / "Casks" / (token + ".rb")


def pinned(token):
    text = cask(token).read_text(encoding="utf-8")
    version, = VERSION.findall(text)
    sha, = SHA.findall(text)
    url, = re.findall(r'^  url "([^"]+)"', text, re.M)
    if url.replace("#{version}", version) != stable_url(token, version):
        raise ValueError("Unexpected URL in Cask")
    return {"version": validate_version(version), "sha256": validate_sha256(sha)}


def version_key(version):
    parts = list(map(int, validate_version(version).split(".")))
    while parts and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def check_release(token, release):
    """Only pass plain versions and digests between jobs. Never consume a remote patch."""
    old = pinned(token)
    version = validate_version(release["version"])
    sha = validate_sha256(release["sha256"])
    if version_key(version) <= version_key(old["version"]):
        raise ValueError("Same-version repack or downgrade. Manual review required")
    if sha == old["sha256"]:
        raise ValueError("New version points to the previous file")
    return {"version": version, "sha256": sha}


def detect(token):
    old = pinned(token)
    release = discover(token, old["sha256"], old["version"])
    if release is None:
        if token != "multilogin":
            raise ValueError("Missing upstream release")
        return None
    if release["url"] != stable_url(token, release["version"]):
        raise ValueError("Unexpected upstream URL")
    if old == {key: release[key] for key in old}:
        return None
    return check_release(token, release)


def check_binary(token, release):
    with tempfile.TemporaryDirectory(prefix="tap-verify-") as tmp:
        url = stable_url(token, release["version"])
        path = Path(tmp) / url.rsplit("/", 1)[-1]
        subprocess.run([
            "curl", "--disable", "--fail", "--show-error", "--silent", "--location",
            "--proto", "=https", "--proto-redir", "=https", "--retry", "2",
            "--max-filesize", "1073741824", "--connect-timeout", "20", "--max-time", "480",
            "--output", str(path), url,
        ], check=True, timeout=1500)
        verify_package(token, path, **release)


def verify_current(token):
    release = pinned(token)
    check_binary(token, release)
    return release


def render(token, release):
    release = check_release(token, release)
    text = cask(token).read_text(encoding="utf-8")
    text = VERSION.sub(f'  version "{release["version"]}"', text)
    return SHA.sub(f'  sha256 "{release["sha256"]}"', text)


def validate_candidate(token, candidate):
    release = check_release(token, candidate)
    check_binary(token, release)
    updated = render(token, release)
    subprocess.run(["ruby", "-c"], input=updated, text=True, check=True)
    # Homebrew 7 loads third-party casks by name. Audit the runner's disposable clone.
    if os.environ.get("GITHUB_ACTIONS") == "true":
        if os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted" or sys.platform != "darwin":
            raise RuntimeError("Candidate audits require a GitHub-hosted macOS runner")
        name = "gavinbs/tap/" + token
        tap = Path(subprocess.check_output(["brew", "--repo", "gavinbs/tap"], text=True).strip())
        path = tap / "Casks" / (token + ".rb")
        if path.read_bytes() != cask(token).read_bytes():
            raise ValueError("Tap and checkout differ")
        path.write_text(updated, encoding="utf-8")
        subprocess.run(["brew", "trust", "--cask", name], check=True)
        flags = ["--except=sha256_no_check_if_unversioned"] if token == "multilogin" else []
        subprocess.run(["brew", "audit", "--cask", *flags, name], check=True, timeout=480)
    return release


def run_all(tokens, operation, parallel=False):
    """Failures are data until the final step. Preserve each successful result."""
    def run_one(token):
        try:
            result = operation(token)
            print(f"{token}: {result['version'] if result else 'unchanged'}", flush=True)
            return token, result
        except Exception as exc:
            message = " ".join(str(exc).split())[:500] or type(exc).__name__
            print(f"{token}: {message}", file=sys.stderr, flush=True)
            return token, {"error": message}

    if parallel:
        with ThreadPoolExecutor(max_workers=5) as pool:
            return dict(pool.map(run_one, tokens))
    return dict(map(run_one, tokens))


def candidates(report):
    return {key: value for key, value in report.items() if value and "error" not in value}


def publish(changes):
    files = [str(cask(token).relative_to(ROOT)) for token in changes]
    def git(*args):
        subprocess.run(["git", *args], cwd=ROOT, check=True)

    git("diff", "--check", "--", *files)
    title = ", ".join(f'{key} {value["version"]}' for key, value in changes.items())
    git("add", "--", *files)
    git("commit", "--only", "-m", f"Update {title}", "--", *files)
    git("push", "origin", "HEAD:main")


def finish(report, verified, push=False):
    """Publish exactly the approved subset, then signal *any* failure to the runner."""
    errors = []
    changes = {}
    rows = ["## Cask 更新结果", "", "| 软件 | 结果 |", "| --- | --- |"]
    if set(verified) != set(candidates(report)):
        errors.append("Incomplete or unexpected verification results")
    for token, release in report.items():
        try:
            if release is None:
                status = "无变化"
            else:
                if "error" in release:
                    raise ValueError("检测失败 " + release["error"])
                if token not in verified:
                    raise ValueError("未收到验证结果")
                approval = verified[token]
                if "error" in approval:
                    raise ValueError("验证失败 " + approval["error"])
                if approval != release:
                    raise ValueError("Verification result differs from discovery")
                old = pinned(token)
                updated = render(token, release)
                cask(token).write_text(updated, encoding="utf-8")
                changes[token] = release
                status = f'{old["version"]} → {release["version"]}，验证通过'
        except Exception as exc:
            status = str(exc)
            if "失败" not in status:
                status = f"失败 {status}"
            errors.append(f"{token}: {status}")
        rows.append(f"| {token} | " + status.replace("|", "／").replace("<", "&lt;") + " |")
    if push and changes:
        try:
            publish(changes)
            rows.append("\n已推送到 main 的更新共 %d 项。" % len(changes))
        except Exception as exc:
            errors.append(f"提交或推送失败 {exc}")
    elif push:
        rows.append("\n没有可提交的更新。")
    rows.extend(["", *("- " + error for error in errors)])
    summary = "\n".join(rows)
    print(summary, flush=True)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as stream:
            print(summary, file=stream)
    return int(bool(errors))


def export(report):
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as stream:
        print("report=" + json.dumps(report, separators=(",", ":")), file=stream)
        print("changed=" + str(bool(candidates(report))).lower(), file=stream)


def ci(stage):
    if stage == "scan":
        export(run_all(TOKENS, detect, parallel=True))
        return 0
    scan = json.loads(os.environ.get("SCAN") or "{}")
    if set(scan) != set(TOKENS):
        raise ValueError("Incomplete detection report")
    pending = candidates(scan)
    if stage == "verify":
        export(run_all(pending, lambda token: validate_candidate(token, pending[token])))
        return 0
    if os.environ.get("GITHUB_REF") != "refs/heads/main":
        raise ValueError("Only main can publish updates")
    verified = json.loads(os.environ.get("VERIFIED") or "{}")
    if pending and os.environ.get("VERIFY_JOB") != "success":
        verified = {}
    return finish(scan, verified, push=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("check", "verify", "update", "ci-scan", "ci-verify", "ci-finish"))
    parser.add_argument("tokens", nargs="*", help="Cask names (defaults to all)")
    args = parser.parse_args()
    if args.mode.startswith("ci-"):
        return ci(args.mode[3:])
    tokens = args.tokens or TOKENS
    if not set(tokens) <= set(TOKENS):
        parser.error("Supported Casks: " + ", ".join(TOKENS))
    if args.mode == "verify":
        report = run_all(tokens, verify_current)
    else:
        report = run_all(tokens, detect, parallel=True)
        if args.mode == "update":
            pending = candidates(report)
            verified = run_all(pending, lambda key: validate_candidate(key, pending[key]))
            return finish(report, verified)
    return int(any(entry and "error" in entry for entry in report.values()))


if __name__ == "__main__":
    sys.exit(main())
