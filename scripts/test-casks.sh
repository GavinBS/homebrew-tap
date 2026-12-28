#!/bin/bash
# Only the disposable GitHub-hosted runner may install these four app bundles.
set -euo pipefail

fail() {
  echo "Error: $*" >&2
  exit 1
}

if [[ ${GITHUB_ACTIONS:-} != true || ${RUNNER_ENVIRONMENT:-} != github-hosted ||
      ${RUNNER_OS:-} != macOS || ${RUNNER_ARCH:-} != ARM64 ||
      $(uname -s) != Darwin || $(uname -m) != arm64 ]]; then
  fail "Run this test on a GitHub-hosted Apple Silicon macOS runner."
fi

cd "${GITHUB_WORKSPACE:?}"
export HOMEBREW_NO_AUTO_UPDATE=1 HOMEBREW_NO_INSTALL_CLEANUP=1
appdir=$(mktemp -d "${RUNNER_TEMP:?}/tap-apps.XXXXXXXX")
caskroom=$(brew --caskroom)
casks=(gavinbs/tap/{bili23-downloader,fladder,manggo,stacher7,multilogin})

# Use the checked-out commit, including private branches, without remote credentials.
brew tap gavinbs/tap "$GITHUB_WORKSPACE"
brew trust --cask "${casks[@]}"
brew style --cask "${casks[@]}"
brew audit --cask gavinbs/tap/{bili23-downloader,fladder,manggo,stacher7}
# Keep the exact digest even for the mutable /latest/ URL.
brew audit --cask --except=sha256_no_check_if_unversioned gavinbs/tap/multilogin

for cask in "${casks[@]}"; do
  token=${cask##*/}
  echo "::group::Test $cask"
  [[ ! -e "$caskroom/$token" && ! -L "$caskroom/$token" ]] || fail "$token already installed"
  brew fetch --cask "$cask"
  cached=$(brew --cache --cask "$cask")
  [[ -f "$cached" ]] || fail "Missing cached download for $cask"

  # Resolve the pins through Homebrew and inspect the exact file it will reuse.
  app=$(PYTHONPATH="$GITHUB_WORKSPACE/scripts" python3 - "$cask" "$cached" <<'PY'
import json
from pathlib import Path
import subprocess
import sys

from verify import APPS, verify_package

name, path = sys.argv[1:]
data = subprocess.check_output(["brew", "info", "--json=v2", "--cask", name])
cask, = json.loads(data)["casks"]
token = name.rsplit("/", 1)[1]
if cask["full_token"] != name or cask["installed"] is not None:
    raise SystemExit(f"Unexpected source or installation for {name}")
app = APPS[token][0]
if token != "multilogin":
    artifact, = cask["artifacts"]
    if artifact.get("app") != [app]:
        raise SystemExit(f"Expected a single app named {app}")
verify_package(token, Path(path), cask["version"], cask["sha256"])
print(app)
PY
  )

  if [[ $token == multilogin ]]; then
    echo "Verified Multilogin PKG without installing it."
  else
    target="$appdir/$app"
    [[ ! -e "$target" && ! -L "$target" ]] || fail "Occupied target $target"
    brew install --cask --appdir="$appdir" "$cask"
    brew list --cask "$cask"
    [[ -d "$target" && ! -L "$target" ]] || fail "Missing app bundle $target"
    brew uninstall --cask "$cask"
    [[ ! -e "$target" && ! -L "$target" ]] || fail "Uninstall left $target behind"
  fi
  echo "::endgroup::"
done
