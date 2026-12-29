class RealityChecker < Formula
  include Language::Python::Shebang

  desc "Check TLS target compatibility using RealiTLScanner CSV results"
  homepage "https://github.com/V2RaySSR/RealityChecker"
  url "https://github.com/V2RaySSR/RealityChecker/releases/download/v2.2.3/reality-checker-linux-amd64.zip"
  sha256 "e021022b3486153abe738d318cb1cf8b2e3909ae9b2e2e19cbc2e6215db881c9"

  depends_on :linux
  depends_on "python@3.14"

  on_linux do
    on_arm do
      url "https://github.com/V2RaySSR/RealityChecker/releases/download/v2.2.3/reality-checker-linux-arm64.zip"
      sha256 "f609bc17be50bc1b2e010eff233d9d9906cfd29081b0e0afb912f75117783cbb"
    end
  end

  def install
    libexec.install "reality-checker"
    cp tap.path/"scripts/reality_checker.py", "reality-checker-wrapper"
    bin.install "reality-checker-wrapper" => "reality-checker"
    rewrite_shebang detected_python_shebang, bin/"reality-checker"
  end

  test do
    assert_match "reality-checker csv <file>", shell_output("#{bin}/reality-checker --help")

    (testpath/"current.csv").write <<~CSV
      IP,ORIGIN,TLS,ALPN,CURVE,CERT_LENGTH,CERT_SIGNATURE,CERT_PUBLICKEY,CERT_DOMAIN,CERT_ISSUER,GEO_CODE
      192.0.2.1,192.0.2.1,TLS 1.3,h2,X25519,1024,ECDSA,ECDSA,example.invalid,"Example, Inc.",ZZ
    CSV
    (testpath/"legacy.csv").write <<~CSV
      IP,ORIGIN,CERT_DOMAIN,CERT_ISSUER,GEO_CODE
      192.0.2.1,192.0.2.1,example.invalid,"Example, Inc.",ZZ
    CSV

    python = formula_opt_bin("python@3.14")/"python3.14"
    system python, "-c", <<~PYTHON
      import csv
      from pathlib import Path
      import runpy

      adapt_csv = runpy.run_path("#{bin}/reality-checker")["adapt_csv"]
      expected = list(csv.reader(Path("legacy.csv").read_text().splitlines()))
      for source in ("current.csv", "legacy.csv"):
          output = Path("adapted.csv")
          adapt_csv(Path(source), output)
          assert list(csv.reader(output.read_text().splitlines())) == expected
    PYTHON
  end
end
