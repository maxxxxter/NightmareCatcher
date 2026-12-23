"""F1: WLAN-Telemetrie aus netsh (deutsch/englisch, alt/neu, Sonderfälle)."""
import wlan_utils
from wlan_utils import parse_netsh

EN_NEW = """
There is 1 interface on the system:

    Name                   : Wi-Fi
    Description            : Intel(R) Wi-Fi 6 AX201 160MHz
    GUID                   : 3f1b0a6e-0000-0000-0000-000000000000
    Physical address       : 11:22:33:44:55:66
    Interface type         : Primary
    State                  : connected
    SSID                   : Heimnetz
    AP BSSID               : AA:BB:CC:DD:EE:01
    Band                   : 5 GHz
    Channel                : 36
    Connected Akm-cipher   : [ akm = 00-0f-ac:02, cipher = 00-0f-ac:04 ]
    Network type           : Infrastructure
    Radio type             : 802.11ax
    Authentication         : WPA2-Personal
    Cipher                 : CCMP
    Connection mode        : Auto Connect
    Receive rate (Mbps)    : 1201
    Transmit rate (Mbps)   : 960.5
    Signal                 : 92%
    Rssi                   : -48
    Profile                : Heimnetz

    Hosted network status  : Not available
"""

DE_OLD = """
Es ist 1 Schnittstelle auf dem System vorhanden:

    Name                   : WLAN
    Beschreibung           : Realtek 8822CE Wireless LAN 802.11ac PCI-E NIC
    GUID                   : 00000000-0000-0000-0000-000000000000
    Physische Adresse      : 11-22-33-44-55-77
    Status                 : Verbunden
    SSID                   : Heimnetz-OG
    BSSID                  : aa:bb:cc:dd:ee:02
    Netzwerktyp            : Infrastruktur
    Funktyp                : 802.11ac
    Authentifizierung      : WPA2-Personal
    Verschlüsselung        : CCMP
    Verbindungsmodus       : Automatisch verbinden
    Kanal                  : 6
    Empfangsrate (MBit/s)  : 144,4
    Übertragungsrate (MBit/s) : 130
    Signal                 : 60%
    Profil                 : Heimnetz-OG
"""


def test_english_new_format_all_fields():
    info, problem = parse_netsh(EN_NEW)
    assert problem is None
    assert info["connection_type"] == "WLAN"
    assert info["ssid"] == "Heimnetz"
    assert info["bssid"] == "aa:bb:cc:dd:ee:01"
    assert info["mac"] == "11:22:33:44:55:66"
    assert info["wlan_signal_percent"] == 92
    assert info["rssi_dbm"] == -48 and info["rssi_estimated"] is False
    assert info["wlan_channel"] == 36
    assert info["band"] == "5"
    assert info["tx_rate_mbps"] == 960.5
    assert info["rx_rate_mbps"] == 1201
    assert info["radio_type"] == "802.11ax"


def test_german_old_format_estimates_rssi_and_band():
    info, problem = parse_netsh(DE_OLD)
    assert problem is None
    assert info["ssid"] == "Heimnetz-OG"
    assert info["bssid"] == "aa:bb:cc:dd:ee:02"
    assert info["mac"] == "11:22:33:44:55:77"  # Bindestriche -> Doppelpunkte
    assert info["wlan_signal_percent"] == 60
    assert info["rssi_dbm"] == -70 and info["rssi_estimated"] is True
    assert info["band"] == "2.4"  # aus Kanal 6
    assert info["tx_rate_mbps"] == 130.0
    assert info["rx_rate_mbps"] == 144.4


def test_band_line_6ghz_and_german_comma():
    text = EN_NEW.replace("Band                   : 5 GHz", "Band                   : 6 GHz").replace(
        "Channel                : 36", "Channel                : 37")
    assert parse_netsh(text)[0]["band"] == "6"
    text = DE_OLD.replace("    Kanal", "    Band                   : 2,4 GHz\n    Kanal")
    assert parse_netsh(text)[0]["band"] == "2.4"


def test_disconnected_is_not_connected():
    for state in ("disconnected", "Getrennt", "Nicht verbunden"):
        text = EN_NEW.replace("State                  : connected", f"State                  : {state}")
        info, problem = parse_netsh(text)
        assert info is None and problem is None, state


def test_first_connected_interface_wins():
    second = EN_NEW.split("There is 1 interface on the system:")[1]
    first = second.replace("State                  : connected", "State                  : disconnected") \
                  .replace("Heimnetz", "Anderes")
    info, _ = parse_netsh("There are 2 interfaces on the system:\n" + first + second)
    assert info["ssid"] == "Heimnetz"


def test_location_permission_24h2():
    text = ("Network shell commands need location permission to access WLAN information. "
            "Turn on Location services on the Location page in Privacy & security settings.")
    assert parse_netsh(text) == (None, wlan_utils.PROBLEM_LOCATION)
    de = "Für Netzwerkshellbefehle ist eine Standortberechtigung erforderlich, um auf WLAN-Informationen zuzugreifen."
    assert parse_netsh(de) == (None, wlan_utils.PROBLEM_LOCATION)


def test_no_adapter_and_implausible_rssi():
    assert parse_netsh("Der Wireless AutoConfig-Dienst (wlansvc) wird nicht ausgeführt.") == (
        None, wlan_utils.PROBLEM_NO_ADAPTER)
    info, _ = parse_netsh(EN_NEW.replace("Rssi                   : -48", "Rssi                   : 30"))
    assert info["rssi_dbm"] == -54 and info["rssi_estimated"] is True  # 92 % -> -54 dBm geschätzt


def test_estimate_rssi_bounds():
    assert wlan_utils.estimate_rssi(100) == -50
    assert wlan_utils.estimate_rssi(0) == -100
    assert wlan_utils.estimate_rssi(None) is None


def test_get_wlan_info_windows_uses_netsh(monkeypatch):
    class Proc:
        stdout = EN_NEW
        stderr = ""
    calls = []
    monkeypatch.setattr(wlan_utils.platform, "system", lambda: "Windows")
    monkeypatch.setattr(wlan_utils.subprocess, "run", lambda cmd, **kw: calls.append(cmd) or Proc())
    info = wlan_utils.get_wlan_info()
    assert calls == [["netsh", "wlan", "show", "interfaces"]]
    assert info["rssi_dbm"] == -48 and wlan_utils.last_problem() is None


def test_get_wlan_info_not_windows(monkeypatch):
    monkeypatch.setattr(wlan_utils.platform, "system", lambda: "Linux")
    assert wlan_utils.get_wlan_info() is None
