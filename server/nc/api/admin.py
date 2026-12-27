"""Admin-Bereich: Einstellungen, Sicherung, Verbindungstests, Zugangsschutz.

Alle Pfade liegen unter /api/v2/admin/*. Die v1-Aliase (/api/settings …) sind
entfallen: Die alte Einstellungsseite ist weg, und v1.4-Agenten rufen nur
/api/report, /api/ping und /api/version auf. Alles außer status/schema/defaults
ist durch core.auth.require_admin geschützt.
"""
from __future__ import annotations

import asyncio
import time
from typing import Callable

from fastapi import APIRouter, Body, Depends, Request
from fastapi.responses import JSONResponse
from ncommon import autostart
from ncommon.version import APP_VERSION

from nc.api.models import AdminStatusOut, LoopStatus, ResultOut, UnifiTestOut, UnifiTestPart
from nc.core import auth
from nc.core.registry import loop_status, register_router
from nc.db import repo_unifi
from nc.notify import mailer
from nc.settings import schema
from nc.settings import store as settings
from nc.settings.store import SettingsError
from nc.unifi.client import UnifiClient
from nc.unifi.integration import IntegrationClient

router = APIRouter(tags=["admin"])
register_router(router)
ADMIN = [Depends(auth.require_admin)]
AUTOSTART_NAME = "NightmareCatcher-Server"
ROLE_KEY = "server_module_enabled"   # Rolle des Geräts (P11): weder Export noch Import


def route(method: str, v2: str, protected: bool = True, **kw) -> Callable:
    """Registriert einen Endpunkt unter /api/v2/admin/<v2>."""
    def deco(fn):
        router.add_api_route(f"/api/v2/admin/{v2}", fn, methods=[method],
                             dependencies=ADMIN if protected else [], **kw)
        return fn
    return deco


def _settings_error(e: SettingsError) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": "Ungültige Einstellungen", "errors": e.errors})


@route("GET", "settings")
def get_settings() -> dict:
    return settings.get_all(mask_secrets=True)


@route("PUT", "settings")
def update_settings(payload: dict = Body(...)):
    """Teil-Objekt übernehmen. "" behält Geheimnisse; zum Leeren eines Geheimnisses
    {"_clear": ["agent_token", ...]} mitschicken (nur Geheimnis-Schlüssel, sonst 422)."""
    payload = dict(payload)
    clear = payload.pop(settings.CLEAR_KEY, None)
    try:
        clear = settings.validate_clear(clear, payload)   # vor dem Schreiben: alles oder nichts
        settings.update(payload)
        settings.clear_secrets(clear)
    except SettingsError as e:
        return _settings_error(e)
    return settings.get_all(mask_secrets=True)


@route("GET", "settings/defaults", protected=False)
def get_defaults() -> dict:
    return settings.get_recommended()


@route("GET", "settings/schema", protected=False)
def get_schema() -> dict:
    """Alle Schlüssel mit Typ, Empfehlung, Gruppe, Grenzen - für die Einstellungen-Seite (P8)."""
    return schema.describe()


def _export(include_secrets: bool) -> dict:
    data = settings.get_all(mask_secrets=False)
    data.pop(ROLE_KEY, None)          # Rolle gehört zum Gerät, nicht in die Sicherung
    omitted = []
    if not include_secrets:
        for key in schema.SECRET_KEYS:
            if data.pop(key, None):
                omitted.append(key)
    return {"nightmarecatcher_settings": data, "floor_map": repo_unifi.floor_entries(),
            "secrets_included": include_secrets, "secrets_omitted": sorted(omitted),
            "exported_at": time.time(), "app_version": APP_VERSION}


@route("GET", "settings/export")
def export_settings() -> dict:
    """Sicherung OHNE Zugangsdaten (Passwörter, Tokens, Schlüssel fehlen; secrets_omitted
    nennt die gesetzten). Mit Zugangsdaten nur per POST und ausdrücklicher Bestätigung."""
    return _export(include_secrets=False)


@route("POST", "settings/export")
def export_settings_with_secrets(payload: dict = Body(default={})):
    """Sicherung inkl. Zugangsdaten im Klartext (Konzept 2.1, Regel 4): nur mit
    {"include_secrets": true, "confirm": true}. Datei sorgsam aufbewahren."""
    if payload.get("include_secrets") is not True:
        return _export(include_secrets=False)
    if payload.get("confirm") is not True:
        return JSONResponse(status_code=400, content={
            "detail": "Export mit Zugangsdaten im Klartext muss ausdrücklich bestätigt werden (confirm: true).",
            "code": "confirm_required"})
    return _export(include_secrets=True)


@route("POST", "settings/import")
def import_settings(payload: dict = Body(...)):
    data = payload.get("nightmarecatcher_settings")
    if not isinstance(data, dict):
        return {"success": False, "message": "Keine gültige NightmareCatcher-Sicherungsdatei."}
    known = {k: v for k, v in data.items() if k in schema.BY_KEY and k != ROLE_KEY}
    try:
        settings.update(known)
    except SettingsError as e:
        return _settings_error(e)
    floor_map = payload.get("floor_map")
    if isinstance(floor_map, dict):
        for mac, entry in floor_map.items():
            if isinstance(entry, dict):
                repo_unifi.set_floor(mac, entry.get("floor") or None, source=entry.get("source") or "manual")
    return {"success": True, "message": f"{len(known)} Einstellung(en) importiert. Seite neu laden, um sie zu sehen."}


@route("PUT", "floor-map")
def update_floor_map(payload: dict = Body(...)) -> dict:
    # GUI-Änderungen sind immer manuell und übersteuern die Automatik.
    for mac, floor in payload.items():
        repo_unifi.set_floor(mac, floor or None, source="manual")
    return {"status": "ok"}


SERVICE_AUTOSTART = {"supported": False, "enabled": True, "service": True,
                     "detail": "Läuft als Windows-Dienst und startet mit Windows, auch ohne Anmeldung."}


@route("GET", "autostart")
def get_autostart() -> dict:
    from nc.core import runtime
    if runtime.is_service():   # Run-Key des Dienstkontos wäre wirkungslos (P16)
        return dict(SERVICE_AUTOSTART)
    return {"supported": autostart.is_supported(), "enabled": autostart.is_enabled(AUTOSTART_NAME)}


@route("PUT", "autostart")
def set_autostart(payload: dict = Body(...)) -> dict:
    from nc.core import runtime
    if runtime.is_service():
        return dict(SERVICE_AUTOSTART)
    enabled = autostart.set_enabled(AUTOSTART_NAME, bool(payload.get("enabled")))
    return {"supported": autostart.is_supported(), "enabled": enabled}


@route("GET", "status", protected=False, response_model=AdminStatusOut)
def admin_status(request: Request) -> AdminStatusOut:
    from nc.core import capabilities, session
    return AdminStatusOut(password_set=auth.has_password(), local=auth.is_local(request),
                          agent_token_set=bool(settings.get("agent_token")),
                          session=auth.is_local(request) and session.request_has_session(request),
                          stage=capabilities.stage())


@route("PUT", "password", response_model=ResultOut)
def set_admin_password(payload: dict = Body(...)) -> ResultOut:
    password = str(payload.get("password") or "")
    if password and len(password) < 6:
        return ResultOut(success=False, message="Das Passwort muss mindestens 6 Zeichen lang sein.")
    auth.set_password(password or None)
    return ResultOut(success=True, message="Admin-Passwort gespeichert." if password else "Admin-Passwort entfernt.")


@route("GET", "loops", response_model=list[LoopStatus])
def loops() -> list[dict]:
    """Zustand der Hintergrund-Loops (läuft, Neustarts, letzter Fehler)."""
    return loop_status()


@route("POST", "test/mail", response_model=ResultOut)
async def test_mail(payload: dict = Body(default={})) -> ResultOut:
    saved = settings.get_all(mask_secrets=False)
    s = dict(saved)
    for key, value in payload.items():
        if key in schema.BY_KEY and value not in (None, ""):
            try:
                s[key] = schema.coerce(key, value)
            except ValueError:
                return ResultOut(success=False, message=f"Ungültiger Wert für {key}.")
    # Gespeichertes Passwort nur an den gespeicherten SMTP-Server schicken - gleicher Port und
    # STARTTLS nicht abgeschaltet (sonst ginge es im Klartext oder an einen anderen Dienst).
    if not payload.get("mail_password") and (s["mail_smtp_host"] != saved["mail_smtp_host"]
                                              or s["mail_username"] != saved["mail_username"]
                                              or int(s["mail_smtp_port"]) != int(saved["mail_smtp_port"])
                                              or (saved["mail_use_tls"] and not s["mail_use_tls"])):
        s["mail_password"] = ""
    if not s["mail_smtp_host"] or not s["mail_to"]:
        return ResultOut(success=False, message="SMTP-Server und Empfängeradresse erforderlich.")
    try:
        await asyncio.to_thread(mailer.send_mail, s, "NightmareCatcher: Test-Mail",
                                "Diese Test-Mail bestätigt, dass der Mail-Versand der NightmareCatcher "
                                "korrekt eingerichtet ist.")
        return ResultOut(success=True, message=f"Test-Mail an {s['mail_to']} versendet.")
    except Exception as e:  # noqa: BLE001
        return ResultOut(success=False, message=f"Versand fehlgeschlagen: {str(e) or type(e).__name__}")


_last_unifi_test_ts: float = 0.0


@route("POST", "test/unifi", response_model=UnifiTestOut)
async def test_unifi(payload: dict = Body(default={})) -> UnifiTestOut:
    """Prüft die alte API (Login mit Nutzer/Passwort) und - falls ein API-Key gesetzt ist - die
    Integration API getrennt. Gespeicherte Geheimnisse gehen nur an den gespeicherten Controller."""
    # Jeder Test ist ein echter Login - zu schnelles Wiederholen löst das Rate-Limit des Controllers aus.
    global _last_unifi_test_ts
    now = time.time()
    if now - _last_unifi_test_ts < 30:
        return UnifiTestOut(success=False, message=f"Bitte {int(30 - (now - _last_unifi_test_ts))} s warten - zu "
                                                   f"häufige Login-Versuche lösen das Rate-Limit des Controllers aus.")
    _last_unifi_test_ts = now

    saved = settings.get_all(mask_secrets=False)
    url = payload.get("unifi_controller_url") or saved["unifi_controller_url"]
    username = payload.get("unifi_username") or saved["unifi_username"]
    verify_ssl = saved["unifi_verify_ssl"]
    if payload.get("unifi_verify_ssl") not in (None, ""):
        try:
            verify_ssl = schema.coerce("unifi_verify_ssl", payload["unifi_verify_ssl"])
        except ValueError:
            pass
    # Gespeicherte Geheimnisse nur an den gespeicherten Controller - und nicht, wenn die
    # Zertifikatsprüfung für den Test abgeschaltet wird (sonst abgreifbar per Man-in-the-Middle).
    same_controller = (url.rstrip("/") == (saved["unifi_controller_url"] or "").rstrip("/")
                       and not (saved["unifi_verify_ssl"] and not verify_ssl))
    password = payload.get("unifi_password")
    if not password and same_controller and username == saved["unifi_username"]:
        # Gespeichertes Passwort nur für den gespeicherten Controller verwenden.
        password = saved["unifi_password"]
    api_key = payload.get("unifi_api_key")
    if not api_key and same_controller:
        api_key = saved["unifi_api_key"]          # gespeicherter Key ebenso nur für den gespeicherten Controller
    site = payload.get("unifi_site") or saved["unifi_site"]

    legacy = await _test_unifi_legacy(url, username, password, site, verify_ssl)
    integration = await _test_unifi_integration(url, api_key, site, verify_ssl)
    tested = [p for p in (legacy, integration) if not p.skipped]
    success = bool(tested) and all(p.success for p in tested)
    if not tested:
        message = legacy.message
    else:
        message = " · ".join(f"{name}: {p.message}" for name, p in (("Alte API", legacy), ("API-Key", integration))
                             if not p.skipped)
    return UnifiTestOut(success=success, message=message, legacy=legacy, integration=integration)


async def _test_unifi_legacy(url: str, username: str, password: str, site: str, verify_ssl: bool) -> UnifiTestPart:
    if not url or not username or not password:
        return UnifiTestPart(success=False, skipped=True,
                             message="Controller-URL, Nutzername und Passwort erforderlich (bei geänderter URL "
                                     "oder geändertem Nutzer das Passwort neu eingeben).")
    client = UnifiClient(url, username, password, site=site, verify_ssl=verify_ssl)
    try:
        devices = await client.get_devices()
        return UnifiTestPart(success=True, message=f"Verbindung erfolgreich, {len(devices)} Gerät(e) gefunden.")
    except Exception as e:  # noqa: BLE001
        return UnifiTestPart(success=False, message=f"Verbindung fehlgeschlagen: {str(e) or type(e).__name__}")
    finally:
        await client.close()


async def _test_unifi_integration(url: str, api_key: str, site: str, verify_ssl: bool) -> UnifiTestPart:
    if not url or not api_key:
        return UnifiTestPart(success=False, skipped=True,
                             message="Kein API-Key gesetzt (bei geänderter URL den Key neu eingeben).")
    client = IntegrationClient(url, api_key, site=site, verify_ssl=verify_ssl)
    try:
        devices = await client.get_devices()
        return UnifiTestPart(success=True, message=f"Integration API erreichbar, {len(devices)} Gerät(e) gefunden.")
    except Exception as e:  # noqa: BLE001
        return UnifiTestPart(success=False, message=f"Integration API fehlgeschlagen: {str(e) or type(e).__name__}")
    finally:
        await client.close()
