"""Roaming-Texte mit AP-Namen statt BSSID (nc.collectors.ap_names, unifi_wifi.check_roaming)."""

AP_EG, AP_OG = "74:83:c2:aa:bb:10", "74:83:c2:aa:cc:20"
NAMES = {AP_EG: "AP EG", AP_OG: "AP 1.OG", "74:83:c2:aa:bb:01": "Switch EG"}


def _s():
    from nc.settings import store
    return store.get_all(mask_secrets=False)


def _roams():
    from nc.db import repo_events
    return [repo_events.get(e["id"]) for e in repo_events.since(0) if e["category"] == "wifi_roaming"]


def test_resolve_device_mac_vap_table_nearness_and_fallback(nc_db):
    from nc.collectors import ap_names
    assert ap_names.resolve(AP_EG.upper(), NAMES) == "AP EG"                     # Geräte-MAC
    ap_names.learn([{"mac": AP_OG, "type": "uap", "vap_table": [{"bssid": "02:11:22:33:44:55"}]}])
    assert ap_names.resolve("02:11:22:33:44:55", NAMES) == "AP 1.OG"            # vap_table
    assert ap_names.resolve("7a:83:c2:aa:bb:12", NAMES, {AP_EG, AP_OG}) == "AP EG"  # MAC-Nähe
    assert ap_names.resolve("74:83:c2:aa:cc:2f", NAMES, {AP_EG, AP_OG}) == "AP 1.OG"
    assert ap_names.resolve("74:83:c2:aa:bb:90", NAMES) is None                 # zu weit weg
    assert ap_names.resolve("de:ad:be:ef:00:01", NAMES) is None
    assert ap_names.label("de:ad:be:ef:00:01", NAMES) == "de:ad:be:ef:00:01"   # Rückfall BSSID
    assert ap_names.label(None, NAMES) is None


def test_nearness_only_aps_and_no_guess_on_tie(nc_db):
    from nc.collectors import ap_names
    # Switch EG (…:bb:01) wäre nah an …:bb:05, ist aber kein AP
    assert ap_names.resolve("74:83:c2:aa:bb:05", NAMES, {AP_EG, AP_OG}) == "AP EG"
    tie = {"74:83:c2:aa:bb:10": "AP A", "74:83:c2:aa:bb:14": "AP B"}
    assert ap_names.resolve("74:83:c2:aa:bb:12", tie) is None


def test_roaming_text_uses_ap_name_and_keeps_bssid_in_detail(nc_db):
    from nc.collectors import unifi_devices, unifi_wifi
    s = _s()
    devs = [{"mac": AP_EG, "name": "AP EG", "type": "uap", "state": 1,
             "vap_table": [{"bssid": "7a:83:c2:aa:bb:10", "essid": "Heim", "radio": "na"}]},
            {"mac": AP_OG, "name": "AP 1.OG", "type": "uap", "state": 1}]
    unifi_devices.process_devices(devs, s, 1.0)
    names, aps = unifi_devices.device_names(), unifi_devices.ap_macs()
    # Ohne ap_mac (nur BSSID): erst AP EG über vap_table, dann AP 1.OG über MAC-Nähe
    c = {"mac": "11:22:33:44:55:66", "hostname": "Notebook", "is_wired": False}
    unifi_wifi.check_roaming([dict(c, bssid="7A:83:C2:AA:BB:10")], names, s, 10.0, aps)
    unifi_wifi.check_roaming([dict(c, bssid="7e:83:c2:aa:cc:21")], names, s, 20.0, aps)
    (ev,) = _roams()
    assert ev["message"] == "'Notebook' wechselte den Access Point: 'AP EG' → 'AP 1.OG'"
    assert ev["detail"]["from_bssid"] == "7a:83:c2:aa:bb:10" and ev["detail"]["to_bssid"] == "7e:83:c2:aa:cc:21"
    assert ev["detail"]["from_ap_name"] == "AP EG" and ev["detail"]["to_ap_name"] == "AP 1.OG"


def test_roaming_unknown_ap_falls_back_to_bssid(nc_db):
    from nc.collectors import unifi_wifi
    s = _s()
    c = {"mac": "11:22:33:44:55:66", "hostname": "Notebook", "is_wired": False}
    unifi_wifi.check_roaming([dict(c, ap_mac=AP_EG, bssid="7a:83:c2:aa:bb:10")], NAMES, s, 10.0)
    unifi_wifi.check_roaming([dict(c, ap_mac="de:ad:be:ef:00:01", bssid="de:ad:be:ef:00:02")], NAMES, s, 20.0)
    (ev,) = _roams()
    assert "'AP EG' → 'de:ad:be:ef:00:02'" in ev["message"]          # Rückfall BSSID
    assert ev["detail"]["to_ap"] == "de:ad:be:ef:00:01"


def test_client_detail_roams_resolve_bssid(nc_db):
    from nc.api.clients import roams_from_samples
    samples = [{"ts": 1, "bssid": "7a:83:c2:aa:bb:11"}, {"ts": 2, "bssid": "7a:83:c2:aa:cc:22"},
               {"ts": 3, "bssid": "de:ad:be:ef:00:02"}]
    roams = roams_from_samples(samples, NAMES, {AP_EG, AP_OG})
    assert [(r["from_ap"], r["to_ap"]) for r in roams] == [("AP EG", "AP 1.OG"), ("AP 1.OG", "de:ad:be:ef:00:02")]
