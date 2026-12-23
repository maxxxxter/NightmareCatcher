"""SMTP mit Zertifikatsprüfung (ssl.create_default_context)."""
import ssl


class _FakeSMTP:
    calls = []

    def __init__(self, host, port, timeout=None, context=None):
        _FakeSMTP.calls.append(("init", type(self).__name__, context))

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self, context=None):
        _FakeSMTP.calls.append(("starttls", context))

    def login(self, *a):
        pass

    def send_message(self, msg):
        pass


class _FakeSSL(_FakeSMTP):
    pass


def _settings(port, tls=True):
    return {"mail_from": "a@b.de", "mail_username": "u", "mail_password": "p", "mail_to": "c@d.de",
            "mail_smtp_host": "smtp.example", "mail_smtp_port": port, "mail_use_tls": tls}


def test_starttls_and_ssl_use_verifying_context(monkeypatch):
    from nc.notify import mailer
    monkeypatch.setattr(mailer.smtplib, "SMTP", _FakeSMTP)
    monkeypatch.setattr(mailer.smtplib, "SMTP_SSL", _FakeSSL)
    _FakeSMTP.calls = []
    mailer.send_mail(_settings(587), "s", "b")
    ctx = next(c[1] for c in _FakeSMTP.calls if c[0] == "starttls")
    assert isinstance(ctx, ssl.SSLContext) and ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname
    _FakeSMTP.calls = []
    mailer.send_mail(_settings(465), "s", "b")
    ctx = _FakeSMTP.calls[0][2]
    assert _FakeSMTP.calls[0][1] == "_FakeSSL"
    assert isinstance(ctx, ssl.SSLContext) and ctx.verify_mode == ssl.CERT_REQUIRED
