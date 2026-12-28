cask "multilogin" do
  version "12.20.1"
  sha256 "f1b19c37a334419933385453b7382b2a2b9e00847b731d9f0d90d03051461eb2"

  url "https://cdn-mlx-prod.multiloginapp.com/desktop/latest/desktop-multilogin-arm64.pkg"
  name "Multilogin"
  desc "Browser profile manager"
  homepage "https://multilogin.com/"

  livecheck do
    skip "The tap updater checks the version and signature of the unversioned installer"
  end

  depends_on arch: :arm64
  depends_on :macos

  pkg "desktop-multilogin-arm64.pkg"

  uninstall pkgutil: "^yt[.]desktop-mlx[.]desktop[.]pkg$"
end
