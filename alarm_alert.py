"""iPhone sesli acil alarm modülü (Bark — Apple Critical Alerts).

Günlük 2.000 mesaj acil freni devreye girdiğinde iPhone'da sessiz modu ve
Rahatsız Etme modunu aşarak 30 saniye boyunca yüksek sesle alarm çalar.
"""

from __future__ import annotations

import logging
import os
from urllib.parse import urlparse

import requests

from config import CONFIG

log = logging.getLogger("otel_demo.alarm_alert")
_VERIFY_SSL = os.getenv("HOTELRUNNER_VERIFY_SSL", "1") != "0"
_TIMEOUT = 15


def _normalize_endpoint(raw: str | None) -> str | None:
    """Kullanıcının Bark uygulamasından kopyaladığı adresi veya anahtarı temiz POST ucuna çevirir."""
    val = (raw or "").strip()
    if not val:
        return None
    if val.startswith(("http://", "https://")):
        parsed = urlparse(val)
        segments = [seg for seg in parsed.path.split("/") if seg]
        if not segments:
            return None
        key = segments[0]
        return f"{parsed.scheme}://{parsed.netloc}/{key}"
    # Yalnızca cihaz anahtarı yapıştırıldıysa
    key = val.strip("/").split("/")[0]
    if not key:
        return None
    return f"https://api.day.app/{key}"


def is_configured() -> bool:
    return bool(_normalize_endpoint(CONFIG.bark_alert_url))


def send_alarm(title: str, detail: str) -> bool:
    """iPhone'da 30 sn süren yüksek sesli kritik alarm çalar."""
    if CONFIG.dry_run:
        log.info("[DRY_RUN] iPhone sesli alarm: %s — %s", title, detail)
        return True
    endpoint = _normalize_endpoint(CONFIG.bark_alert_url)
    if not endpoint:
        log.info("BARK_ALERT_URL tanımlı değil; iPhone sesli alarm atlandı.")
        return False

    payload = {
        "title": f"🚨 {CONFIG.hotel_name}: {title}",
        "body": detail,
        "level": "critical",
        "sound": "alarm",
        "call": "1",
        "volume": "10",
        "isArchive": "1",
    }
    try:
        r = requests.post(
            endpoint,
            json=payload,
            headers={"Content-Type": "application/json; charset=utf-8"},
            timeout=_TIMEOUT,
            verify=_VERIFY_SSL,
        )
        ok = r.status_code == 200 and (r.json().get("code") == 200)
        if ok:
            log.info("iPhone sesli alarm gönderildi.")
        else:
            log.warning("iPhone sesli alarm hatası: %s %s", r.status_code, r.text[:200])
        return bool(ok)
    except Exception as e:
        log.warning("iPhone sesli alarm bağlantı hatası: %s", e)
        return False
