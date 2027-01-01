cask "manggo" do
  version "1.5.1"
  sha256 "0fa63006b97e9f83b460d2f81a134f4ba8ca3debc2834ece6ad24abef7e71941"

  url "https://gitcode.com/Pylogmon/Manggo/releases/download/#{version}/manggo-#{version}-arm64.dmg"
  name "Manggo"
  desc "Translation, screen capture and text recognition tool"
  homepage "https://manggo.pylogmon.cn/"

  livecheck do
    url "https://manggo.pylogmon.cn/download"
    regex(%r{/Pylogmon/Manggo/releases/download/[\d.]+/manggo-(\d+(?:\.\d+)+)-arm64\.dmg}i)
  end

  depends_on arch: :arm64
  depends_on macos: :ventura

  app "Manggo.app"
end
