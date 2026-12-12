import sys
import types

import pytest

from kindle_zotero_importer.delivery_mail import send


def test_smtp_uses_keyring_and_writes_receipt_only_after_acceptance(tmp_path, monkeypatch):
    file = tmp_path / "book.epub"
    file.write_bytes(b"test epub")
    receipt = tmp_path / "receipt"
    monkeypatch.setitem(sys.modules, "keyring", types.SimpleNamespace(
        get_password=lambda service, user: "app-password"
        if (service, user) == ("kanzi.smtp", "sender@example.org") else None
    ))
    class SMTP:
        def __init__(self, *args, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def login(self, user, password):
            assert (user, password) == ("sender@example.org", "app-password")
        def send_message(self, message):
            assert message["To"] == "kindle@example.org"
            assert message.get_payload()[1].get_filename() == "book.epub"
    monkeypatch.setattr("kindle_zotero_importer.delivery_mail.smtplib.SMTP_SSL", SMTP)
    send(file, "smtp.example.org", 465, "sender@example.org", "kindle@example.org", "ssl", receipt)
    assert receipt.exists()


def test_smtp_missing_password_does_not_report_success(tmp_path, monkeypatch):
    file = tmp_path / "book.pdf"
    file.write_bytes(b"test")
    receipt = tmp_path / "receipt"
    monkeypatch.setitem(sys.modules, "keyring", types.SimpleNamespace(get_password=lambda *_: None))
    with pytest.raises(RuntimeError, match="keyring"):
        send(file, "smtp.example.org", 465, "sender@example.org", "kindle@example.org", "ssl", receipt)
    assert not receipt.exists()
