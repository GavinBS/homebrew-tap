cask "fladder" do
  version "0.12.1"
  sha256 "468f095d5e12c0950766f478df789207cade4ab62db3f005b2bcd448a7920f8e"

  url "https://github.com/DonutWare/Fladder/releases/download/v#{version}/Fladder-macOS-#{version}.dmg"
  name "Fladder"
  desc "Media client for Jellyfin"
  homepage "https://github.com/DonutWare/Fladder"

  livecheck do
    url :url
    strategy :github_latest
  end

  depends_on arch: :arm64
  depends_on macos: :monterey

  app "Fladder.app"

  caveats <<~EOS
    Fladder uses an ad hoc signature. macOS Gatekeeper may block the first launch.
  EOS
end
