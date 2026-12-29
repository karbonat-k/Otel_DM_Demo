"""iPhone / iCloud Takvim (CalDAV) anlık uyarı modülü.

Günlük 2.000 mesaj acil freni aşıldığında kullanıcının iPhone'undaki Apple Takvim'e
hemen 2 dakika sonrası için alarmlı bir uyarı kaydı ekler. iCloud Push ile telefona
anında bildirim düşer.

Ekstra paket gerektirmez; yalnızca requests + standart XML kütüphanesi kullanır.
"""

from __future__ import annotations

import logging
import os
import threading
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin

import requests

from config import CONFIG

log = logging.getLogger("otel_demo.calendar_alert")
_VERIFY_SSL = os.getenv("HOTELRUNNER_VERIFY_SSL", "1") != "0"
_TIMEOUT = 15
_ICLOUD_ROOT = "https://caldav.icloud.com/"

_DAV_NS = "DAV:"
_CALDAV_NS = "urn:ietf:params:xml:ns:caldav"

_CACHE_LOCK = threading.Lock()
_CACHED_CALENDAR_URL: str | None = None


def is_configured() -> bool:
    return bool((CONFIG.icloud_calendar_email or "").strip() and (CONFIG.icloud_app_password or "").strip())


def verify_connection() -> dict:
    """iCloud bilgilerinin gerçekten oturum açabildiğini salt-okunur doğrular (etkinlik eklemez)."""
    if not is_configured():
        return {"ok": False, "reason": "missing_config"}
    try:
        _discover_calendar_url(force_refresh=True)
        return {"ok": True}
    except requests.HTTPError as e:
        code = e.response.status_code if e.response is not None else 0
        return {"ok": False, "reason": f"http_{code}"}
    except Exception as e:
        return {"ok": False, "reason": type(e).__name__}


def _auth() -> tuple[str, str]:
    return (
        (CONFIG.icloud_calendar_email or "").strip(),
        (CONFIG.icloud_app_password or "").strip(),
    )


def _propfind(url: str, depth: str, body: str) -> requests.Response:
    headers = {
        "Depth": depth,
        "Content-Type": "application/xml; charset=utf-8",
        "User-Agent": "SolenOtelAlert/1.0",
    }
    r = requests.request(
        "PROPFIND",
        url,
        auth=_auth(),
        headers=headers,
        data=body.encode("utf-8"),
        timeout=_TIMEOUT,
        verify=_VERIFY_SSL,
        allow_redirects=True,
    )
    r.raise_for_status()
    return r


def _find_href(xml_text: str, tag_local: str) -> str | None:
    root = ET.fromstring(xml_text)
    for elem in root.iter():
        if elem.tag.endswith(f"}}{tag_local}") or elem.tag == tag_local:
            for child in elem.iter():
                if (child.tag.endswith("}href") or child.tag == "href") and (child.text or "").strip():
                    return child.text.strip()
    return None


def _pick_vevent_calendar(xml_text: str, base_url: str, preferred_name: str = "") -> str | None:
    root = ET.fromstring(xml_text)
    candidates: list[tuple[str, str]] = []
    pref_low = (preferred_name or "").strip().lower()

    for resp in root.iter(f"{{{_DAV_NS}}}response"):
        href_el = resp.find(f"{{{_DAV_NS}}}href")
        if href_el is None or not (href_el.text or "").strip():
            continue
        href = href_el.text.strip()
        full_url = urljoin(base_url, href)

        # Takvim koleksiyonu mu?
        is_calendar = False
        for rt in resp.iter(f"{{{_DAV_NS}}}resourcetype"):
            if rt.find(f"{{{_CALDAV_NS}}}calendar") is not None:
                is_calendar = True
                break
        if not is_calendar:
            continue

        # VEVENT destekliyor mu? (Hatırlatıcılar yalnızca VTODO destekler, onları atla)
        comp_names: list[str] = []
        for comp in resp.iter(f"{{{_CALDAV_NS}}}comp"):
            name = (comp.attrib.get("name") or "").upper()
            if name:
                comp_names.append(name)
        if comp_names and "VEVENT" not in comp_names:
            continue

        # Inbox/outbox/notification yollarını atla
        low_href = href.lower()
        if any(skip in low_href for skip in ("/inbox", "/outbox", "/notification")):
            continue

        disp_el = resp.find(f".//{{{_DAV_NS}}}displayname")
        disp = (disp_el.text or "").strip() if disp_el is not None else ""
        candidates.append((disp, full_url))

    if not candidates:
        return None
    if pref_low:
        for disp, url in candidates:
            if disp.lower() == pref_low:
                return url
    # Öncelik: varsayılan ev/takvim adları, yoksa ilk VEVENT takvimi
    for disp, url in candidates:
        if disp.lower() in ("home", "ev", "takvim", "calendar", "personal", "kişisel", "kisisel"):
            return url
    return candidates[0][1]


def _discover_calendar_url(force_refresh: bool = False) -> str:
    global _CACHED_CALENDAR_URL
    with _CACHE_LOCK:
        if _CACHED_CALENDAR_URL and not force_refresh:
            return _CACHED_CALENDAR_URL

    # 1. Principal URL bul
    body_principal = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<d:propfind xmlns:d="DAV:">'
        '  <d:prop><d:current-user-principal/></d:prop>'
        '</d:propfind>'
    )
    r1 = _propfind(_ICLOUD_ROOT, "0", body_principal)
    principal_href = _find_href(r1.text, "current-user-principal")
    if not principal_href:
        raise RuntimeError("iCloud principal bulunamadı.")
    principal_url = urljoin(r1.url, principal_href)

    # 2. Calendar home URL bul
    body_home = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
        '  <d:prop><c:calendar-home-set/></d:prop>'
        '</d:propfind>'
    )
    r2 = _propfind(principal_url, "0", body_home)
    home_href = _find_href(r2.text, "calendar-home-set")
    if not home_href:
        raise RuntimeError("iCloud takvim ana klasörü bulunamadı.")
    home_url = urljoin(r2.url, home_href)

    # 3. VEVENT destekleyen ana takvimi seç
    body_list = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
        '  <d:prop>'
        '    <d:resourcetype/>'
        '    <d:displayname/>'
        '    <c:supported-calendar-component-set/>'
        '  </d:prop>'
        '</d:propfind>'
    )
    r3 = _propfind(home_url, "1", body_list)
    cal_url = _pick_vevent_calendar(r3.text, r3.url, CONFIG.icloud_calendar_name)
    if not cal_url:
        raise RuntimeError("iCloud hesabında etkinlik eklenebilir takvim bulunamadı.")

    if not cal_url.endswith("/"):
        cal_url += "/"
    with _CACHE_LOCK:
        _CACHED_CALENDAR_URL = cal_url
    return cal_url


def _escape_ics(text: str) -> str:
    return (
        (text or "")
        .replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
    )


def build_alert_ics(title: str, detail: str, now_utc: datetime | None = None) -> tuple[str, str]:
    """iPhone'da anında bildirim çalacak Apple uyumlu RFC 5545 .ics içeriği üretir."""
    now = now_utc or datetime.now(timezone.utc)
    # iCloud Push senkronizasyon payı için etkinliği 3 dk sonraya koy; alarm 2 dk ve 3 dk sonra çalar
    dtstart = now + timedelta(minutes=3)
    dtend = dtstart + timedelta(minutes=15)
    uid = f"solen-guard-{uuid.uuid4().hex}@solenbutikotel"
    alarm1_uid = str(uuid.uuid4()).upper()
    alarm2_uid = str(uuid.uuid4()).upper()
    fmt = "%Y%m%dT%H%M%SZ"

    summary = _escape_ics(f"⚠️ {CONFIG.hotel_name}: {title}")
    desc = _escape_ics(detail)

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//SolenButikOtel//GuardAlert//TR",
        "CALSCALE:GREGORIAN",
        "BEGIN:VEVENT",
        f"UID:{uid}",
        f"DTSTAMP:{now.strftime(fmt)}",
        f"DTSTART:{dtstart.strftime(fmt)}",
        f"DTEND:{dtend.strftime(fmt)}",
        f"SUMMARY:{summary}",
        f"DESCRIPTION:{desc}",
        "STATUS:CONFIRMED",
        "BEGIN:VALARM",
        f"X-WR-ALARMUID:{alarm1_uid}",
        f"UID:{alarm1_uid}",
        "ACTION:DISPLAY",
        f"DESCRIPTION:{summary}",
        "TRIGGER:-PT1M",
        "END:VALARM",
        "BEGIN:VALARM",
        f"X-WR-ALARMUID:{alarm2_uid}",
        f"UID:{alarm2_uid}",
        "ACTION:DISPLAY",
        f"DESCRIPTION:{summary}",
        "TRIGGER:PT0S",
        "END:VALARM",
        "END:VEVENT",
        "END:VCALENDAR",
        "",
    ]
    return uid, "\r\n".join(lines)


def send_alert(title: str, detail: str) -> bool:
    """iCloud Takvim'e anlık alarmlı uyarı etkinliği ekler."""
    if CONFIG.dry_run:
        log.info("[DRY_RUN] iCloud Takvim uyarısı: %s — %s", title, detail)
        return True
    if not is_configured():
        log.info("iCloud Takvim bilgileri tanımlı değil; takvim uyarısı atlandı.")
        return False

    uid, ics_body = build_alert_ics(title, detail)
    for attempt in range(2):
        try:
            cal_url = _discover_calendar_url(force_refresh=(attempt > 0))
            event_url = f"{cal_url}{uid}.ics"
            r = requests.put(
                event_url,
                auth=_auth(),
                headers={
                    "Content-Type": "text/calendar; charset=utf-8",
                    "User-Agent": "SolenOtelAlert/1.0",
                },
                data=ics_body.encode("utf-8"),
                timeout=_TIMEOUT,
                verify=_VERIFY_SSL,
            )
            if r.status_code in (200, 201, 204):
                log.info("iCloud Takvim uyarısı eklendi (uid=%s)", uid)
                return True
            if r.status_code in (404, 410) and attempt == 0:
                continue
            log.warning("iCloud Takvim PUT hatası: %s %s", r.status_code, r.text[:200])
            return False
        except Exception as e:
            log.warning("iCloud Takvim bağlantı hatası (deneme %d): %s", attempt + 1, e)
            if attempt == 0:
                continue
    return False

