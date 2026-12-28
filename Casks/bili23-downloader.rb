cask "bili23-downloader" do
  version "2.22.1"
  sha256 "743a75059c898c64ca0c40bfe07f0e3f44fe1cb919ba6b84433750892dec1f8d"

  url "https://github.com/ScottSloan/Bili23-Downloader/releases/download/v#{version}/Bili23-Downloader_#{version}_macos_aarch64.dmg"
  name "Bili23 Downloader"
  desc "Video downloader for Bilibili"
  homepage "https://github.com/ScottSloan/Bili23-Downloader"

  livecheck do
    url :url
    strategy :github_latest
  end

  depends_on arch: :arm64
  depends_on macos: :monterey

  app "Bili23-Downloader.app"
end
