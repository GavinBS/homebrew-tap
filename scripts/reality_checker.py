#!/usr/bin/env python3

import csv
import fcntl
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


LEGACY_COLUMNS = ("IP", "ORIGIN", "CERT_DOMAIN", "CERT_ISSUER", "GEO_CODE")
USAGE = """Usage: reality-checker <command>

  reality-checker csv <file>          Read a RealiTLScanner CSV file
  reality-checker check <domain>      Check one domain
  reality-checker batch <domains>     Check multiple domains
  reality-checker --version           Show the upstream version
"""


def adapt_csv(source, destination):
    with source.open(encoding="utf-8-sig", newline="") as input_file:
        reader = csv.reader(input_file, strict=True)
        header = [field.strip().upper() for field in next(reader, [])]
        if "CERT_DOMAIN" not in header:
            raise ValueError("CSV header must contain CERT_DOMAIN")
        if len(header) != len(set(header)):
            raise ValueError("CSV header contains duplicate columns")

        indices = {name: index for index, name in enumerate(header)}
        with destination.open("w", encoding="utf-8", newline="") as output_file:
            writer = csv.writer(output_file)
            writer.writerow(LEGACY_COLUMNS)
            for row in reader:
                if not row:
                    continue
                if len(row) != len(header):
                    raise ValueError(f"CSV line {reader.line_num} has {len(row)} fields, expected {len(header)}")
                writer.writerow(row[indices[name]] if name in indices else "" for name in LEGACY_COLUMNS)


def run_checker(arguments):
    executable = Path(__file__).resolve().parent.parent / "libexec" / "reality-checker"
    data_home = Path(os.environ.get("XDG_DATA_HOME", ""))
    if not data_home.is_absolute():
        data_home = Path.home() / ".local" / "share"
    workdir = data_home / "reality-checker"
    workdir.mkdir(parents=True, exist_ok=True)

    # The upstream downloader uses shared temporary filenames in this directory.
    with (workdir / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        result = subprocess.run([executable, *arguments], cwd=workdir, pass_fds=(lock.fileno(),), check=False)
    return 128 - result.returncode if result.returncode < 0 else result.returncode


def main(arguments):
    if not arguments or arguments in (["-h"], ["--help"], ["help"], ["csv", "-h"], ["csv", "--help"]):
        print(USAGE, end="")
        return 0 if arguments else 1

    if arguments[0] != "csv":
        return run_checker(arguments)
    if len(arguments) != 2:
        raise ValueError("Usage: reality-checker csv <file>")

    with TemporaryDirectory(prefix="reality-checker-") as directory:
        adapted = Path(directory) / "results.csv"
        adapt_csv(Path(arguments[1]), adapted)
        return run_checker(["csv", adapted])


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (OSError, ValueError, csv.Error) as error:
        print(f"reality-checker: {error}", file=sys.stderr)
        sys.exit(2)
    except KeyboardInterrupt:
        sys.exit(130)
