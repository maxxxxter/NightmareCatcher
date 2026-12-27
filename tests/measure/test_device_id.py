from ncommon.measure import device_id as d


def test_from_key_is_stable_and_hides_the_key():
    a = d.from_key("4C4C4544-0042-3510-8051-B4C04F563332")
    assert a == d.from_key("4c4c4544-0042-3510-8051-b4c04f563332 ")
    assert d.is_valid(a) and a.startswith("nc1-") and len(a) == 28
    assert "4c4c4544" not in a
    assert a != d.from_key("andere-maschine")


def test_machine_key_drives_the_id(monkeypatch):
    d.reset_cache()
    monkeypatch.delenv("NC_DEVICE_ID", raising=False)
    monkeypatch.setattr(d, "machine_key", lambda: "maschine-1")
    try:
        assert d.device_id() == d.from_key("maschine-1")
        monkeypatch.setattr(d, "machine_key", lambda: "maschine-2")
        assert d.device_id() == d.from_key("maschine-1")  # im Prozess zwischengespeichert
    finally:
        d.reset_cache()


def test_env_override(monkeypatch):
    d.reset_cache()
    try:
        monkeypatch.setenv("NC_DEVICE_ID", "test-agent-1")
        assert d.device_id() == d.from_key("test-agent-1")
        d.reset_cache()
        valid = d.from_key("x")
        monkeypatch.setenv("NC_DEVICE_ID", valid.upper())
        assert d.device_id() == valid
    finally:
        d.reset_cache()


def test_fallback_file_when_no_machine_key(monkeypatch, tmp_path):
    d.reset_cache()
    monkeypatch.delenv("NC_DEVICE_ID", raising=False)
    monkeypatch.setattr(d, "machine_key", lambda: None)
    path = tmp_path / "sub" / "device-id"
    try:
        first = d.device_id(path)
        assert d.is_valid(first) and path.read_text() == first
        d.reset_cache()
        assert d.device_id(path) == first  # zweiter Prozess liest dieselbe Datei
    finally:
        d.reset_cache()


def test_linux_machine_id_is_read(monkeypatch, tmp_path):
    f = tmp_path / "machine-id"
    f.write_text("abc123\n")
    monkeypatch.setattr(d, "Path", lambda p: f if p == "/etc/machine-id" else tmp_path / "fehlt")
    assert d._linux_machine_id() == "abc123"
