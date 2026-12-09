# the world's desktop sound hook (src/vm/desktop_audio.py), offline: endpoint per slot, guest script, world.yaml spec
import pytest

from src.vm import desktop_audio as DA


def test_host_endpoint_per_slot():
    assert DA.host_endpoint("http://127.0.0.1:15123") == ("127.0.0.1", 18323)
    assert DA.host_endpoint("http://127.0.0.1:15129", 19000) == ("127.0.0.1", 19029)
    with pytest.raises(ValueError):
        DA.host_endpoint("http://127.0.0.1:15005")


def test_guest_script_binds_the_vm_address_and_never_pattern_kills():
    s = DA.guest_script(5055, "@DEFAULT_MONITOR@", 20)
    assert "TCP-LISTEN:5055,bind=$ip" in s and "--rate=16000 --channels=1" in s
    assert "pkill" not in s and "/tmp/cuw_desktop_audio.pid" in s  # a pattern kill matched its own shell (live check)


def test_start_hook_reports_the_stream(monkeypatch):
    class FakeClient:
        def __init__(self, base_url):
            self.base_url = base_url

        def sh(self, script, timeout=0):
            return {"output": 'noise\n{"ok": true, "vm_ip": "20.20.20.21", "sink": "auto_null"}\n'}

    monkeypatch.setattr(DA, "VMClient", FakeClient)
    ep = DA.start_desktop_audio("http://127.0.0.1:15123", {"vm_port": 5055})
    assert (ep["host"], ep["port"], ep["sample_rate"], ep["channels"], ep["sink"]) == ("127.0.0.1", 18323, 16000, 1, "auto_null")

    class Down(FakeClient):
        def sh(self, script, timeout=0):
            return {"output": '{"ok": false, "error": "parec or socat missing"}'}

    monkeypatch.setattr(DA, "VMClient", Down)
    with pytest.raises(RuntimeError, match="parec or socat missing"):
        DA.start_desktop_audio("http://127.0.0.1:15123", {})


