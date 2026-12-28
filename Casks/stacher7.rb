cask "stacher7" do
  version "7.1.14"
  sha256 "a49b149101cb1b5895093917dacf6c709074a3570b20851125a87e34ea9677a6"

  url "https://s7-releases.stacher-cloud.com/s7-releases/Stacher_Setup_#{version}_arm64.dmg"
  name "Stacher 7"
  desc "Graphical interface for yt-dlp"
  homepage "https://stacher.io/"

  livecheck do
    url "https://api.stacher.io/api/update/mac/arm64/latest"
    regex(/Stacher_Setup_(\d+(?:\.\d+)+)_arm64\.dmg/i)
    strategy :header_match
  end

  depends_on arch: :arm64
  depends_on macos: :monterey

  app "Stacher7.app"
end
