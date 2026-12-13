"""Transfer a one-time password from a private file into the OS keyring."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def store_password(sender: str, secret_file: Path, status_file: Path) -> None:
    try:
        # The caller creates this file with mode 0600 and never puts the secret
        # on a process command line, in settings, or in Zotero's delivery log.
        password = secret_file.read_text(encoding="utf-8")
    finally:
        secret_file.unlink(missing_ok=True)
    if not password:
        raise ValueError("No app password was entered")
    import keyring

    keyring.set_password("kanzi.smtp", sender, password)
    if keyring.get_password("kanzi.smtp", sender) != password:
        raise RuntimeError("The password could not be verified in macOS Keychain")
    status_file.write_text(json.dumps({"stored": True}) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("sender")
    parser.add_argument("secret_file", type=Path)
    parser.add_argument("status_file", type=Path)
    args = parser.parse_args()
    try:
        store_password(args.sender, args.secret_file, args.status_file)
    except Exception as error:
        # Do not echo arbitrary exception messages, which could contain
        # sensitive input or keychain details.
        args.status_file.write_text(
            json.dumps({"error": f"Keychain setup failed ({type(error).__name__}). Check macOS Keychain access and try again."})
            + "\n", encoding="utf-8"
        )
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
