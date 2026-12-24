"""Otel Kurulum Formu (/kurulum) arka ucu — doğrulama, yerel yedek ve Telegram dosya teslimi.

Otel sahibi `/kurulum` sayfasını doldurup gönderdiğinde:
1. Form verisi yapısal JSON olarak `submissions/` klasörüne kaydedilir.
2. Telegram üzerinden yöneticiye (`ADMIN_CHAT_ID`):
   - Okunaklı özet mesaj (`sendMessage`),
   - Yapısal `.json` kurulum dosyası (`sendDocument`),
   - Doğrudan yüklenen fotoğraf varsa kategori klasörlerine ayrılmış `.zip` paketi (`sendDocument`)
   anında iletilir. Böylece Railway konteyneri yeniden başlasa bile hiçbir veri kaybolmaz.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import os
import re
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import requests
import urllib3

from config import CONFIG

log = logging.getLogger("otel_demo.onboarding")
_VERIFY_SSL = os.getenv("HOTELRUNNER_VERIFY_SSL", "1") != "0"
if not _VERIFY_SSL:
    urllib3.disable_warnings()

_SUBMISSIONS_DIR = Path(__file__).resolve().parent / "submissions"
_TIMEOUT = 25

_TR_SLUG_MAP = str.maketrans("şŞıİüÜöÖçÇğĞ", "sSiIuUoOcCgG")

_PHOTO_FOLDER_MAP = {
    "rooms": "01_Odalar",
    "beach_pool": "02_Plaj_ve_Havuz",
    "dining": "03_Restoran_ve_Kahvalti",
    "spa": "04_SPA_ve_Hamam",
    "exterior": "05_Dis_Mekan_ve_Bahce",
    "events": "06_Etkinlik_ve_Ozel_Gunler",
}


def _now_tr() -> datetime:
    try:
        return datetime.now(ZoneInfo("Europe/Istanbul"))
    except Exception:
        return datetime.now()


def _slugify(text: str, fallback: str = "otel") -> str:
    cleaned = (text or "").translate(_TR_SLUG_MAP).lower()
    cleaned = re.sub(r"[^a-z0-9]+", "_", cleaned).strip("_")
    return cleaned[:48] or fallback


def _safe_filename(name: str, idx: int) -> str:
    base = Path(name or f"foto_{idx}.jpg").name
    base = base.translate(_TR_SLUG_MAP)
    base = re.sub(r"[^a-zA-Z0-9._-]+", "_", base).strip("._")
    if not base:
        base = f"foto_{idx}.jpg"
    if "." not in base:
        base += ".jpg"
    return base[:64]


def _build_photos_zip(photos: list[dict[str, Any]]) -> tuple[bytes | None, int]:
    """Base64 görselleri kategori klasörleri altında bellek içi ZIP'e paketler."""
    if not photos:
        return None, 0

    buf = io.BytesIO()
    added = 0
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for idx, item in enumerate(photos[:30], 1):
            data_url = str(item.get("data_url") or "")
            if not data_url:
                continue
            raw_b64 = data_url.split(",", 1)[1] if "," in data_url else data_url
            try:
                img_bytes = base64.b64decode(raw_b64, validate=False)
            except Exception:
                continue
            if not img_bytes or len(img_bytes) > 6 * 1024 * 1024:
                continue
            cat = str(item.get("category") or "other")
            folder = _PHOTO_FOLDER_MAP.get(cat, "07_Diger")
            label_part = _slugify(str(item.get("label") or ""), fallback="")
            fname = _safe_filename(str(item.get("filename") or f"foto_{idx}.jpg"), idx)
            if label_part:
                fname = f"{label_part}_{fname}"
            zf.writestr(f"{folder}/{idx:02d}_{fname}", img_bytes)
            added += 1

    if added == 0:
        return None, 0
    return buf.getvalue(), added


def _build_summary_text(payload: dict[str, Any], submission_id: str, photo_count: int) -> str:
    identity = payload.get("identity") or {}
    policies = payload.get("policies") or {}
    rooms = payload.get("rooms") or []
    events = [e for e in (payload.get("special_events") or []) if e.get("enabled")]
    media = payload.get("media") or {}

    hotel_name = (identity.get("hotel_name") or "İsimsiz Otel").strip()
    contact_person = (identity.get("contact_person") or identity.get("escalation_contact") or "Belirtilmedi").strip()
    phone = (identity.get("phone") or identity.get("whatsapp") or "Belirtilmedi").strip()
    instagram = (identity.get("instagram") or "-").strip()
    pms = (identity.get("pms") or "Belirtilmedi").strip()
    drive_link = (media.get("drive_link") or "").strip()

    lines = [
        "🆕 YENİ OTEL KURULUM FORMU GELDİ",
        f"🏨 Otel: {hotel_name}",
        f"🆔 Kayıt No: {submission_id}",
        f"👤 Yetkili: {contact_person}",
        f"📞 Telefon/WA: {phone}",
        f"📱 Instagram: {instagram}",
        f"🔌 Rezervasyon Sistemi: {pms}",
        f"🛏️ Oda Tipi Sayısı: {len(rooms)}",
        f"🎉 Aktif Özel Gün Etkinliği: {len(events)}",
        f"💍 Evlilik Cüzdanı: {policies.get('marriage_certificate') or 'Belirtilmedi'}",
        f"🐾 Evcil Hayvan: {policies.get('pets') or 'Belirtilmedi'}",
        f"📸 Yüklenen Fotoğraf: {photo_count} adet",
    ]
    if drive_link:
        lines.append(f"🔗 Fotoğraf / Dosya Linki: {drive_link}")
    lines.append("\n📎 Tam yapısal kurulum dosyası (.json) ekte gönderildi.")
    return "\n".join(lines)


def _send_telegram_message(text: str) -> bool:
    if CONFIG.dry_run:
        log.info("[DRY_RUN] Telegram kurulum özeti:\n%s", text)
        return True
    if not CONFIG.telegram_bot_token or not CONFIG.admin_chat_id:
        log.warning("Telegram token veya ADMIN_CHAT_ID eksik; kurulum özeti yalnızca loglandı.")
        return False
    url = f"https://api.telegram.org/bot{CONFIG.telegram_bot_token}/sendMessage"
    try:
        r = requests.post(
            url,
            json={"chat_id": CONFIG.admin_chat_id, "text": text},
            timeout=_TIMEOUT,
            verify=_VERIFY_SSL,
        )
        ok = r.status_code == 200 and r.json().get("ok") is True
        if not ok:
            log.warning("Telegram sendMessage hata: %s %s", r.status_code, r.text[:200])
        return bool(ok)
    except Exception as e:
        log.warning("Telegram sendMessage istisna: %s", e)
        return False


def _send_telegram_document(filename: str, content: bytes, caption: str, mime: str) -> bool:
    if CONFIG.dry_run:
        log.info("[DRY_RUN] Telegram sendDocument: %s (%d byte)", filename, len(content))
        return True
    if not CONFIG.telegram_bot_token or not CONFIG.admin_chat_id:
        return False
    url = f"https://api.telegram.org/bot{CONFIG.telegram_bot_token}/sendDocument"
    try:
        r = requests.post(
            url,
            data={"chat_id": CONFIG.admin_chat_id, "caption": caption[:900]},
            files={"document": (filename, content, mime)},
            timeout=max(_TIMEOUT, 45),
            verify=_VERIFY_SSL,
        )
        ok = r.status_code == 200 and r.json().get("ok") is True
        if not ok:
            log.warning("Telegram sendDocument hata (%s): %s %s", filename, r.status_code, r.text[:200])
        return bool(ok)
    except Exception as e:
        log.warning("Telegram sendDocument istisna (%s): %s", filename, e)
        return False


def check_access_code(provided: str | None) -> bool:
    """ONBOARDING_ACCESS_CODE tanımlıysa eşleşmeyi doğrular; tanımlı değilse serbesttir."""
    expected = (os.getenv("ONBOARDING_ACCESS_CODE") or "").strip()
    if not expected:
        return True
    return (provided or "").strip() == expected


def process_submission(raw_payload: dict[str, Any]) -> dict[str, Any]:
    """Kurulum formunu işler, JSON + ZIP üretir, kaydeder ve Telegram'a yollar."""
    now = _now_tr()
    stamp = now.strftime("%Y%m%d_%H%M%S")

    identity = raw_payload.get("identity") or {}
    hotel_name = (identity.get("hotel_name") or "").strip()
    if not hotel_name:
        raise ValueError("Lütfen en azından otel adını girin.")

    slug = _slugify(hotel_name)
    submission_id = f"KRL-{now.strftime('%Y%m%d-%H%M%S')}"

    photos = list(raw_payload.get("uploaded_photos") or [])
    zip_bytes, photo_count = _build_photos_zip(photos)

    # JSON kaydında dev base64 verilerini çıkarıp yerine temiz fotoğraf manifesti yaz
    clean_payload = {k: v for k, v in raw_payload.items() if k != "uploaded_photos"}
    clean_payload["_meta"] = {
        "submission_id": submission_id,
        "submitted_at": now.isoformat(),
        "schema_version": "otel-kurulum-v1",
        "uploaded_photo_count": photo_count,
        "uploaded_photo_manifest": [
            {
                "category": p.get("category"),
                "label": p.get("label"),
                "filename": p.get("filename"),
            }
            for p in photos[:30]
            if p.get("data_url")
        ],
    }

    json_bytes = json.dumps(clean_payload, ensure_ascii=False, indent=2).encode("utf-8")
    json_filename = f"kurulum_{slug}_{stamp}.json"

    # Yerel yedek (opsiyonel — izin/disk hatasında akışı durdurmaz)
    saved_path: str | None = None
    try:
        _SUBMISSIONS_DIR.mkdir(parents=True, exist_ok=True)
        p = _SUBMISSIONS_DIR / json_filename
        p.write_bytes(json_bytes)
        saved_path = str(p)
        if zip_bytes:
            (_SUBMISSIONS_DIR / f"kurulum_{slug}_{stamp}_fotograflar.zip").write_bytes(zip_bytes)
    except Exception as e:
        log.warning("Yerel kurulum kaydı yazılamadı: %s", e)

    summary_text = _build_summary_text(clean_payload, submission_id, photo_count)
    tg_msg_ok = _send_telegram_message(summary_text)
    tg_json_ok = _send_telegram_document(
        json_filename,
        json_bytes,
        caption=f"🏨 {hotel_name} — Yapısal Kurulum JSON ({submission_id})",
        mime="application/json",
    )
    tg_zip_ok = False
    if zip_bytes:
        tg_zip_ok = _send_telegram_document(
            f"kurulum_{slug}_{stamp}_fotograflar.zip",
            zip_bytes,
            caption=f"📸 {hotel_name} — {photo_count} Fotoğraf ({submission_id})",
            mime="application/zip",
        )

    return {
        "ok": True,
        "submission_id": submission_id,
        "hotel_name": hotel_name,
        "photo_count": photo_count,
        "telegram_notified": tg_msg_ok or tg_json_ok,
        "telegram_json_sent": tg_json_ok,
        "telegram_photos_sent": tg_zip_ok,
        "saved_locally": bool(saved_path),
        "clean_data": clean_payload,
    }
