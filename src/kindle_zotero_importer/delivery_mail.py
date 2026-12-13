"""SMTP delivery using a password already stored in the operating-system keyring."""

from __future__ import annotations

import argparse
from email.message import EmailMessage
import json
from pathlib import Path
import smtplib
import ssl


def send(
    path: Path, host: str, port: int, sender: str, recipient: str, tls: str,
    receipt: Path | None = None,
) -> None:
    if path.suffix.lower() not in {".pdf", ".epub"} or not path.is_file():
        raise ValueError("Send to Kindle supports local PDF and EPUB files")
    if tls not in {"ssl", "starttls"}:
        raise ValueError("SMTP TLS mode must be ssl or starttls")
    try:
        import keyring
    except ImportError as error:
        raise RuntimeError("Install the Python keyring package to use SMTP delivery") from error
    password = keyring.get_password("kanzi.smtp", sender)
    if not password:
        raise RuntimeError(
            "No SMTP password in the OS keyring. Store an app password under "
            f"service 'kanzi.smtp' and username {sender!r} before sending."
        )
    message = EmailMessage()
    message["From"] = sender
    message["To"] = recipient
    message["Subject"] = path.stem
    message.set_content("Sent from Kanzi.")
    mime = "application/pdf" if path.suffix.lower() == ".pdf" else "application/epub+zip"
    maintype, subtype = mime.split("/")
    message.add_attachment(
        path.read_bytes(), maintype=maintype, subtype=subtype, filename=path.name
    )
    context = ssl.create_default_context()
    if tls == "ssl":
        with smtplib.SMTP_SSL(host, port, timeout=30, context=context) as smtp:
            smtp.login(sender, password)
            smtp.send_message(message)
    else:
        with smtplib.SMTP(host, port, timeout=30) as smtp:
            smtp.starttls(context=context)
            smtp.login(sender, password)
            smtp.send_message(message)
    if receipt is not None:
        receipt.write_text("SMTP server accepted message\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("path", type=Path)
    parser.add_argument("host")
    parser.add_argument("port", type=int)
    parser.add_argument("sender")
    parser.add_argument("recipient")
    parser.add_argument("tls", choices=("ssl", "starttls"))
    parser.add_argument("receipt", type=Path)
    parser.add_argument("error_output", type=Path)
    args = parser.parse_args()
    try:
        send(args.path, args.host, args.port, args.sender, args.recipient, args.tls, args.receipt)
    except Exception as error:
        # Zotero's process runner only reports "python failed" for nonzero
        # exits. Write a diagnostic beside the receipt; never include secrets.
        if isinstance(error, smtplib.SMTPAuthenticationError):
            message = "SMTP rejected the credentials. Check the Private Email application password in macOS Keychain."
        elif isinstance(error, smtplib.SMTPRecipientsRefused):
            message = "SMTP rejected the Kindle recipient address."
        elif isinstance(error, RuntimeError) and "keyring" in str(error).lower():
            message = str(error)
        else:
            message = f"{type(error).__name__}: {str(error)[:350]}"
        args.error_output.write_text(
            json.dumps({"error": message}) + "\n", encoding="utf-8"
        )
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
