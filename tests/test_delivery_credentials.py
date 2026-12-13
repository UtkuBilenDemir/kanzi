import json
import sys
import types

from kindle_zotero_importer.delivery_credentials import main, store_password


def test_store_password_removes_private_file_and_only_writes_status(tmp_path, monkeypatch):
    secret = tmp_path / "secret"
    secret.write_text("test-app-password", encoding="utf-8")
    status = tmp_path / "status.json"
    values = {}
    monkeypatch.setitem(sys.modules, "keyring", types.SimpleNamespace(
        set_password=lambda service, sender, password: values.__setitem__((service, sender), password),
        get_password=lambda service, sender: values.get((service, sender)),
    ))
    store_password("sender@example.org", secret, status)
    assert values[("kanzi.smtp", "sender@example.org")] == "test-app-password"
    assert not secret.exists()
    assert json.loads(status.read_text()) == {"stored": True}
    assert "test-app-password" not in status.read_text()


def test_keychain_error_never_leaves_secret_on_disk(tmp_path, monkeypatch):
    secret = tmp_path / "secret"
    secret.write_text("test-app-password", encoding="utf-8")
    status = tmp_path / "status.json"
    monkeypatch.setitem(sys.modules, "keyring", types.SimpleNamespace(
        set_password=lambda *_: (_ for _ in ()).throw(RuntimeError("test-app-password")),
    ))
    monkeypatch.setattr(sys, "argv", [
        "delivery_credentials.py", "sender@example.org", str(secret), str(status),
    ])
    try:
        main()
    except SystemExit as error:
        assert error.code == 1
    else:
        raise AssertionError("Expected keyring failure")
    assert not secret.exists()
    assert "test-app-password" not in status.read_text()
