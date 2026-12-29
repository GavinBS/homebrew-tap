class Realitlscanner < Formula
  desc "TLS server scanner for REALITY"
  homepage "https://github.com/XTLS/RealiTLScanner"
  url "https://github.com/XTLS/RealiTLScanner/archive/refs/tags/v0.2.3.tar.gz"
  sha256 "55c389bea50e2a26c2965d99a8666c45d81e0f7ab70e57c32aaf689a53222edd"
  license "MPL-2.0"

  on_macos do
    depends_on "go" => :build
  end

  on_linux do
    on_arm do
      url "https://github.com/XTLS/RealiTLScanner/releases/download/v0.2.3/RealiTLScanner-linux-arm64"
      sha256 "27bdd3e53d4391c66c8df3391d3c3fb5eb2dc356125f2fb33ac58fcaaf8f88b3"
    end

    on_intel do
      url "https://github.com/XTLS/RealiTLScanner/releases/download/v0.2.3/RealiTLScanner-linux-amd64"
      sha256 "a55595446de9f1c2e6c5c3cd766a7320a11115947df48f101749bb62c8055592"
    end
  end

  def install
    if OS.mac?
      system "go", "build", *std_go_args
    else
      arch = Hardware::CPU.arm? ? "arm64" : "amd64"
      bin.install "RealiTLScanner-linux-#{arch}" => "realitlscanner"
    end
  end

  test do
    assert_match "Usage of #{bin}/realitlscanner:", shell_output("#{bin}/realitlscanner -h 2>&1")
  end
end
