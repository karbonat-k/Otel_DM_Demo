"""Merkezi yapılandırma: _knowledge/credentials/master.env + proje .env dosyasından yükler.

Otel_DM_Demo: Solen Butik Otel (Mersin Kızkalesi) demo asistanı.
Ana sohbet, ses çevirisi ve görsel okuma tamamen OpenAI üzerinden çalışır.
Personel devir bildirimleri Telegram üzerinden iletilir.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent
MASTER_ENV = PROJECT_ROOT.parent.parent / "_knowledge" / "credentials" / "master.env"
LOCAL_ENV = PROJECT_ROOT / ".env"

if MASTER_ENV.exists():
    load_dotenv(MASTER_ENV)
if LOCAL_ENV.exists():
    load_dotenv(LOCAL_ENV, override=True)


@dataclass(frozen=True)
class Config:
    # --- Otel Kimliği ---
    hotel_name: str
    hotel_phone: str
    hotel_whatsapp: str
    hotel_email: str
    hotel_website: str
    # --- OpenAI (Sohbet + Ses + Görsel) ---
    openai_api_key: str | None
    agent_model: str
    transcribe_model: str
    vision_model: str
    vision_max_mb: int
    # --- Telegram (Personel Bildirimi / Escalation) ---
    telegram_bot_token: str | None
    admin_chat_id: str | None
    # --- iPhone / iCloud Takvim Uyarısı (Acil Fren Bildirimi) ---
    icloud_calendar_email: str | None
    icloud_app_password: str | None
    icloud_calendar_name: str
    # --- iPhone Yüksek Sesli Acil Alarm (Bark Critical Alerts) ---
    bark_alert_url: str | None
    # --- ManyChat & Supabase (Aşama 2 ve 3 için hazır, opsiyonel) ---
    manychat_token: str | None
    supabase_url: str | None
    supabase_service_key: str | None
    # --- Medya & Coalesce ---
    media_probe_timeout: float
    coalesce_initial_ms: int
    coalesce_straggler_ms: int
    coalesce_max_iter: int
    coalesce_pool_size: int
    # --- Davranış ---
    history_window: int
    dry_run: bool
    # --- Spam & Trol Koruma (Guard) ---
    guard_enabled: bool
    guard_max_message_chars: int
    guard_user_per_minute: int
    guard_user_daily_limit: int
    guard_media_audio_daily: int
    guard_media_image_daily: int
    guard_troll_strikes: int
    guard_mute_hours: int
    guard_global_daily_limit: int

    @staticmethod
    def from_env() -> "Config":
        return Config(
            hotel_name=os.getenv("HOTEL_NAME", "Solen Butik Otel"),
            hotel_phone=os.getenv("HOTEL_PHONE", "+90 506 386 53 50"),
            hotel_whatsapp=os.getenv("HOTEL_WHATSAPP", "+90 506 386 53 50"),
            hotel_email=os.getenv("HOTEL_EMAIL", "info@solenbutikotel.com"),
            hotel_website=os.getenv("HOTEL_WEBSITE", "https://www.solenbutikotel.com"),
            openai_api_key=os.getenv("OPENAI_API_KEY"),
            agent_model=os.getenv("HOTEL_AGENT_MODEL", "gpt-4.1-mini"),
            transcribe_model=os.getenv("HOTEL_TRANSCRIBE_MODEL", "gpt-4o-mini-transcribe"),
            vision_model=os.getenv("HOTEL_VISION_MODEL", "gpt-4o-mini"),
            vision_max_mb=int(os.getenv("HOTEL_VISION_MAX_MB", "8")),
            telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN"),
            admin_chat_id=os.getenv("ADMIN_CHAT_ID"),
            icloud_calendar_email=os.getenv("ICLOUD_CALENDAR_EMAIL"),
            icloud_app_password=os.getenv("ICLOUD_APP_PASSWORD"),
            icloud_calendar_name=os.getenv("ICLOUD_CALENDAR_NAME", ""),
            bark_alert_url=os.getenv("BARK_ALERT_URL"),
            manychat_token=os.getenv("MANYCHAT_API_TOKEN") or os.getenv("CAM_MANYCHAT_TOKEN"),
            supabase_url=os.getenv("SUPABASE_URL"),
            supabase_service_key=os.getenv("SUPABASE_SERVICE_ROLE_KEY"),
            media_probe_timeout=float(os.getenv("HOTEL_MEDIA_PROBE_TIMEOUT", "5")),
            coalesce_initial_ms=int(os.getenv("COALESCE_INITIAL_MS", "2500")),
            coalesce_straggler_ms=int(os.getenv("COALESCE_STRAGGLER_MS", "1200")),
            coalesce_max_iter=int(os.getenv("COALESCE_MAX_ITER", "4")),
            coalesce_pool_size=int(os.getenv("COALESCE_POOL_SIZE", "16")),
            history_window=int(os.getenv("HOTEL_HISTORY_WINDOW", "20")),
            dry_run=os.getenv("HOTEL_DRY_RUN", "0") == "1",
            guard_enabled=os.getenv("GUARD_ENABLED", "1") != "0",
            guard_max_message_chars=int(os.getenv("GUARD_MAX_MESSAGE_CHARS", "800")),
            guard_user_per_minute=int(os.getenv("GUARD_USER_PER_MINUTE", "6")),
            guard_user_daily_limit=int(os.getenv("GUARD_USER_DAILY_LIMIT", "50")),
            guard_media_audio_daily=int(os.getenv("GUARD_MEDIA_AUDIO_DAILY", "5")),
            guard_media_image_daily=int(os.getenv("GUARD_MEDIA_IMAGE_DAILY", "5")),
            guard_troll_strikes=int(os.getenv("GUARD_TROLL_STRIKES", "3")),
            guard_mute_hours=int(os.getenv("GUARD_MUTE_HOURS", "24")),
            guard_global_daily_limit=int(os.getenv("GUARD_GLOBAL_DAILY_LIMIT", "2000")),
        )


CONFIG = Config.from_env()

