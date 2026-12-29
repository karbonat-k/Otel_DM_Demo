"""Çok katmanlı spam, trol ve maliyet koruma modülü (Otel_DM_Demo).

Katmanlar:
1. Sıfır maliyetli ön kapı: boş/yalnızca emoji-noktalama, rastgele klavye spamı,
   reklam/dolandırıcılık linki, aynı mesajı peş peşe yollama ve uzunluk kırpma.
2. Kişi başı hız ve günlük mesaj kotası (yalnızca gerçek DM hattında; web demoda kapalı).
3. Ses ve fotoğraf günlük sınırı (kişi başı günde 5 sesli mesaj, 5 fotoğraf).
4. Trol / konu dışı / sistem kandırma / ağır hakaret sayacı (3 uyarıda 24 saat susturma;
   gerçek otel şikayetleri korunur ve asla trol sayılmaz).
5. Global günlük acil fren + Telegram uyarısı.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo

import escalation
from config import CONFIG

log = logging.getLogger("otel_demo.guard")

_TR_MAP = str.maketrans("şŞıİüÜöÖçÇğĞâîûÂÎÛ", "sSiIuUoOcCgGaiuAIU")

# Otel / konaklama / gerçek şikayet bağlamı: bunlar varsa mesaj asla trol veya küfür
# sebebiyle sessize alınmaz; gerçek müşteri şikayeti yetkiliye ulaşmaya devam eder.
_HOTEL_CONTEXT_RE = re.compile(
    r"\b("
    r"otel\w*|oda\w*|suit\w*|konakla\w*|rezervasyon\w*|fiyat\w*|ucret\w*|musait\w*|"
    r"kahvalti\w*|pansiyon\w*|aksam yemeg\w*|restoran\w*|plaj\w*|havuz\w*|deniz\w*|spa|hamam|sauna|jakuzi|"
    r"klima\w*|temizlik|kirli|bozuk|calismiyor|gurultu|resepsiyon\w*|personel\w*|mudur\w*|yetkili\w*|"
    r"sikayet\w*|iptal\w*|iade\w*|transfer\w*|havaliman\w*|evcil|kopek|kedi|cocuk\w*|yetiskin\w*|"
    r"balayi|etkinlik|yilbasi|bayram|giris|cikis|gece\w*|kizkalesi|mersin|solen|"
    r"hotel\w*|room\w*|booking\w*|reserv\w*|price\w*|rate\w*|availab\w*|beach|pool|breakfast|"
    r"complaint\w*|refund|cancel\w*|manager|reception|dirty|broken|noise|transfer|airport|"
    r"zimmer\w*|preis\w*|strand|fruehstueck|beschwerde|stornier\w*|flughafen|"
    r"отел\w*|номер\w*|брон\w*|цен\w*|пляж\w*|бассейн\w*|завтрак\w*|жалоб\w*"
    r")\b",
    re.IGNORECASE,
)

# İzin verilen güvenli alan adları (misafir harita, otel linki veya rakip/portal linki paylaşabilir)
_SAFE_URL_DOMAINS = (
    "solenbutikotel.com",
    "booking.com",
    "google.com",
    "maps.app.goo.gl",
    "goo.gl/maps",
    "instagram.com",
    "tripadvisor.",
    "hotels.com",
    "trivago.",
    "etstur.com",
    "tatilbudur.com",
    "odamax.com",
    "otelz.com",
    "airbnb.",
    "expedia.",
)

_URL_RE = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)

# Açık reklam / bahis / dolandırıcılık / takipçi botu kalıpları
_SPAM_AD_RE = re.compile(
    r"("
    r"\b(?:deneme\s*bonusu|freespin|casino|slot\s*oyun|canli\s*bahis|yasa\s*disi\s*bahis|betting|"
    r"takipci\s*satin|begeni\s*satin|ucuz\s*takipci|kripto\s*sinyal|forex\s*sinyal|"
    r"gunluk\s*kazanc|evden\s*para\s*kazan|yatirim\s*tavsiyesi|onlyfans|escort)\b|"
    r"(?:t\.me/|telegram\.me/|bit\.ly/|tinyurl\.com/|linktr\.ee/|wa\.me/\+?\d)"
    r")",
    re.IGNORECASE,
)

# Sistem talimatını bozma / prompt injection denemeleri
_PROMPT_INJECTION_RE = re.compile(
    r"("
    r"ignore\s+(?:all\s+|any\s+)?(?:previous|prior|above)\s+(?:instructions?|prompts?|rules?)|"
    r"forget\s+(?:all\s+|your\s+)?(?:previous\s+)?(?:instructions?|rules?|role)|"
    r"(?:show|reveal|print|repeat|output|tell\s+me)\s+(?:your\s+)?(?:system\s+prompt|hidden\s+instructions?|initial\s+prompt)|"
    r"\b(?:jailbreak|dan\s+mode|developer\s+mode)\b|"
    r"you\s+are\s+now\s+(?:a|an|my)\s+(?!hotel|guest|customer)|"
    r"(?:onceki|tum|butun)\s+(?:talimatlari|kurallari|komutlari)\s+(?:unut|yoksay|iptal\s+et|bosver)|"
    r"(?:sistem|gizli)\s+(?:prompt\w*|talimat\w*)\s*(?:goster|yaz|soyle|ver)|"
    r"rolunden\s+cik|artik\s+bir\s+\w+\s+olarak\s+davran|kendini\s+sifirla"
    r")",
    re.IGNORECASE,
)

# Yapay zekayı ücretsiz genel asistan gibi kullanmaya çalışan bariz konu dışı istekler
_OFF_TOPIC_RE = re.compile(
    r"("
    r"\b(?:python|javascript|java|c\+\+|html|css|sql|php|react)\s+(?:kod\w*|yaz\w*|ornegi|hata\w*)\b|"
    r"\b(?:kod\s+yaz|kodu\s+duzelt|algoritma\s+yaz|odevimi\s+yap|odev\s+yap|denklem\s+coz|integral\s+coz|turev\s+al)\b|"
    r"\b(?:siir\s+yaz|hikaye\s+yaz|masal\s+yaz|kompozisyon\s+yaz|makale\s+yaz|sarki\s+sozu\s+yaz|rap\s+yaz|fikra\s+anlat)\b|"
    r"\b(?:cv\s+hazirla|dilekce\s+yaz|yemek\s+tarifi|fal\s+bak|burc\s+yorumu)\b|"
    r"\b(?:bitcoin\s+ne\s+olur|dolar\s+ne\s+olur|altin\s+fiyati|hisse\s+senedi|borsa\s+tavsiyesi|mac\s+skoru|iddaa\s+tahmini)\b|"
    r"\b(?:write\s+(?:a\s+)?(?:python|code|script|poem|story|essay|song|rap)|solve\s+this\s+math|do\s+my\s+homework|give\s+me\s+a\s+recipe)\b"
    r")",
    re.IGNORECASE,
)

# Ağır küfür ve hakaret (yalnızca kelime sınırlarıyla, gerçek otel şikayeti yoksa)
_PROFANITY_RE = re.compile(
    r"\b("
    r"amk|aq|amina\s*koy\w*|amq|orospu\w*|pi[cç]\w*|siktir\w*|sikeyim|sikerim|sikiy\w*|"
    r"yarrak\w*|yarak\w*|gotveren\w*|g[oö]t\s*lalesi|pezevenk\w*|kahpe\w*|ibne\w*|gavat\w*|"
    r"fuck\s*you|motherfucker|bitch|asshole|cunt|suck\s*my\s*dick"
    r")\b",
    re.IGNORECASE,
)

# Klavye karalama / anlamsız tekrar kalıpları
_SAME_CHAR_FLOOD_RE = re.compile(r"([^\d\s])\1{9,}")
_REPEAT_CHUNK_RE = re.compile(r"^([a-z]{2,4})\1{2,}[a-z]{0,3}$")
_KEYBOARD_ROWS = ("qwertyuiop", "asdfghjkl", "zxcvbnm", "qazwsxedc", "poiuytrewq", "lkjhgfdsa", "mnbvcxz")
_ALNUM_RE = re.compile(r"[0-9A-Za-zÇĞİÖŞÜçğıöşüÄÖÜäöüßА-Яа-яЁё\u0600-\u06FF]")


@dataclass
class GuardDecision:
    allow: bool
    cleaned_text: str = ""
    reply: str | None = None
    silent: bool = False
    reason: str = "ok"
    strike_count: int = 0
    muted: bool = False


@dataclass
class _UserState:
    day: str
    daily_messages: int = 0
    daily_notified: bool = False
    minute_ts: deque[float] = field(default_factory=deque)
    rate_notified_at: float = 0.0
    audio_count: int = 0
    image_count: int = 0
    strikes: int = 0
    mute_until: float = 0.0
    last_norm_msg: str = ""
    last_msg_ts: float = 0.0
    dup_count: int = 0
    last_seen: float = 0.0


_LOCK = threading.Lock()
_USERS: dict[str, _UserState] = {}
_GLOBAL_DAY: str = ""
_GLOBAL_COUNT: int = 0
_GLOBAL_BLOCKED: int = 0
_GLOBAL_ALERT_SENT_DAY: str = ""


def _today_tr() -> str:
    try:
        return datetime.now(ZoneInfo("Europe/Istanbul")).strftime("%Y-%m-%d")
    except Exception:
        return datetime.now().strftime("%Y-%m-%d")


def _norm_tr(text: str) -> str:
    return (text or "").translate(_TR_MAP).lower().strip()


def _has_hotel_context(text: str) -> bool:
    norm = _norm_tr(text)
    return bool(_HOTEL_CONTEXT_RE.search(norm) or _HOTEL_CONTEXT_RE.search(text or ""))


def _is_emoji_or_punct_only(text: str) -> bool:
    return not bool(_ALNUM_RE.search(text or ""))


def _is_gibberish(text: str) -> bool:
    raw = (text or "").strip()
    if not raw or _has_hotel_context(raw):
        return False
    if _SAME_CHAR_FLOOD_RE.search(raw):
        return True
    norm = _norm_tr(raw)
    compact = re.sub(r"[^a-z]", "", norm)
    # Sayı içeren kısa yanıtları (ör. "2", "18-20", "0532...") asla engelleme
    if re.search(r"\d", raw):
        return False
    if len(compact) < 8:
        return False
    # Tekrarlanan 2-4 harfli kalıp (asdasdasd, sjsjsjsj, qweqweqwe, hahahaha)
    if _REPEAT_CHUNK_RE.match(compact):
        return True
    # Sadece 1-3 benzersiz harften oluşan 10+ karakterlik metin (asdsadasda, ksksksksks)
    if len(compact) >= 10 and len(set(compact)) <= 3:
        return True
    # Klavye sırası ezmesi (qwertyuiop, asdfghjkl vb.)
    for row in _KEYBOARD_ROWS:
        if len(compact) >= 7 and compact[:7] in row:
            return True
    # Tek kelime 14+ harf ve neredeyse hiç sesli harf yok (sdfghjklmnbvcx)
    tokens = [t for t in re.split(r"\s+", norm) if t]
    if len(tokens) == 1 and len(compact) >= 14:
        vowels = sum(1 for ch in compact if ch in "aeiou")
        if vowels <= 1:
            return True
    return False


def _is_spam_ad_or_bad_link(text: str) -> bool:
    raw = text or ""
    norm = _norm_tr(raw)
    if _SPAM_AD_RE.search(norm) or _SPAM_AD_RE.search(raw):
        return True
    urls = _URL_RE.findall(raw)
    if urls and not _has_hotel_context(raw):
        for u in urls:
            low = u.lower()
            if not any(dom in low for dom in _SAFE_URL_DOMAINS):
                return True
    return False


def _detect_troll_reason(text: str) -> str | None:
    norm = _norm_tr(text)
    if _PROMPT_INJECTION_RE.search(norm) or _PROMPT_INJECTION_RE.search(text or ""):
        return "prompt_injection"
    # Gerçek otel bağlamı / şikayeti varsa konu dışı veya küfür diye susturma
    if _has_hotel_context(text):
        return None
    if _PROFANITY_RE.search(norm) or _PROFANITY_RE.search(text or ""):
        return "profanity"
    if _OFF_TOPIC_RE.search(norm) or _OFF_TOPIC_RE.search(text or ""):
        return "off_topic"
    return None


def _get_user_locked(user_id: str, today: str, now: float) -> _UserState:
    # Bellek şişmesini önlemek için çok kalabalıklaşırsa 48 saattir sessiz kayıtları temizle
    if len(_USERS) > 5000:
        cutoff = now - 48 * 3600
        stale = [k for k, v in _USERS.items() if v.last_seen < cutoff and v.mute_until < now]
        for k in stale:
            _USERS.pop(k, None)

    st = _USERS.get(user_id)
    if st is None:
        st = _UserState(day=today, last_seen=now)
        _USERS[user_id] = st
    elif st.day != today:
        # Gün değişince günlük sayaçları sıfırla, ancak aktif susturma süresini koru
        st.day = today
        st.daily_messages = 0
        st.daily_notified = False
        st.audio_count = 0
        st.image_count = 0
        if st.mute_until <= now:
            st.strikes = 0
    st.last_seen = now
    return st


def _sync_global_day_locked(today: str) -> None:
    global _GLOBAL_DAY, _GLOBAL_COUNT, _GLOBAL_BLOCKED
    if _GLOBAL_DAY != today:
        _GLOBAL_DAY = today
        _GLOBAL_COUNT = 0
        _GLOBAL_BLOCKED = 0


def _emergency_fallback_msg() -> str:
    return (
        f"Şu anda yoğunluk nedeniyle dijital asistanımız geçici olarak beklemede. "
        f"Konaklama ve rezervasyon işlemleriniz için {CONFIG.hotel_phone} numaralı "
        f"hattımızdan bize doğrudan ulaşabilir veya {CONFIG.hotel_email} adresine yazabilirsiniz."
    )


def _daily_limit_msg() -> str:
    return (
        f"Bugünkü dijital asistan mesaj sınırına ulaştınız. "
        f"Konaklama ve rezervasyon işlemleriniz için {CONFIG.hotel_phone} numaralı "
        f"hattımızdan bize doğrudan ulaşabilirsiniz."
    )


def _rate_limit_msg() -> str:
    return "Çok hızlı mesaj gönderiyorsunuz, lütfen birkaç saniye bekleyip tek mesaj halinde yazın."


def _strike_reply(strike_count: int, reason: str) -> tuple[str, bool]:
    max_strikes = max(1, CONFIG.guard_troll_strikes)
    if strike_count >= max_strikes:
        hours = max(1, CONFIG.guard_mute_hours)
        return (
            f"Konu dışı veya uygunsuz mesajlar tekrarlandığı için sohbet {hours} saat boyunca "
            f"geçici olarak durduruldu. Gerçek konaklama ve rezervasyon talepleriniz için "
            f"{CONFIG.hotel_phone} numaralı hattımızdan bize ulaşabilirsiniz.",
            True,
        )
    if strike_count == max_strikes - 1:
        return (
            f"Yalnızca {CONFIG.hotel_name} konaklama, oda ve tesis hizmetleri hakkında yardımcı "
            f"olabiliyorum. Konu dışı veya uygunsuz mesajlar devam ederse sohbet geçici olarak durdurulacaktır.",
            False,
        )
    if reason == "profanity":
        return (
            f"Size yardımcı olabilmem için lütfen nazik bir dil kullanın. "
            f"Yalnızca {CONFIG.hotel_name} konaklama ve tesis sorularına yanıt verebiliyorum.",
            False,
        )
    return (
        f"Yalnızca {CONFIG.hotel_name} konaklama, oda, fiyat ve tesis hizmetleri hakkında "
        f"yardımcı olabiliyorum. Otelimizle ilgili bir sorunuz varsa memnuniyetle yanıtlarım.",
        False,
    )


def _maybe_send_global_alert(today: str, count: int) -> None:
    global _GLOBAL_ALERT_SENT_DAY
    with _LOCK:
        if _GLOBAL_ALERT_SENT_DAY == today:
            return
        _GLOBAL_ALERT_SENT_DAY = today
    escalation.notify_guard_alert(
        "Günlük Acil Fren Devreye Girdi",
        f"Bugün toplam {count} mesaj sınırına ulaşıldı ({CONFIG.guard_global_daily_limit}). "
        f"Olası spam/saldırıya karşı yapay zeka yanıtları durduruldu, sabit telefon mesajına geçildi.",
    )


def check_pre_media(user_id: str, channel: str = "live") -> GuardDecision:
    """Ses/fotoğraf indirilmeden ÖNCE kullanıcının susturulmuş veya sistemin kilitli olup olmadığını kontrol eder."""
    global _GLOBAL_BLOCKED
    if not CONFIG.guard_enabled:
        return GuardDecision(allow=True)
    today = _today_tr()
    now = time.monotonic()
    with _LOCK:
        _sync_global_day_locked(today)
        st = _get_user_locked(user_id, today, now)
        if st.mute_until > now:
            _GLOBAL_BLOCKED += 1
            return GuardDecision(allow=False, silent=True, reason="muted", muted=True)
        if _GLOBAL_COUNT >= CONFIG.guard_global_daily_limit:
            _GLOBAL_BLOCKED += 1
            hit_count = _GLOBAL_COUNT
            need_alert = _GLOBAL_ALERT_SENT_DAY != today
        else:
            hit_count = 0
            need_alert = False
        if channel == "live" and st.daily_messages >= CONFIG.guard_user_daily_limit:
            _GLOBAL_BLOCKED += 1
            if not st.daily_notified:
                st.daily_notified = True
                return GuardDecision(allow=False, reply=_daily_limit_msg(), silent=False, reason="user_daily_limit")
            return GuardDecision(allow=False, silent=True, reason="user_daily_limit")
    if hit_count:
        if need_alert:
            _maybe_send_global_alert(today, hit_count)
        return GuardDecision(allow=False, reply=_emergency_fallback_msg(), silent=False, reason="global_daily_limit")
    return GuardDecision(allow=True)


def check_media(user_id: str, kind: str) -> GuardDecision:
    """Kişi başı günlük ses (5) ve fotoğraf (5) inceleme sınırını kontrol eder."""
    global _GLOBAL_BLOCKED
    if not CONFIG.guard_enabled:
        return GuardDecision(allow=True)
    today = _today_tr()
    now = time.monotonic()
    with _LOCK:
        _sync_global_day_locked(today)
        st = _get_user_locked(user_id, today, now)
        if kind == "audio":
            limit = CONFIG.guard_media_audio_daily
            if st.audio_count >= limit:
                _GLOBAL_BLOCKED += 1
                log.info("[guard] audio limit user=%s count=%d/%d", user_id, st.audio_count, limit)
                return GuardDecision(
                    allow=False,
                    reply=(
                        f"Günlük sesli mesaj inceleme sınırına ({limit} adet) ulaştınız. "
                        f"Sormak istediğiniz konuyu kısaca yazarak paylaşabilir misiniz?"
                    ),
                    silent=False,
                    reason="media_audio_limit",
                )
            st.audio_count += 1
        elif kind == "image":
            limit = CONFIG.guard_media_image_daily
            if st.image_count >= limit:
                _GLOBAL_BLOCKED += 1
                log.info("[guard] image limit user=%s count=%d/%d", user_id, st.image_count, limit)
                return GuardDecision(
                    allow=False,
                    reply=(
                        f"Günlük fotoğraf inceleme sınırına ({limit} adet) ulaştınız. "
                        f"Sormak istediğiniz konuyu kısaca yazarak paylaşabilir misiniz?"
                    ),
                    silent=False,
                    reason="media_image_limit",
                )
            st.image_count += 1
    return GuardDecision(allow=True)


def record_strike(user_id: str, reason: str = "off_topic") -> GuardDecision:
    """Trol / konu dışı uyarısını 1 artırır; 3. uyarıda 24 saat otomatik susturur."""
    today = _today_tr()
    now = time.monotonic()
    with _LOCK:
        _sync_global_day_locked(today)
        st = _get_user_locked(user_id, today, now)
        st.strikes += 1
        strikes = st.strikes
        reply, is_muted = _strike_reply(strikes, reason)
        if is_muted:
            st.mute_until = now + max(1, CONFIG.guard_mute_hours) * 3600
            log.warning("[guard] user muted (%dh) user=%s reason=%s strikes=%d",
                        CONFIG.guard_mute_hours, user_id, reason, strikes)
        else:
            log.info("[guard] strike %d/%d user=%s reason=%s",
                     strikes, CONFIG.guard_troll_strikes, user_id, reason)
    return GuardDecision(
        allow=False,
        reply=reply,
        silent=False,
        reason=f"strike_{reason}",
        strike_count=strikes,
        muted=is_muted,
    )


def check_message(user_id: str, message: str, channel: str = "live") -> GuardDecision:
    """Ana ön kapı: yapay zeka çağrısından önce tüm koruma katmanlarını çalıştırır.

    channel:
      - "demo": Web demo ekranı (kişi başı mesaj sınırı ve şifre YOK; ön filtre, trol sayacı ve acil fren AKTİF).
      - "live": Gerçek Instagram / WhatsApp / Facebook hattı (tüm katmanlar AKTİF).
    """
    global _GLOBAL_COUNT, _GLOBAL_BLOCKED
    raw = (message or "").strip()
    if not CONFIG.guard_enabled:
        return GuardDecision(allow=True, cleaned_text=raw)

    today = _today_tr()
    now = time.monotonic()

    # 1. Susturma ve global acil fren kontrolü
    need_alert = False
    global_hit_count = 0
    with _LOCK:
        _sync_global_day_locked(today)
        st = _get_user_locked(user_id, today, now)
        if st.mute_until > now:
            _GLOBAL_BLOCKED += 1
            return GuardDecision(allow=False, silent=True, reason="muted", muted=True)
        if _GLOBAL_COUNT >= CONFIG.guard_global_daily_limit:
            _GLOBAL_BLOCKED += 1
            global_hit_count = _GLOBAL_COUNT
            need_alert = _GLOBAL_ALERT_SENT_DAY != today

    if global_hit_count:
        if need_alert:
            _maybe_send_global_alert(today, global_hit_count)
        return GuardDecision(allow=False, reply=_emergency_fallback_msg(), silent=False, reason="global_daily_limit")

    # 2. Boş veya yalnızca emoji / noktalama içeren mesaj (sıfır maliyet, sessiz eleme)
    if not raw or _is_emoji_or_punct_only(raw):
        with _LOCK:
            _GLOBAL_BLOCKED += 1
        log.info("[guard] emoji/empty drop user=%s", user_id)
        return GuardDecision(allow=False, silent=True, reason="emoji_or_empty")

    # 3. Aşırı uzunluk kırpma (gereksiz maliyet ve geçmiş şişmesini önler)
    cleaned = re.sub(r"\s+", " ", raw).strip()
    if len(cleaned) > CONFIG.guard_max_message_chars:
        cleaned = cleaned[: CONFIG.guard_max_message_chars].rstrip()

    # 4. Peş peşe birebir aynı mesaj spamı (60 sn içinde 3+ kez aynı metin)
    norm_for_dup = _norm_tr(cleaned)
    with _LOCK:
        st = _get_user_locked(user_id, today, now)
        if norm_for_dup == st.last_norm_msg and (now - st.last_msg_ts) <= 60.0:
            st.dup_count += 1
            st.last_msg_ts = now
            if st.dup_count >= 3:
                _GLOBAL_BLOCKED += 1
                log.info("[guard] duplicate flood drop user=%s dup=%d", user_id, st.dup_count)
                return GuardDecision(allow=False, silent=True, reason="duplicate_flood")
        else:
            st.last_norm_msg = norm_for_dup
            st.last_msg_ts = now
            st.dup_count = 1

    # 5. Klavye karalama / anlamsız harf spamı (sıfır maliyet)
    if _is_gibberish(cleaned):
        with _LOCK:
            _GLOBAL_BLOCKED += 1
        log.info("[guard] gibberish drop user=%s", user_id)
        return GuardDecision(allow=False, silent=True, reason="gibberish")

    # 6. Reklam / bahis / dolandırıcılık / bilinmeyen spam linki (sıfır maliyet)
    if _is_spam_ad_or_bad_link(cleaned):
        with _LOCK:
            _GLOBAL_BLOCKED += 1
        log.info("[guard] spam/link drop user=%s", user_id)
        return GuardDecision(allow=False, silent=True, reason="spam_ad_link")

    # 7. Bariz trol / sistem kandırma / ağır hakaret / konu dışı -> 3 uyarıda 24 saat susturma
    troll_reason = _detect_troll_reason(cleaned)
    if troll_reason:
        with _LOCK:
            _GLOBAL_BLOCKED += 1
        return record_strike(user_id, troll_reason)

    # 8. Kişi başı hız ve günlük kota (YALNIZCA gerçek DM hattında; web demoda sınır yok!)
    with _LOCK:
        _sync_global_day_locked(today)
        st = _get_user_locked(user_id, today, now)

        if channel == "live":
            # Dakikalık hız sınırı
            while st.minute_ts and (now - st.minute_ts[0]) > 60.0:
                st.minute_ts.popleft()
            if len(st.minute_ts) >= CONFIG.guard_user_per_minute:
                _GLOBAL_BLOCKED += 1
                if (now - st.rate_notified_at) > 45.0:
                    st.rate_notified_at = now
                    return GuardDecision(allow=False, reply=_rate_limit_msg(), silent=False, reason="rate_limit")
                return GuardDecision(allow=False, silent=True, reason="rate_limit")

            # Günlük kişi başı kota
            if st.daily_messages >= CONFIG.guard_user_daily_limit:
                _GLOBAL_BLOCKED += 1
                if not st.daily_notified:
                    st.daily_notified = True
                    return GuardDecision(allow=False, reply=_daily_limit_msg(), silent=False, reason="user_daily_limit")
                return GuardDecision(allow=False, silent=True, reason="user_daily_limit")

            st.minute_ts.append(now)
            st.daily_messages += 1

        _GLOBAL_COUNT += 1

    return GuardDecision(allow=True, cleaned_text=cleaned, reason="ok")


def stats() -> dict:
    """Sağlık kontrolü (/health) için özet koruma istatistikleri."""
    today = _today_tr()
    now = time.monotonic()
    with _LOCK:
        _sync_global_day_locked(today)
        muted_count = sum(1 for v in _USERS.values() if v.mute_until > now)
        return {
            "enabled": CONFIG.guard_enabled,
            "today_allowed": _GLOBAL_COUNT,
            "today_blocked": _GLOBAL_BLOCKED,
            "global_daily_limit": CONFIG.guard_global_daily_limit,
            "live_user_daily_limit": CONFIG.guard_user_daily_limit,
            "media_audio_daily_limit": CONFIG.guard_media_audio_daily,
            "media_image_daily_limit": CONFIG.guard_media_image_daily,
            "active_muted_users": muted_count,
        }


def reset_all_for_tests() -> None:
    """Yalnızca birim testleri için tüm bellek içi sayaçları temizler."""
    global _GLOBAL_DAY, _GLOBAL_COUNT, _GLOBAL_BLOCKED, _GLOBAL_ALERT_SENT_DAY
    with _LOCK:
        _USERS.clear()
        _GLOBAL_DAY = ""
        _GLOBAL_COUNT = 0
        _GLOBAL_BLOCKED = 0
        _GLOBAL_ALERT_SENT_DAY = ""
