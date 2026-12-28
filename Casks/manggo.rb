cask "manggo" do
  version "1.4.4"
  sha256 "61549fb9bbac3a32ccc8d7ca5e5b532568a3795233efa41326caf2374a07ba8f"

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
