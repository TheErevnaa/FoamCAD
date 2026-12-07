# SPDX-License-Identifier: LGPL-2.1-or-later
"""Sign and verify FoamCAD release artifacts with the Windows SDK signtool."""

from __future__ import annotations

import argparse
import re
import subprocess
from pathlib import Path


def sign_command(signtool: str, artifact: Path, *, thumbprint: str, timestamp_url: str) -> list[str]:
    if not re.fullmatch(r"[0-9A-Fa-f]{40,128}", thumbprint):
        raise ValueError("certificate thumbprint must contain 40-128 hexadecimal characters")
    if not timestamp_url.lower().startswith("https://"):
        raise ValueError("timestamp service must use HTTPS")
    return [
        signtool, "sign", "/sha1", thumbprint, "/fd", "SHA256",
        "/tr", timestamp_url, "/td", "SHA256", str(artifact.resolve()),
    ]


def verify_command(signtool: str, artifact: Path) -> list[str]:
    return [signtool, "verify", "/pa", "/all", "/v", str(artifact.resolve())]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifact", type=Path)
    parser.add_argument("--signtool", required=True)
    parser.add_argument("--thumbprint", required=True)
    parser.add_argument("--timestamp-url", required=True)
    args = parser.parse_args(argv)
    if not args.artifact.is_file():
        raise FileNotFoundError(args.artifact)
    subprocess.run(
        sign_command(
            args.signtool, args.artifact, thumbprint=args.thumbprint,
            timestamp_url=args.timestamp_url,
        ),
        check=True,
    )
    subprocess.run(verify_command(args.signtool, args.artifact), check=True)
    print(f"signed and verified {args.artifact}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
