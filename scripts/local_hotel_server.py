#!/usr/bin/env python3
"""Local Office & Hotel Backend Server for Masaken Al-Nuzha TVIP.

Serves static web assets alongside a persistent JSON REST API (/api/*)
for rooms, PIN pairing/rotation, room service requests, TV notifications,
hotel settings, staff authentication, and local WebRTC signaling.
"""

import hashlib
import http.server
import json
import math
import os
import random
import re
import shutil
import signal
import socket
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)
import apk_fleet_manager

DB_PATH = os.path.join(SCRIPTS_DIR, "local_hotel_db.json")
WIDGETS_CACHE_PATH = os.path.join(SCRIPTS_DIR, "widgets_cache.json")
CACHED_M3U_PATH = os.path.join(SCRIPTS_DIR, "cached_channels.m3u")
CHANNEL1_DIR = os.path.join(SCRIPTS_DIR, "channel1_media")
APK_DIR = os.path.join(SCRIPTS_DIR, "apk_dist")
APK_FILE_PATH = os.path.join(APK_DIR, "masaken.apk")
MEDIA_DIR = os.path.join(tempfile.gettempdir(), "tvip_cast_media")
os.makedirs(MEDIA_DIR, exist_ok=True)
os.makedirs(CHANNEL1_DIR, exist_ok=True)
os.makedirs(APK_DIR, exist_ok=True)

fleet_mgr = apk_fleet_manager.AppFleetManager(SCRIPTS_DIR, APK_FILE_PATH)

SERVICE_SIGNATURE = "masaken-tvip"
DISCOVERY_UDP_PORT = 8898
ONLINE_TTL_SEC = 45
ALLOWED_TV_COMMANDS = {"reload", "open_tv", "open_portal", "stop_cast", "update_apk"}
DEFAULT_TECH_PIN = "2026"
DEFAULT_UPSTREAM_M3U = ""

DEFAULT_HOTEL_CHANNELS = [
    # 1. القنوات الدينية (مكة والمدينة)
    {
        "id": "sa_quran",
        "name": "قناة القرآن الكريم — مكة المكرمة",
        "group": "القنوات الدينية",
        "url": "http://m.live.net.sa:1935/live/quran/gmswf.m3u8",
        "enabled": True,
    },
    {
        "id": "sa_sunnah",
        "name": "قناة السنة النبوية — المدينة المنورة",
        "group": "القنوات الدينية",
        "url": "http://m.live.net.sa:1935/live/sunnah/gmswf.m3u8",
        "enabled": True,
    },
    {
        "id": "sa_quran_radio",
        "name": "إذاعة القرآن الكريم المرئية — السعودية",
        "group": "القنوات الدينية",
        "url": "https://live.kwikmotion.com/sbrksaquranradiolive/srpksaquranradio/playlist.m3u8",
        "enabled": True,
    },
    {
        "id": "ar_iqraa_quran",
        "name": "قناة اقرأ للقرآن الكريم",
        "group": "القنوات الدينية",
        "url": "https://playlist.fasttvcdn.com/pl/dlkqw1ftuvuuzkcb4pxdcg/Iqraafasttv2/playlist.m3u8",
        "enabled": True,
    },
    # 2. القنوات السعودية الرسمية
    {
        "id": "sa_saudiya",
        "name": "القناة السعودية",
        "group": "القنوات السعودية",
        "url": "https://shd-gcp-live.edgenextcdn.net/live/bitmovin-saudi-tv/2ad66056b51fd8c1b624854623112e43/index.m3u8",
        "enabled": True,
    },
    {
        "id": "sa_sbc",
        "name": "قناة SBC السعودية",
        "group": "القنوات السعودية",
        "url": "https://shd-gcp-live.edgenextcdn.net/live/bitmovin-sbc/90e09c0c28db26435799b4a14892a167/index.m3u8",
        "enabled": True,
    },
    {
        "id": "sa_alaan",
        "name": "السعودية الآن",
        "group": "القنوات السعودية",
        "url": "https://shd-gcp-live.edgenextcdn.net/live/bitmovin-ksa-now/71ed3aa814c643306c0a8bc4fcc7d17f/index.m3u8",
        "enabled": True,
    },
    {
        "id": "sa_thikrayat",
        "name": "قناة ذكريات السعودية",
        "group": "القنوات السعودية",
        "url": "https://shd-gcp-live.edgenextcdn.net/live/bitmovin-thikrayat/8cfa8fe0c96275735745b89c683b27e3/index.m3u8",
        "enabled": True,
    },
    {
        "id": "sa_thaqafiya",
        "name": "القناة الثقافية السعودية",
        "group": "القنوات السعودية",
        "url": "https://shd-gcp-live.edgenextcdn.net/live/bitmovin-thaqafeyyah/28c0d2a20dbf1dc049ce15d3973f494b/index.m3u8",
        "enabled": True,
    },
    # 3. القنوات الإخبارية والاقتصادية
    {
        "id": "sa_ekhbariya",
        "name": "قناة الإخبارية السعودية",
        "group": "الأخبار",
        "url": "https://shd-gcp-live.edgenextcdn.net/live/bitmovin-al-ekhbaria/297b3ef1cd0633ad9cfba7473a686a06/index.m3u8",
        "enabled": True,
    },
    {
        "id": "ar_hadath",
        "name": "قناة الحدث",
        "group": "الأخبار",
        "url": "https://shd-gcp-live.edgenextcdn.net/live/bitmovin-hadath/2ff87ec4c2f3ede35295a20637d9f8fd/index.m3u8",
        "enabled": True,
    },
    {
        "id": "ar_asharq",
        "name": "قناة الشرق للأخبار",
        "group": "الأخبار",
        "url": "https://live-news.asharq.com/asharq.m3u8",
        "enabled": True,
    },
    {
        "id": "ar_alarabiya_biz",
        "name": "العربية بزنس",
        "group": "الأخبار",
        "url": "https://live.alarabiya.net/alarabiapublish/aswaaq.smil/playlist.m3u8",
        "enabled": True,
    },
    {
        "id": "ar_aljazeera",
        "name": "قناة الجزيرة",
        "group": "الأخبار",
        "url": "https://live-hls-apps-aja-fa.getaj.net/AJA/01.m3u8",
        "enabled": True,
    },
    {
        "id": "ar_aljazeera_mubasher",
        "name": "الجزيرة مباشر",
        "group": "الأخبار",
        "url": "https://live-hls-apps-ajm-fa.getaj.net/AJM/index.m3u8",
        "enabled": True,
    },
    {
        "id": "ar_skynews",
        "name": "سكاي نيوز عربية",
        "group": "الأخبار",
        "url": "https://live-stream.skynewsarabia.com/c-horizontal-channel/horizontal-stream/index.m3u8",
        "enabled": True,
    },
    # 4. ترفيه وعائلة
    {
        "id": "ar_mbc1",
        "name": "MBC 1",
        "group": "ترفيه وعائلة",
        "url": "https://shd-gcp-live.edgenextcdn.net/live/bitmovin-mbc-1/15cf99af5de54063fdabfefe66adc075/index.m3u8",
        "enabled": True,
    },
    {
        "id": "ar_mbc_drama",
        "name": "MBC دراما",
        "group": "ترفيه وعائلة",
        "url": "https://shd-gcp-live.edgenextcdn.net/live/bitmovin-mbc-drama/2c28a458e2f3253e678b07ac7d13fe71/index.m3u8",
        "enabled": True,
    },
    {
        "id": "ar_mbc_masr",
        "name": "MBC مصر",
        "group": "ترفيه وعائلة",
        "url": "https://shd-gcp-live.edgenextcdn.net/live/bitmovin-mbc-masr/956eac069c78a35d47245db6cdbb1575/index.m3u8",
        "enabled": True,
    },
    {
        "id": "ar_mbc4",
        "name": "MBC 4",
        "group": "ترفيه وعائلة",
        "url": "https://shd-gcp-live.edgenextcdn.net/live/bitmovin-mbc-4/24f134f1cd63db9346439e96b86ca6ed/index.m3u8",
        "enabled": True,
    },
    {
        "id": "sa_rotana_cinema",
        "name": "روتانا سينما السعودية",
        "group": "ترفيه وعائلة",
        "url": "https://r.eu.cdn-redge.media/livehls/oeu/mt/live/rotana_cinema/live.livx/playlist.m3u8",
        "enabled": True,
    },
    {
        "id": "sa_rotana_classic",
        "name": "روتانا كلاسيك",
        "group": "ترفيه وعائلة",
        "url": "https://r.eu.cdn-redge.media/livehls/oeu/mt/live/rotana_classic/live.livx/playlist.m3u8",
        "enabled": True,
    },
    # 5. وثائقية ومعرفية
    {
        "id": "ar_asharq_doc",
        "name": "الشرق الوثائقية",
        "group": "وثائقية",
        "url": "https://svs.itworkscdn.net/asharqdocumentarylive/asharqdocumentary.smil/playlist_dvr.m3u8",
        "enabled": True,
    },
    {
        "id": "ar_asharq_disc",
        "name": "الشرق ديسكفري",
        "group": "وثائقية",
        "url": "https://svs.itworkscdn.net/asharqdiscoverylive/asharqd.smil/playlist_dvr.m3u8",
        "enabled": True,
    },
    {
        "id": "ar_aj_doc",
        "name": "الجزيرة الوثائقية",
        "group": "وثائقية",
        "url": "https://live-hls-apps-ajd-fa.getaj.net/AJD/index.m3u8",
        "enabled": True,
    },
]
DEFAULT_SETTINGS = {
    "wifi_name": "Masaken_Guest",
    "wifi_pass": "Masaken@2026",
    "reception_ext": "0 / 100",
    "breakfast_hours": "07:00 - 10:30",
    "checkout_time": "14:00",
    "iptv_m3u_url": "",
    "hotel_name_ar": "مَقَام — مساكن النزهة",
    "hotel_name_en": "MAQAM — MASAKEN AL-NUZHA",
    "company_name_ar": "مَقَام • شركة مساكن الرفاهية",
    "company_name_en": "MAQAM TV • MASAKEN ALRAFAHYA",
    "city_name_ar": "جدة - حي النزهة",
    "city_name_en": "Jeddah - Al-Nuzha",
    "prayer_city": "Jeddah",
    "prayer_country": "Saudi Arabia",
    "lat": "21.5433",
    "lon": "39.1728",
    "golden_tv_ip": "",
    "auto_clear_apps_checkout": "0",
}

BLOCKED_PREFIXES = (
    ".git/",
    "mvp/",
    "scripts/local_hotel_db.json",
    "scripts/widgets_cache.json",
    "scripts/channel1_media/",
    "scripts/apk_dist/",
    "scripts/app_repo/",
    "scripts/backups/",
)
PUBLIC_URL = str(os.environ.get("TVIP_PUBLIC_URL") or "").strip().rstrip("/")
MAX_MEDIA_BYTES = 150 * 1024 * 1024
MAX_CHANNEL1_BYTES = 500 * 1024 * 1024
MAX_APK_BYTES = 250 * 1024 * 1024
MAX_LOGO_BYTES = 5 * 1024 * 1024
ALLOWED_MEDIA_MIME = {
    "image/jpeg": ("image", ".jpg"),
    "image/jpg": ("image", ".jpg"),
    "image/png": ("image", ".png"),
    "image/webp": ("image", ".webp"),
    "image/gif": ("image", ".gif"),
    "video/mp4": ("video", ".mp4"),
    "video/quicktime": ("video", ".mov"),
    "video/webm": ("video", ".webm"),
    "video/x-m4v": ("video", ".m4v"),
}
ALLOWED_EXT_TO_MIME = {
    ".jpg": ("image", "image/jpeg"),
    ".jpeg": ("image", "image/jpeg"),
    ".png": ("image", "image/png"),
    ".webp": ("image", "image/webp"),
    ".gif": ("image", "image/gif"),
    ".mp4": ("video", "video/mp4"),
    ".mov": ("video", "video/quicktime"),
    ".webm": ("video", "video/webm"),
    ".m4v": ("video", "video/mp4"),
}

db_lock = threading.Lock()
rtc_lock = threading.Lock()
rtc_channels = {}
rtc_seq = 0
media_lock = threading.Lock()
media_cast_state = {}
media_seq = 0
widgets_lock = threading.Lock()
tv_screens_lock = threading.Lock()
tv_screens = {}
tv_commands = {}
rate_lock = threading.Lock()
rate_buckets = {}
RIYADH_TZ = timezone(timedelta(hours=3))


def rate_limit_is_blocked(ip: str, bucket: str, max_hits: int, window_sec: int) -> tuple:
    now_t = time.time()
    key = (str(ip or "unknown"), bucket)
    with rate_lock:
        arr = [ts for ts in rate_buckets.get(key, []) if (now_t - ts) < window_sec]
        rate_buckets[key] = arr
        if len(arr) >= max_hits:
            retry_after = max(1, int(window_sec - (now_t - arr[0])))
            return True, retry_after
    return False, 0


def rate_limit_record(ip: str, bucket: str, window_sec: int, reset: bool = False) -> None:
    now_t = time.time()
    key = (str(ip or "unknown"), bucket)
    with rate_lock:
        if reset:
            rate_buckets.pop(key, None)
            return
        arr = [ts for ts in rate_buckets.get(key, []) if (now_t - ts) < window_sec]
        arr.append(now_t)
        rate_buckets[key] = arr
        if len(rate_buckets) > 2000:
            stale = [k for k, v in rate_buckets.items() if not v or (now_t - v[-1]) > window_sec]
            for k in stale[:500]:
                rate_buckets.pop(k, None)


def copy_default_channels() -> list:
    return [dict(ch) for ch in DEFAULT_HOTEL_CHANNELS]


def riyadh_today():
    now = datetime.now(RIYADH_TZ)
    return now.year, now.month, now.day, now.strftime("%Y-%m-%d")


def compute_jeddah_prayers(y: int, m: int, d: int, lat: float = 21.5433, lon: float = 39.1728, tz: float = 3.0) -> dict:
    """Compute Jeddah Umm al-Qura prayer timings offline as an exact local fallback."""
    yy, mm = y, m
    if mm <= 2:
        yy -= 1
        mm += 12
    a_term = yy // 100
    b_term = 2 - a_term + a_term // 4
    jd = int(365.25 * (yy + 4716)) + int(30.6001 * (mm + 1)) + d + b_term - 1524.5
    d_ep = jd - 2451545.0
    g = math.radians((357.529 + 0.98560028 * d_ep) % 360.0)
    q = (280.459 + 0.98564736 * d_ep) % 360.0
    l_sun = math.radians((q + 1.915 * math.sin(g) + 0.020 * math.sin(2 * g)) % 360.0)
    e = math.radians(23.439 - 0.00000036 * d_ep)
    ra = (math.degrees(math.atan2(math.cos(e) * math.sin(l_sun), math.cos(l_sun))) / 15.0) % 24.0
    eqt = q / 15.0 - ra
    if eqt > 12:
        eqt -= 24.0
    elif eqt < -12:
        eqt += 24.0
    decl = math.asin(math.sin(e) * math.sin(l_sun))
    lat_r = math.radians(lat)
    dhuhr = 12.0 + tz - lon / 15.0 - eqt

    def ha(angle_deg: float) -> float:
        val = (-math.sin(math.radians(angle_deg)) - math.sin(lat_r) * math.sin(decl)) / (
            math.cos(lat_r) * math.cos(decl)
        )
        val = max(-1.0, min(1.0, val))
        return math.degrees(math.acos(val)) / 15.0

    fajr = dhuhr - ha(18.5)
    asr_alt = math.degrees(math.atan(1.0 / (1.0 + math.tan(abs(lat_r - decl)))))
    asr = dhuhr + ha(-asr_alt)
    maghrib = dhuhr + ha(0.8333)
    isha = maghrib + 1.5

    def fmt(hours: float) -> str:
        tot = int(round(hours * 60)) % 1440
        return f"{tot // 60:02d}:{tot % 60:02d}"

    return {
        "Fajr": fmt(fajr),
        "Dhuhr": fmt(dhuhr),
        "Asr": fmt(asr),
        "Maghrib": fmt(maghrib),
        "Isha": fmt(isha),
    }


_widgets_mem_cache = None
_widgets_mem_mtime = 0.0


def load_widgets_cache() -> dict:
    global _widgets_mem_cache, _widgets_mem_mtime
    if not os.path.exists(WIDGETS_CACHE_PATH):
        return {"prayers_by_date": {}, "weather": None, "m3u_synced_at": 0}
    try:
        mt = os.path.getmtime(WIDGETS_CACHE_PATH)
        if _widgets_mem_cache is not None and mt == _widgets_mem_mtime:
            return _widgets_mem_cache
        with open(WIDGETS_CACHE_PATH, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if not isinstance(raw, dict):
            raise ValueError("invalid widgets cache")
        raw.setdefault("prayers_by_date", {})
        raw.setdefault("weather", None)
        raw.setdefault("m3u_synced_at", 0)
        _widgets_mem_cache = raw
        _widgets_mem_mtime = mt
        return raw
    except Exception:
        return {"prayers_by_date": {}, "weather": None, "m3u_synced_at": 0}


def save_widgets_cache(cache: dict) -> None:
    global _widgets_mem_cache, _widgets_mem_mtime
    tmp = WIDGETS_CACHE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, indent=2)
    os.replace(tmp, WIDGETS_CACHE_PATH)
    _widgets_mem_cache = cache
    try:
        _widgets_mem_mtime = os.path.getmtime(WIDGETS_CACHE_PATH)
    except OSError:
        pass


def http_fetch_bytes(url: str, timeout: int = 8) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "MasakenHotelServer/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def get_hotel_coords_and_city() -> tuple:
    with db_lock:
        data = load_db()
        st = data.get("hotel_settings") or {}
    city = str(st.get("prayer_city") or "Jeddah").strip() or "Jeddah"
    country = str(st.get("prayer_country") or "Saudi Arabia").strip() or "Saudi Arabia"
    try:
        lat = float(st.get("lat") or 21.5433)
    except ValueError:
        lat = 21.5433
    try:
        lon = float(st.get("lon") or 39.1728)
    except ValueError:
        lon = 39.1728
    return city, country, lat, lon


def sync_server_caches_once(force_m3u: bool = False, force_widgets: bool = False) -> None:
    """Refresh server-cached prayer calendar, weather, and IPTV M3U when internet is reachable."""
    y, m, _d, today_str = riyadh_today()
    city, country, lat, lon = get_hotel_coords_and_city()
    loc_sig = f"{city}|{country}|{lat:.4f}|{lon:.4f}"

    with widgets_lock:
        cache = load_widgets_cache()

    if force_widgets or cache.get("loc_sig") != loc_sig:
        cache["prayers_by_date"] = {}
        cache["weather"] = None
        cache["loc_sig"] = loc_sig

    prayers_map = cache.get("prayers_by_date") or {}
    # Prune stale prayer dates older than 3 days before syncing
    cutoff = (datetime.now(RIYADH_TZ) - timedelta(days=3)).strftime("%Y-%m-%d")
    prayers_map = {k: v for k, v in prayers_map.items() if k >= cutoff}
    need_next_month = (datetime.now(RIYADH_TZ) + timedelta(days=7)).month != m
    if today_str not in prayers_map or len(prayers_map) < 15 or need_next_month:
        months = [(y, m)]
        ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
        months.append((ny, nm))
        for (yy, mm) in months:
            try:
                url = (
                    f"https://api.aladhan.com/v1/calendarByCity/{yy}/{mm}"
                    f"?city={urllib.parse.quote(city)}&country={urllib.parse.quote(country)}&method=4"
                )
                doc = json.loads(http_fetch_bytes(url, timeout=8).decode("utf-8"))
                for item in doc.get("data") or []:
                    g_date = ((item.get("date") or {}).get("gregorian") or {}).get("date") or ""
                    timings = item.get("timings") or {}
                    if "-" in g_date and len(g_date.split("-")) == 3:
                        dd_s, mm_s, yy_s = g_date.split("-")
                        iso_d = f"{yy_s}-{mm_s.zfill(2)}-{dd_s.zfill(2)}"
                        if iso_d >= cutoff and timings:
                            prayers_map[iso_d] = {
                                k: str(timings.get(k, "")).split(" ")[0]
                                for k in ("Fajr", "Dhuhr", "Asr", "Maghrib", "Isha")
                                if timings.get(k)
                            }
            except Exception:
                pass
        cache["prayers_by_date"] = prayers_map

    try:
        w_url = (
            f"https://api.open-meteo.com/v1/forecast?latitude={lat:.4f}&longitude={lon:.4f}"
            "&current=temperature_2m,weather_code&timezone=Asia%2FRiyadh"
        )
        w_doc = json.loads(http_fetch_bytes(w_url, timeout=6).decode("utf-8"))
        cur_w = w_doc.get("current") or {}
        if cur_w.get("temperature_2m") is not None:
            cache["weather"] = {
                "temperature_2m": cur_w.get("temperature_2m"),
                "weather_code": cur_w.get("weather_code"),
                "updated_at": now_iso(),
            }
    except Exception:
        pass

    with db_lock:
        db_data = load_db()
        custom_m3u = str((db_data.get("hotel_settings") or {}).get("iptv_m3u_url") or "").strip()
    target_m3u = custom_m3u
    now_ts = time.time()
    last_m3u_sync = float(cache.get("m3u_synced_at") or 0)
    last_m3u_url = str(cache.get("m3u_source_url") or "")
    if not target_m3u:
        if os.path.exists(CACHED_M3U_PATH):
            try:
                os.unlink(CACHED_M3U_PATH)
            except OSError:
                pass
        cache["m3u_source_url"] = ""
    elif (
        force_m3u
        or not os.path.exists(CACHED_M3U_PATH)
        or target_m3u != last_m3u_url
        or (now_ts - last_m3u_sync) > 6 * 3600
    ):
        try:
            raw_m3u = http_fetch_bytes(target_m3u, timeout=15).decode("utf-8", errors="ignore")
            if "#EXTINF" in raw_m3u or "#EXTM3U" in raw_m3u:
                tmp_m3u = CACHED_M3U_PATH + ".tmp"
                with open(tmp_m3u, "w", encoding="utf-8") as mf:
                    mf.write(raw_m3u)
                os.replace(tmp_m3u, CACHED_M3U_PATH)
                cache["m3u_synced_at"] = now_ts
                cache["m3u_source_url"] = target_m3u
        except Exception:
            pass

    with widgets_lock:
        save_widgets_cache(cache)


def start_cache_sync_worker() -> None:
    def worker():
        while True:
            try:
                sync_server_caches_once(force_m3u=False)
            except Exception:
                pass
            time.sleep(1800)

    t = threading.Thread(target=worker, daemon=True)
    t.start()


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def gen_pin(exclude: str = "") -> str:
    clean_ex = str(exclude or "").strip()
    for _ in range(20):
        cand = str(random.randint(1000, 9999))
        if cand != clean_ex:
            return cand
    return str(random.randint(1000, 9999))


def get_apk_info_payload(data: dict = None) -> dict:
    if not os.path.exists(APK_FILE_PATH):
        return {"ok": True, "available": False, "size": 0, "updated_at": None, "url": "/masaken.apk"}
    size = os.path.getsize(APK_FILE_PATH)
    mtime_iso = datetime.fromtimestamp(os.path.getmtime(APK_FILE_PATH), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    meta = (data or {}).get("apk_info") or {}
    sha = meta.get("sha256") or ""
    vc = int(meta.get("version_code") or 0)
    vn = meta.get("version_name") or ""
    if not sha or not vc:
        parsed = apk_fleet_manager.parse_apk_file(APK_FILE_PATH)
        sha = parsed.get("sha256") or sha
        vc = int(parsed.get("version_code") or vc or 0)
        vn = parsed.get("version_name") or vn
    return {
        "ok": True,
        "available": size > 0,
        "size": size,
        "filename": meta.get("filename") or "masaken.apk",
        "sha256": sha,
        "version_code": vc,
        "version_name": vn,
        "updated_at": meta.get("updated_at") or mtime_iso,
        "url": "/masaken.apk",
    }


def start_backup_worker() -> None:
    def worker():
        while True:
            try:
                existing = fleet_mgr.list_db_backups()
                need_now = not existing
                if not need_now and existing:
                    try:
                        ts = datetime.strptime(existing[0]["updated_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                        need_now = (datetime.now(timezone.utc) - ts).total_seconds() >= 12 * 3600
                    except Exception:
                        need_now = True
                if need_now and os.path.exists(DB_PATH):
                    with db_lock:
                        fleet_mgr.perform_db_backup(DB_PATH, reason="auto")
            except Exception:
                pass
            time.sleep(3600)

    threading.Thread(target=worker, daemon=True).start()


def start_udp_discovery_responder(http_port: int, udp_port: int = DISCOVERY_UDP_PORT) -> None:
    """Reply to LAN UDP broadcast probes so TVs auto-discover server IP changes instantly."""
    def responder():
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("0.0.0.0", udp_port))
        except Exception as exc:
            print(f"UDP discovery bind skipped on port {udp_port}: {exc}", flush=True)
            return
        while True:
            try:
                raw, addr = sock.recvfrom(1024)
                msg = raw.decode("utf-8", errors="ignore").strip()
                if msg.startswith("MASAKEN_DISCOVER"):
                    reply = json.dumps(
                        {
                            "service": SERVICE_SIGNATURE,
                            "http_port": 80,
                            "direct_port": http_port,
                            "hostname": socket.gethostname(),
                        }
                    ).encode("utf-8")
                    sock.sendto(reply, addr)
            except Exception:
                time.sleep(0.2)

    threading.Thread(target=responder, daemon=True).start()


def default_db() -> dict:
    return {
        "staff_pin_hash": sha256_hex("1234"),
        "tech_pin_hash": sha256_hex(DEFAULT_TECH_PIN),
        "hotel_settings": dict(DEFAULT_SETTINGS),
        "lobby_slides": [],
        "guests": {},
        "requests": [],
        "notifications": [],
        "iptv_channels": copy_default_channels(),
        "screens_registry": {},
    }


_db_mem_cache = None
_db_mem_mtime = 0.0


def load_db() -> dict:
    global _db_mem_cache, _db_mem_mtime
    if not os.path.exists(DB_PATH):
        data = default_db()
        save_db(data)
        return data
    try:
        mt = os.path.getmtime(DB_PATH)
        if _db_mem_cache is not None and mt == _db_mem_mtime:
            return _db_mem_cache
        with open(DB_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("invalid db root")
        data.setdefault("staff_pin_hash", sha256_hex("1234"))
        data.setdefault("tech_pin_hash", sha256_hex(DEFAULT_TECH_PIN))
        hs = data.setdefault("hotel_settings", dict(DEFAULT_SETTINGS))
        for k, v in DEFAULT_SETTINGS.items():
            hs.setdefault(k, v)
        if not isinstance(data.get("lobby_slides"), list):
            data["lobby_slides"] = []
        data.setdefault("guests", {})
        data.setdefault("requests", [])
        data.setdefault("notifications", [])
        changed = False
        if "iptv_channels" not in data or not isinstance(data.get("iptv_channels"), list):
            data["iptv_channels"] = copy_default_channels()
            changed = True
        if "screens_registry" not in data or not isinstance(data.get("screens_registry"), dict):
            data["screens_registry"] = {}
            changed = True
        if changed:
            save_db(data)
        else:
            _db_mem_cache = data
            _db_mem_mtime = mt
        return data
    except Exception:
        data = default_db()
        save_db(data)
        return data


def save_db(data: dict) -> None:
    global _db_mem_cache, _db_mem_mtime
    tmp = DB_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, DB_PATH)
    _db_mem_cache = data
    try:
        _db_mem_mtime = os.path.getmtime(DB_PATH)
    except OSError:
        pass


def normalize_digits(s: str) -> str:
    trans = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
    return str(s or "").translate(trans).strip()


def sort_room_key(g: dict):
    room = str(g.get("room_number", ""))
    return (0, int(room)) if room.isdigit() else (1, room)


def push_rtc_signal(channel: str, payload: dict) -> int:
    """Append a signaling payload to an in-memory room channel and return its sequence id."""
    global rtc_seq
    with rtc_lock:
        rtc_seq += 1
        seq = rtc_seq
        buf = rtc_channels.setdefault(channel, [])
        buf.append((seq, payload))
        if len(buf) > 50:
            del buf[:-50]
    return seq


def verify_room_pin_db(room: str, pin: str) -> bool:
    """Check whether room + 4-digit PIN match the active guest record."""
    clean_room = normalize_digits(room)
    clean_pin = normalize_digits(pin)
    if not clean_room or len(clean_pin) != 4 or not clean_pin.isdigit():
        return False
    with db_lock:
        data = load_db()
        g = data.get("guests", {}).get(clean_room)
        return bool(g and str(g.get("cast_pin", "")).strip() == clean_pin)


def public_media_meta(entry: dict, pin: str) -> dict:
    """Build JSON-safe metadata returned to TV and mobile clients."""
    room = entry["room"]
    tok = entry["id"]
    return {
        "id": tok,
        "room": room,
        "kind": entry["kind"],
        "mime": entry["mime"],
        "filename": entry["filename"],
        "size": entry["size"],
        "version": entry["version"],
        "paused": bool(entry.get("paused", False)),
        "muted": bool(entry.get("muted", False)),
        "url": f"/api/media/file?room={urllib.parse.quote(room)}&pin={urllib.parse.quote(pin)}&id={urllib.parse.quote(tok)}",
    }


def clear_room_media(room: str, notify_pin: str = "", full_reset: bool = False) -> None:
    """Remove active cast media for a room, purge orphan room files, and notify sessions."""
    clean_room = normalize_digits(room)
    if not clean_room:
        return
    with media_lock:
        prev = media_cast_state.pop(clean_room, None)
    if prev and prev.get("path"):
        try:
            if os.path.exists(prev["path"]):
                os.unlink(prev["path"])
        except OSError:
            pass
    prefix = f"room_{clean_room}_"
    try:
        for fname in os.listdir(MEDIA_DIR):
            if fname.startswith(prefix):
                fpath = os.path.join(MEDIA_DIR, fname)
                if os.path.isfile(fpath):
                    try:
                        os.unlink(fpath)
                    except OSError:
                        pass
    except OSError:
        pass
    if notify_pin:
        ch = f"tvip-cast-{clean_room}-{notify_pin}"
        push_rtc_signal(ch, {"type": "media-stop"})
        if full_reset:
            push_rtc_signal(ch, {"kind": "stop", "from": "tv"})
            push_rtc_signal(ch, {"type": "room-reset"})


class HotelRequestHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=BASE_DIR, **kwargs)

    def log_message(self, format, *args):
        if args:
            first = str(args[0])
            if "/api/rtc/poll" in first or "/api/tv/heartbeat" in first:
                return
        super().log_message(format, *args)

    def end_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS, HEAD")
        self.send_header(
            "Access-Control-Allow-Headers",
            "Content-Type, Authorization, apikey, Range, X-File-Name, X-Staff-Pin, X-TV-Device",
        )
        self.send_header("Access-Control-Expose-Headers", "Accept-Ranges, Content-Range, Content-Length")
        if self.path.startswith("/api/"):
            self.send_header("Cache-Control", "no-store")
        else:
            self.send_header("Cache-Control", "no-cache, must-revalidate")
        super().end_headers()

    def do_OPTIONS(self):
        self.send_response(204)
        self.end_headers()

    def do_HEAD(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/media/file":
            self.serve_media_file(urllib.parse.parse_qs(parsed.query), head_only=True)
            return
        if parsed.path == "/api/channel1/video":
            self.serve_channel1_video(head_only=True)
            return
        if parsed.path == "/api/hotel/logo":
            self.serve_logo_file(head_only=True)
            return
        if parsed.path in ("/masaken.apk", "/api/apk/download"):
            self.serve_apk_file(head_only=True)
            return
        if parsed.path == "/api/channels.m3u":
            self.serve_channels_m3u(head_only=True)
            return
        super().do_HEAD()

    def get_client_ip(self) -> str:
        if self.client_address[0] in ("127.0.0.1", "::1"):
            fwd = (self.headers.get("X-Real-IP") or self.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
            if fwd and fwd not in ("127.0.0.1", "::1"):
                return fwd[:45]
        return str(self.client_address[0] or "unknown")[:45]

    def send_json(self, code: int, payload) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def read_json_body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            length = 0
        if length <= 0 or length > 2_000_000:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def verify_staff(self, data: dict, pin: str) -> bool:
        clean = normalize_digits(pin)
        return bool(clean) and sha256_hex(clean) == data.get("staff_pin_hash")

    def require_staff_or_reply(self, data: dict, pin: str) -> bool:
        ip = self.get_client_ip()
        blocked, retry = rate_limit_is_blocked(ip, "staff_pin", 10, 300)
        if blocked:
            self.send_json(429, {"error": {"message": f"تم حظر المحاولات مؤقتاً — انتظر {retry} ثانية"}})
            return False
        if self.verify_staff(data, pin):
            rate_limit_record(ip, "staff_pin", 300, reset=True)
            return True
        rate_limit_record(ip, "staff_pin", 300, reset=False)
        self.send_json(401, {"error": {"message": "رمز الموظف غير صحيح"}})
        return False

    def is_room_authorized(self, data: dict, room: str, pin: str = "", device_id: str = "") -> bool:
        clean_room = normalize_digits(room)
        clean_pin = normalize_digits(pin)
        if clean_pin and self.verify_staff(data, clean_pin):
            return True
        if clean_room and len(clean_pin) == 4 and clean_pin.isdigit():
            g = data.get("guests", {}).get(clean_room)
            if g and str(g.get("cast_pin", "")).strip() == clean_pin:
                return True
        clean_dev = re.sub(r"[^a-zA-Z0-9_-]", "", str(device_id or ""))[:32]
        if clean_room and clean_dev:
            with tv_screens_lock:
                reg = dict((data.get("screens_registry") or {}).get(f"room-{clean_room}") or {})
                live_room = dict(tv_screens.get(f"room-{clean_room}") or {})
                live_sim = dict(tv_screens.get(f"sim-{clean_room}") or {})
            bound_real = str(live_room.get("device_id") or reg.get("device_id") or "").strip()
            if bound_real and clean_dev == bound_real:
                return True
            req_ip = self.get_client_ip()
            bound_peer = str(
                live_room.get("peer_ip") or reg.get("peer_ip") or live_room.get("ip") or reg.get("ip") or ""
            ).strip()
            bound_plat = str(live_room.get("platform") or reg.get("platform") or "").strip()
            if (
                bound_plat == "android_tv"
                and clean_dev.startswith("atv-")
                and bound_peer
                and req_ip not in ("", "127.0.0.1", "::1", "unknown")
                and req_ip == bound_peer
            ):
                return True
            bound_sim = str(live_sim.get("device_id") or "").strip()
            if bound_sim and clean_dev == bound_sim and not bound_real:
                return True
        return False

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/masaken.apk":
            self.serve_apk_file(head_only=False)
            return
        if parsed.path.startswith("/api/"):
            self.handle_api_get(parsed.path, urllib.parse.parse_qs(parsed.query))
            return

        rel = urllib.parse.unquote(parsed.path.lstrip("/"))
        for bad in BLOCKED_PREFIXES:
            if rel == bad or rel.startswith(bad):
                self.send_error(403, "Forbidden")
                return
        super().do_GET()

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/media/upload":
            self.handle_media_upload(urllib.parse.parse_qs(parsed.query))
            return
        if parsed.path == "/api/staff/channel1/upload":
            self.handle_channel1_upload(urllib.parse.parse_qs(parsed.query))
            return
        if parsed.path == "/api/staff/apk/upload":
            self.handle_apk_upload(urllib.parse.parse_qs(parsed.query))
            return
        if parsed.path == "/api/staff/apps/upload":
            self.handle_fleet_app_upload(urllib.parse.parse_qs(parsed.query))
            return
        if parsed.path == "/api/staff/logo/upload":
            self.handle_logo_upload(urllib.parse.parse_qs(parsed.query))
            return
        if not parsed.path.startswith("/api/"):
            self.send_error(405, "Method Not Allowed")
            return
        self.handle_api_post(parsed.path)

    def stream_file_with_range(self, file_path: str, mime: str, head_only: bool = False):
        """Serve a disk file with HTTP Accept-Ranges / 206 Partial Content support."""
        if not file_path or not os.path.exists(file_path):
            self.send_json(404, {"error": {"message": "الملف غير موجود"}})
            return
        file_size = os.path.getsize(file_path)
        range_hdr = self.headers.get("Range")
        start = 0
        end = file_size - 1
        status = 200

        if range_hdr and file_size > 0:
            m = re.match(r"bytes=(\d*)-(\d*)", range_hdr.strip())
            if m:
                s_str, e_str = m.group(1), m.group(2)
                if s_str:
                    start = int(s_str)
                    end = int(e_str) if e_str else file_size - 1
                elif e_str:
                    suffix = int(e_str)
                    start = max(0, file_size - suffix)
                    end = file_size - 1
                if start >= file_size or end < start:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{file_size}")
                    self.end_headers()
                    return
                end = min(end, file_size - 1)
                status = 206

        length = max(0, end - start + 1) if file_size > 0 else 0
        self.send_response(status)
        self.send_header("Content-Type", mime or "application/octet-stream")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
        self.end_headers()
        if head_only or length == 0:
            return

        try:
            with open(file_path, "rb") as f:
                f.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = f.read(min(65536, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def serve_media_file(self, qs: dict, head_only: bool = False):
        """Serve the currently active room cast media with HTTP Range (206) support."""
        room = normalize_digits((qs.get("room") or [""])[0])
        pin = normalize_digits((qs.get("pin") or [""])[0])
        media_id = (qs.get("id") or [""])[0].strip()
        if not verify_room_pin_db(room, pin):
            self.send_json(403, {"error": {"message": "رمز الغرفة غير صحيح"}})
            return
        with media_lock:
            entry = media_cast_state.get(room)
        if not entry or entry.get("id") != media_id or not os.path.exists(entry.get("path", "")):
            self.send_json(404, {"error": {"message": "لا يوجد محتوى نشط"}})
            return
        self.stream_file_with_range(entry["path"], entry.get("mime") or "application/octet-stream", head_only=head_only)

    def serve_channel1_video(self, head_only: bool = False):
        """Serve the persistent Hotel Channel 1 promotional/welcome video."""
        with db_lock:
            data = load_db()
            ch1 = data.get("hotel_channel1")
        if not ch1 or not ch1.get("path") or not os.path.exists(ch1.get("path")):
            self.send_json(404, {"error": {"message": "لم يتم رفع فيديو القناة الأولى بعد"}})
            return
        self.stream_file_with_range(ch1["path"], ch1.get("mime") or "video/mp4", head_only=head_only)

    def serve_apk_file(self, head_only: bool = False):
        """Serve the locally hosted Masaken Android TV APK for LAN install & self-update."""
        if not os.path.exists(APK_FILE_PATH):
            self.send_json(404, {"error": {"message": "لا توجد نسخة APK مرفوعة على السيرفر بعد"}})
            return
        self.stream_file_with_range(APK_FILE_PATH, "application/vnd.android.package-archive", head_only=head_only)

    def serve_logo_file(self, head_only: bool = False):
        with db_lock:
            data = load_db()
            logo = data.get("hotel_logo") or {}
        lpath = logo.get("path") or ""
        if not lpath or not os.path.exists(lpath):
            self.send_json(404, {"error": {"message": "لا يوجد شعار مخصص"}})
            return
        self.stream_file_with_range(lpath, logo.get("mime") or "image/png", head_only=head_only)

    def handle_logo_upload(self, qs: dict):
        pin = normalize_digits((qs.get("pin") or [self.headers.get("X-Staff-Pin") or ""])[0])
        with db_lock:
            data = load_db()
            if not self.require_staff_or_reply(data, pin):
                return
        length, ok = self.read_binary_upload(MAX_LOGO_BYTES)
        if not ok:
            return
        raw_name = urllib.parse.unquote((qs.get("name") or [self.headers.get("X-File-Name") or "logo.png"])[0]).strip()
        filename = os.path.basename(raw_name)[:80] or "logo.png"
        ext = os.path.splitext(filename)[1].lower()
        raw_ct = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        logo_mimes = {
            "image/png": ".png",
            "image/jpeg": ".jpg",
            "image/jpg": ".jpg",
            "image/webp": ".webp",
            "image/svg+xml": ".svg",
        }
        logo_exts = {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
            ".svg": "image/svg+xml",
        }
        if raw_ct in logo_mimes:
            suffix = logo_mimes[raw_ct]
            mime = "image/jpeg" if raw_ct == "image/jpg" else raw_ct
        elif ext in logo_exts:
            suffix = ext
            mime = logo_exts[ext]
        else:
            self.send_json(415, {"error": {"message": "يرجى اختيار صورة صالحة للشعار (PNG / JPG / SVG / WebP)"}})
            return

        tok = uuid.uuid4().hex[:8]
        dest = os.path.join(CHANNEL1_DIR, f"hotel_logo_{tok}{suffix}")
        if not self.write_request_body_to_file(dest, length):
            return
        with db_lock:
            data = load_db()
            prev = data.get("hotel_logo") or {}
            ver = int(prev.get("version") or 0) + 1
            data["hotel_logo"] = {
                "filename": filename,
                "mime": mime,
                "size": length,
                "version": ver,
                "path": dest,
                "updated_at": now_iso(),
            }
            save_db(data)
        old_p = prev.get("path")
        if old_p and old_p != dest and os.path.exists(old_p):
            try:
                os.unlink(old_p)
            except OSError:
                pass
        self.send_json(200, {"ok": True, "logo_url": f"/api/hotel/logo?v={ver}"})

    def _sync_maqam_apk_into_dist(self, src_apk: str, parsed_meta: dict):
        tmp = APK_FILE_PATH + ".tmp"
        shutil.copy2(src_apk, tmp)
        os.replace(tmp, APK_FILE_PATH)
        with db_lock:
            data = load_db()
            data["apk_info"] = {
                "filename": "masaken.apk",
                "size": int(parsed_meta.get("size") or os.path.getsize(APK_FILE_PATH)),
                "sha256": parsed_meta.get("sha256") or "",
                "version_code": int(parsed_meta.get("version_code") or 0),
                "version_name": parsed_meta.get("version_name") or "",
                "updated_at": now_iso(),
            }
            save_db(data)

    def handle_fleet_app_upload(self, qs: dict):
        pin = normalize_digits((qs.get("pin") or [self.headers.get("X-Staff-Pin") or ""])[0])
        app_key = str((qs.get("app_key") or [""])[0]).strip().lower()
        with db_lock:
            data = load_db()
            if not self.require_staff_or_reply(data, pin):
                return
        if app_key not in apk_fleet_manager.TRACKED_APPS:
            self.send_json(400, {"error": {"message": "تطبيق غير معروف"}})
            return
        length, ok = self.read_binary_upload(MAX_APK_BYTES)
        if not ok:
            return
        raw_name = urllib.parse.unquote((qs.get("name") or [self.headers.get("X-File-Name") or f"{app_key}.apk"])[0]).strip()
        filename = os.path.basename(raw_name)[:100] or f"{app_key}.apk"
        fd, tmp_up = tempfile.mkstemp(prefix="fleet_up_", suffix=os.path.splitext(filename)[1].lower() or ".apk")
        os.close(fd)
        try:
            if not self.write_request_body_to_file(tmp_up, length):
                return
            meta = fleet_mgr.store_uploaded_bundle(
                app_key,
                tmp_up,
                filename,
                sync_maqam_cb=self._sync_maqam_apk_into_dist,
            )
            self.send_json(200, {"ok": True, "app": {k: v for k, v in meta.items() if k != "files"}})
        except Exception as exc:
            self.send_json(400, {"error": {"message": str(exc)}})
        finally:
            try:
                if os.path.exists(tmp_up):
                    os.unlink(tmp_up)
            except OSError:
                pass

    def handle_apk_upload(self, qs: dict):
        """Allow hotel admin to upload/replace the local Android TV APK (/masaken.apk)."""
        pin = normalize_digits((qs.get("pin") or [self.headers.get("X-Staff-Pin") or ""])[0])
        with db_lock:
            data = load_db()
            if not self.require_staff_or_reply(data, pin):
                return

        length, ok = self.read_binary_upload(MAX_APK_BYTES)
        if not ok:
            return
        raw_name = urllib.parse.unquote((qs.get("name") or ["masaken.apk"])[0]).strip()
        filename = os.path.basename(raw_name)[:80] or "masaken.apk"
        if not filename.lower().endswith(".apk"):
            self.send_json(415, {"error": {"message": "يرجى رفع ملف بصيغة .apk صالحة"}})
            return

        tmp_path = APK_FILE_PATH + ".tmp"
        if not self.write_request_body_to_file(tmp_path, length):
            return
        os.replace(tmp_path, APK_FILE_PATH)

        parsed_meta = apk_fleet_manager.parse_apk_file(APK_FILE_PATH)
        try:
            fleet_mgr.store_uploaded_bundle("maqam", APK_FILE_PATH, filename)
        except Exception:
            pass

        with db_lock:
            data = load_db()
            data["apk_info"] = {
                "filename": filename,
                "size": length,
                "sha256": parsed_meta.get("sha256") or "",
                "version_code": int(parsed_meta.get("version_code") or 0),
                "version_name": parsed_meta.get("version_name") or "",
                "updated_at": now_iso(),
            }
            save_db(data)
            payload = get_apk_info_payload(data)
        self.send_json(200, payload)

    def serve_channels_m3u(self, head_only: bool = False):
        """Build #EXTM3U playlist placing Hotel Channel #1 first, then curated Saudi/Arabic channels."""
        host = (self.headers.get("Host") or "127.0.0.1:8899").strip()
        proto = (self.headers.get("X-Forwarded-Proto") or "http").split(",")[0].strip()
        base = f"{proto}://{host}"
        with db_lock:
            data = load_db()
            ch1 = data.get("hotel_channel1")
            curated = list(data.get("iptv_channels") or [])
            custom_m3u = str((data.get("hotel_settings") or {}).get("iptv_m3u_url") or "").strip()

        lines = ["#EXTM3U"]
        if ch1 and ch1.get("path") and os.path.exists(ch1.get("path")):
            title = str(ch1.get("title") or "مساكن النزهة — القناة الترحيبية").replace("\n", " ").replace("\r", " ").strip()
            ver = int(ch1.get("version") or 1)
            lines.append(f'#EXTINF:-1 tvg-id="masaken-ch1" group-title="الفندق",{title}')
            lines.append(f"{base}/api/channel1/video?v={ver}")

        for idx, item in enumerate(curated):
            if not isinstance(item, dict) or not item.get("enabled", True):
                continue
            name = str(item.get("name") or "").replace("\n", " ").replace("\r", " ").strip()
            url = str(item.get("url") or "").strip()
            group = str(item.get("group") or "قنوات عربية").replace('"', "").replace("\n", " ").strip()
            cid = str(item.get("id") or f"ch_{idx + 2}").replace('"', "").strip()
            if not name or not url:
                continue
            full_url = f"{base}{url}" if url.startswith("/") else url
            lines.append(f'#EXTINF:-1 tvg-id="{cid}" group-title="{group}",{name}')
            lines.append(full_url)

        if custom_m3u and os.path.exists(CACHED_M3U_PATH):
            try:
                with open(CACHED_M3U_PATH, "r", encoding="utf-8", errors="ignore") as f:
                    for raw_line in f:
                        s = raw_line.rstrip("\r\n")
                        if not s or s.strip().upper().startswith("#EXTM3U"):
                            continue
                        lines.append(s)
            except OSError:
                pass

        raw = ("\n".join(lines) + "\n").encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "audio/x-mpegurl; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        if not head_only:
            self.wfile.write(raw)

    def read_binary_upload(self, max_bytes: int):
        """Validate Content-Length and return (length, ok) or send an error response."""
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            length = 0
        if length <= 0 or length > max_bytes:
            mb = max_bytes // (1024 * 1024)
            self.send_json(400, {"error": {"message": f"حجم الملف غير مسموح (الحد الأقصى {mb} ميجابايت)"}})
            return 0, False
        return length, True

    def write_request_body_to_file(self, dest_path: str, length: int) -> bool:
        """Stream exactly length bytes from self.rfile to dest_path."""
        try:
            remaining = length
            written = 0
            with open(dest_path, "wb") as out:
                while remaining > 0:
                    chunk = self.rfile.read(min(65536, remaining))
                    if not chunk:
                        break
                    out.write(chunk)
                    written += len(chunk)
                    remaining -= len(chunk)
            if written != length:
                try:
                    os.unlink(dest_path)
                except OSError:
                    pass
                self.send_json(400, {"error": {"message": "انقطع رفع الملف قبل اكتماله"}})
                return False
            return True
        except Exception:
            try:
                if os.path.exists(dest_path):
                    os.unlink(dest_path)
            except OSError:
                pass
            self.send_json(500, {"error": {"message": "تعذر حفظ الملف على السيرفر"}})
            return False

    def handle_channel1_upload(self, qs: dict):
        """Upload persistent Hotel Welcome Video locked permanently as Channel #1."""
        pin = normalize_digits((qs.get("pin") or [self.headers.get("X-Staff-Pin") or ""])[0])
        with db_lock:
            data = load_db()
            if not self.require_staff_or_reply(data, pin):
                return

        length, ok = self.read_binary_upload(MAX_CHANNEL1_BYTES)
        if not ok:
            return

        raw_name = urllib.parse.unquote((qs.get("name") or [self.headers.get("X-File-Name") or "welcome.mp4"])[0]).strip()
        filename = os.path.basename(raw_name)[:80] or "welcome.mp4"
        title = urllib.parse.unquote((qs.get("title") or ["مساكن النزهة — القناة الترحيبية"])[0]).strip()[:80]
        if not title:
            title = "مساكن النزهة — القناة الترحيبية"
        raw_ct = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        ext = os.path.splitext(filename)[1].lower()
        if raw_ct in ALLOWED_MEDIA_MIME and ALLOWED_MEDIA_MIME[raw_ct][0] == "video":
            suffix = ALLOWED_MEDIA_MIME[raw_ct][1]
            mime = raw_ct
        elif ext in ALLOWED_EXT_TO_MIME and ALLOWED_EXT_TO_MIME[ext][0] == "video":
            suffix = ext
            mime = ALLOWED_EXT_TO_MIME[ext][1]
        else:
            self.send_json(415, {"error": {"message": "يرجى اختيار ملف فيديو صالح للقناة (MP4 / MOV / WebM)"}})
            return

        tok = uuid.uuid4().hex[:12]
        dest_path = os.path.join(CHANNEL1_DIR, f"channel1_{tok}{suffix}")
        if not self.write_request_body_to_file(dest_path, length):
            return

        with db_lock:
            data = load_db()
            prev = data.get("hotel_channel1") or {}
            ver = int(prev.get("version") or 0) + 1
            entry = {
                "title": title,
                "group": "الفندق",
                "filename": filename,
                "mime": mime,
                "size": length,
                "version": ver,
                "path": dest_path,
                "updated_at": now_iso(),
            }
            data["hotel_channel1"] = entry
            save_db(data)

        old_path = prev.get("path")
        if old_path and old_path != dest_path:
            try:
                if os.path.exists(old_path):
                    os.unlink(old_path)
            except OSError:
                pass

        info = {k: v for k, v in entry.items() if k != "path"}
        info["url"] = f"/api/channel1/video?v={ver}"
        self.send_json(200, {"ok": True, "active": True, "channel": info})

    def handle_media_upload(self, qs: dict):
        """Stream an uploaded photo or video from a verified room guest to temp storage."""
        global media_seq
        room = normalize_digits((qs.get("room") or [""])[0])
        pin = normalize_digits((qs.get("pin") or [""])[0])
        if not verify_room_pin_db(room, pin):
            self.send_json(403, {"error": {"message": "رمز الغرفة غير صحيح أو انتهت الجلسة"}})
            return

        length, ok = self.read_binary_upload(MAX_MEDIA_BYTES)
        if not ok:
            return

        raw_name = urllib.parse.unquote((qs.get("name") or [self.headers.get("X-File-Name") or "media"])[0]).strip()
        filename = os.path.basename(raw_name)[:80] or "media"
        raw_ct = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        ext = os.path.splitext(filename)[1].lower()

        if raw_ct in ALLOWED_MEDIA_MIME:
            kind, suffix = ALLOWED_MEDIA_MIME[raw_ct]
            mime = "image/jpeg" if raw_ct == "image/jpg" else raw_ct
        elif ext in ALLOWED_EXT_TO_MIME:
            kind, mime = ALLOWED_EXT_TO_MIME[ext]
            suffix = ext
        else:
            self.send_json(415, {"error": {"message": "صيغة الملف غير مدعومة. استخدم صور JPG/PNG أو فيديو MP4/MOV/WebM"}})
            return

        tok = uuid.uuid4().hex[:16]
        dest_path = os.path.join(MEDIA_DIR, f"room_{room}_{tok}{suffix}")
        if not self.write_request_body_to_file(dest_path, length):
            return

        with media_lock:
            media_seq += 1
            ver = media_seq
            prev = media_cast_state.get(room)
            entry = {
                "id": tok,
                "room": room,
                "kind": kind,
                "mime": mime,
                "filename": filename,
                "size": length,
                "version": ver,
                "paused": False,
                "muted": False,
                "path": dest_path,
                "created_at": now_iso(),
            }
            media_cast_state[room] = entry
            meta = public_media_meta(entry, pin)

        if prev and prev.get("path") and prev["path"] != dest_path:
            try:
                if os.path.exists(prev["path"]):
                    os.unlink(prev["path"])
            except OSError:
                pass

        push_rtc_signal(f"tvip-cast-{room}-{pin}", {"type": "media-start", "media": meta})
        self.send_json(200, {"ok": True, "media": meta})

    def handle_api_get(self, path: str, qs: dict):
        if path in ("/api/health", "/api/discover"):
            self.send_json(
                200,
                {
                    "ok": True,
                    "service": SERVICE_SIGNATURE,
                    "hostname": socket.gethostname(),
                    "mode": "local",
                    "apk_available": os.path.exists(APK_FILE_PATH),
                    "apk_url": "/masaken.apk",
                    "time": now_iso(),
                },
            )
            return

        if path == "/api/apk/info":
            with db_lock:
                data = load_db()
                payload = get_apk_info_payload(data)
            self.send_json(200, payload)
            return

        if path == "/api/apk/download":
            self.serve_apk_file(head_only=False)
            return

        if path == "/api/settings":
            with db_lock:
                data = load_db()
                settings = dict(data.get("hotel_settings", DEFAULT_SETTINGS))
                logo = data.get("hotel_logo") or {}
                slides = list(data.get("lobby_slides") or [])
            if PUBLIC_URL.startswith(("http://", "https://")):
                settings["public_url"] = PUBLIC_URL
            settings["hotel_logo_url"] = (
                f"/api/hotel/logo?v={int(logo.get('version') or 1)}"
                if logo.get("path") and os.path.exists(logo.get("path", ""))
                else None
            )
            settings["lobby_slides"] = slides
            self.send_json(200, settings)
            return

        if path == "/api/hotel/logo":
            self.serve_logo_file(head_only=False)
            return

        if path == "/api/lobby/slides":
            with db_lock:
                data = load_db()
                slides = list(data.get("lobby_slides") or [])
            self.send_json(200, {"ok": True, "slides": slides})
            return

        if path == "/api/guest":
            room = normalize_digits((qs.get("room") or [""])[0])
            if not room:
                self.send_json(200, None)
                return
            pin = normalize_digits((qs.get("pin") or [""])[0])
            staff_pin = normalize_digits((qs.get("staff_pin") or [self.headers.get("X-Staff-Pin") or ""])[0])
            dev_id = (qs.get("device_id") or [self.headers.get("X-TV-Device") or ""])[0].strip()
            with db_lock:
                data = load_db()
                g = data["guests"].get(room)
                if not g:
                    self.send_json(200, None)
                    return
                authorized = self.is_room_authorized(data, room, pin=staff_pin or pin, device_id=dev_id)
                if authorized:
                    self.send_json(200, g)
                else:
                    self.send_json(
                        200,
                        {
                            "room_number": g.get("room_number") or room,
                            "full_name": g.get("full_name") or "",
                            "preferred_lang": g.get("preferred_lang") or "ar",
                            "pin_set": bool(g.get("cast_pin")),
                        },
                    )
            return

        if path == "/api/requests":
            room = normalize_digits((qs.get("room") or [""])[0])
            status = (qs.get("status") or [""])[0].strip().lower()
            pin = normalize_digits((qs.get("pin") or [""])[0])
            staff_pin = normalize_digits((qs.get("staff_pin") or [self.headers.get("X-Staff-Pin") or ""])[0])
            dev_id = (qs.get("device_id") or [self.headers.get("X-TV-Device") or ""])[0].strip()
            with db_lock:
                data = load_db()
                if room:
                    if not self.is_room_authorized(data, room, pin=staff_pin or pin, device_id=dev_id):
                        self.send_json(403, {"error": {"message": "رمز الغرفة مطلوب أو غير صحيح"}})
                        return
                else:
                    if not self.require_staff_or_reply(data, staff_pin or pin):
                        return
                rows = list(data.get("requests", []))
            if room:
                rows = [r for r in rows if str(r.get("room_number", "")) == room]
            if status:
                rows = [r for r in rows if str(r.get("status", "")) == status]
            rows.sort(key=lambda r: str(r.get("created_at", "")), reverse=True)
            self.send_json(200, rows[:80])
            return

        if path == "/api/notifications":
            room = normalize_digits((qs.get("room") or [""])[0])
            after = (qs.get("after") or [""])[0].strip()
            latest_only = (qs.get("latest") or [""])[0].strip() == "1"
            pin = normalize_digits((qs.get("pin") or [""])[0])
            staff_pin = normalize_digits((qs.get("staff_pin") or [self.headers.get("X-Staff-Pin") or ""])[0])
            dev_id = (qs.get("device_id") or [self.headers.get("X-TV-Device") or ""])[0].strip()
            with db_lock:
                data = load_db()
                rows = list(data.get("notifications", []))
                room_allowed = bool(room) and self.is_room_authorized(
                    data, room, pin=staff_pin or pin, device_id=dev_id
                )
            if room_allowed:
                rows = [r for r in rows if r.get("room_number") in (None, "", room)]
            else:
                rows = [r for r in rows if r.get("room_number") in (None, "")]
            if after:
                rows = [r for r in rows if str(r.get("created_at", "")) > after]
            rows.sort(key=lambda r: str(r.get("created_at", "")))
            if latest_only:
                self.send_json(200, rows[-1:] if rows else [])
            else:
                self.send_json(200, rows[-20:])
            return

        if path == "/api/notifications/latest-global":
            with db_lock:
                data = load_db()
                rows = [r for r in data.get("notifications", []) if r.get("room_number") in (None, "")]
            rows.sort(key=lambda r: str(r.get("created_at", "")), reverse=True)
            self.send_json(200, rows[0] if rows else None)
            return

        if path == "/api/rtc/poll":
            channel = (qs.get("channel") or [""])[0].strip()
            try:
                after = int((qs.get("after") or ["0"])[0])
            except ValueError:
                after = 0
            with rtc_lock:
                items = rtc_channels.get(channel, [])
                matched = [{"seq": s, "payload": p} for (s, p) in items if s > after]
                last_seq = items[-1][0] if items else after
            self.send_json(200, {"messages": matched, "lastSeq": last_seq})
            return

        if path == "/api/widgets":
            y, m, d, today_str = riyadh_today()
            city, country, lat, lon = get_hotel_coords_and_city()
            loc_sig = f"{city}|{country}|{lat:.4f}|{lon:.4f}"
            with widgets_lock:
                cache = load_widgets_cache()
            p_map = cache.get("prayers_by_date") or {}
            cached_today = p_map.get(today_str) if cache.get("loc_sig") == loc_sig else None
            if cached_today and all(k in cached_today for k in ("Fajr", "Dhuhr", "Asr", "Maghrib", "Isha")):
                prayers = cached_today
                prayers_source = "aladhan_cache"
            else:
                prayers = compute_jeddah_prayers(y, m, d, lat=lat, lon=lon)
                prayers_source = "umm_alqura_math"
            self.send_json(
                200,
                {
                    "date": today_str,
                    "city": city,
                    "prayers": prayers,
                    "prayers_source": prayers_source,
                    "weather": cache.get("weather") if cache.get("loc_sig") == loc_sig else None,
                },
            )
            return

        if path == "/api/channel1/info":
            with db_lock:
                data = load_db()
                ch1 = data.get("hotel_channel1")
            if not ch1 or not ch1.get("path") or not os.path.exists(ch1.get("path")):
                self.send_json(200, {"active": False, "channel": None})
                return
            info = {k: v for k, v in ch1.items() if k != "path"}
            info["url"] = f"/api/channel1/video?v={int(ch1.get('version') or 1)}"
            self.send_json(200, {"active": True, "channel": info})
            return

        if path == "/api/channel1/video":
            self.serve_channel1_video(head_only=False)
            return

        if path == "/api/channels.m3u":
            self.serve_channels_m3u(head_only=False)
            return

        if path == "/api/media/current":
            room = normalize_digits((qs.get("room") or [""])[0])
            pin = normalize_digits((qs.get("pin") or [""])[0])
            if not verify_room_pin_db(room, pin):
                self.send_json(403, {"active": False, "media": None})
                return
            with media_lock:
                entry = media_cast_state.get(room)
                meta = public_media_meta(entry, pin) if entry and os.path.exists(entry.get("path", "")) else None
            self.send_json(200, {"active": bool(meta), "media": meta})
            return

        if path == "/api/media/file":
            self.serve_media_file(qs, head_only=False)
            return

        self.send_json(404, {"error": {"message": "Endpoint not found"}})

    def handle_api_post(self, path: str):
        body = self.read_json_body()

        if path == "/api/guest/sync-pin":
            room = normalize_digits(body.get("room"))
            pin = normalize_digits(body.get("pin"))
            staff_pin = normalize_digits(body.get("staff_pin") or self.headers.get("X-Staff-Pin") or "")
            dev_id = re.sub(r"[^a-zA-Z0-9_-]", "", str(body.get("device_id") or self.headers.get("X-TV-Device") or ""))[:32]
            if not room or len(pin) != 4 or not pin.isdigit():
                self.send_json(400, {"error": {"message": "Invalid room or PIN"}})
                return
            with db_lock:
                data = load_db()
                g = data["guests"].get(room)
                if g and g.get("cast_pin"):
                    if self.is_room_authorized(data, room, pin=staff_pin or pin, device_id=dev_id):
                        self.send_json(200, g)
                    else:
                        self.send_json(403, {"error": {"message": "غير مصرح بتعديل رمز هذه الغرفة"}})
                    return
                if not g:
                    g = {
                        "room_number": room,
                        "full_name": "",
                        "cast_pin": pin,
                        "preferred_lang": "ar",
                    }
                    data["guests"][room] = g
                    save_db(data)
                else:
                    g["cast_pin"] = pin
                    save_db(data)
                self.send_json(200, g)
            return

        if path == "/api/verify-pin":
            ip = self.get_client_ip()
            blocked, retry = rate_limit_is_blocked(ip, "guest_pin", 12, 300)
            if blocked:
                self.send_json(429, {"valid": False, "error": {"message": f"تم إيقاف التحقق مؤقتاً — انتظر {retry} ثانية"}})
                return
            room = normalize_digits(body.get("room"))
            pin = normalize_digits(body.get("pin"))
            if not room or len(pin) != 4 or not pin.isdigit():
                rate_limit_record(ip, "guest_pin", 300, reset=False)
                self.send_json(200, {"valid": False, "full_name": None, "preferred_lang": "ar"})
                return
            with db_lock:
                data = load_db()
                g = data["guests"].get(room)
                if not g or not g.get("cast_pin"):
                    rate_limit_record(ip, "guest_pin", 300, reset=False)
                    self.send_json(200, {"valid": False, "full_name": None, "preferred_lang": "ar"})
                    return
                valid = str(g.get("cast_pin", "")).strip() == pin
                if valid:
                    rate_limit_record(ip, "guest_pin", 300, reset=True)
                else:
                    rate_limit_record(ip, "guest_pin", 300, reset=False)
                self.send_json(
                    200,
                    {
                        "valid": valid,
                        "full_name": (g.get("full_name") or None) if valid else None,
                        "preferred_lang": g.get("preferred_lang") or "ar",
                    },
                )
            return

        if path == "/api/requests":
            room = normalize_digits(body.get("room_number"))
            req_type = str(body.get("request_type") or "").strip()
            pin = normalize_digits(body.get("pin"))
            staff_pin = normalize_digits(body.get("staff_pin") or self.headers.get("X-Staff-Pin") or "")
            dev_id = re.sub(r"[^a-zA-Z0-9_-]", "", str(body.get("device_id") or self.headers.get("X-TV-Device") or ""))[:32]
            if not room or not req_type:
                self.send_json(400, {"error": {"message": "رقم الغرفة ونوع الطلب مطلوبان"}})
                return
            with db_lock:
                data = load_db()
                if not self.is_room_authorized(data, room, pin=staff_pin or pin, device_id=dev_id):
                    self.send_json(403, {"error": {"message": "رمز الغرفة غير صحيح أو انتهت الجلسة"}})
                    return
                row = {
                    "id": str(uuid.uuid4()),
                    "room_number": room,
                    "request_type": req_type,
                    "status": "pending",
                    "created_at": now_iso(),
                    "completed_at": None,
                }
                data["requests"].append(row)
                save_db(data)
            self.send_json(200, {"data": [row], "error": None})
            return

        if path == "/api/rtc/send":
            ip = self.get_client_ip()
            blocked, retry = rate_limit_is_blocked(ip, "rtc_send", 120, 30)
            if blocked:
                self.send_json(429, {"error": {"message": f"معدل طلبات البث مرتفع ({retry}ث)"}})
                return
            rate_limit_record(ip, "rtc_send", 30, reset=False)
            channel = str(body.get("channel") or "").strip()
            payload = body.get("payload")
            if not channel or not isinstance(payload, dict):
                self.send_json(400, {"error": {"message": "Invalid RTC payload"}})
                return
            seq = push_rtc_signal(channel, payload)
            self.send_json(200, {"ok": True, "seq": seq})
            return

        if path == "/api/media/control":
            room = normalize_digits(body.get("room"))
            pin = normalize_digits(body.get("pin"))
            action = str(body.get("action") or "").strip().lower()
            if not verify_room_pin_db(room, pin):
                self.send_json(403, {"error": {"message": "رمز الغرفة غير صحيح"}})
                return
            if action == "stop":
                clear_room_media(room, notify_pin=pin)
                self.send_json(200, {"ok": True, "active": False})
                return
            with media_lock:
                entry = media_cast_state.get(room)
                if not entry:
                    self.send_json(200, {"ok": True, "active": False})
                    return
                if action == "pause":
                    entry["paused"] = True
                elif action == "play":
                    entry["paused"] = False
                elif action == "mute":
                    entry["muted"] = True
                elif action == "unmute":
                    entry["muted"] = False
                meta = public_media_meta(entry, pin)
            push_rtc_signal(f"tvip-cast-{room}-{pin}", {"type": "media-control", "action": action, "media": meta})
            self.send_json(200, {"ok": True, "active": True, "media": meta})
            return

        if path == "/api/staff/login":
            ip = self.get_client_ip()
            blocked, retry = rate_limit_is_blocked(ip, "staff_pin", 10, 300)
            if blocked:
                self.send_json(429, {"ok": False, "error": {"message": f"محاولات دخول كثيرة — انتظر {retry} ثانية"}})
                return
            pin = normalize_digits(body.get("pin"))
            with db_lock:
                data = load_db()
                ok = self.verify_staff(data, pin)
            rate_limit_record(ip, "staff_pin", 300, reset=ok)
            self.send_json(200, {"ok": ok, "localMode": True})
            return

        if path == "/api/staff/guests":
            pin = normalize_digits(body.get("pin"))
            with db_lock:
                data = load_db()
                if not self.require_staff_or_reply(data, pin):
                    return
                guests = sorted(data.get("guests", {}).values(), key=sort_room_key)
            self.send_json(200, {"data": guests, "error": None, "localMode": True})
            return

        if path == "/api/staff/checkin":
            pin = normalize_digits(body.get("pin"))
            room = normalize_digits(body.get("room"))
            full_name = str(body.get("full_name") or "").strip()
            lang = "en" if body.get("lang") == "en" else "ar"
            with db_lock:
                data = load_db()
                if not self.require_staff_or_reply(data, pin):
                    return
                if not room:
                    self.send_json(400, {"data": None, "error": {"message": "رقم الغرفة مطلوب"}})
                    return
                old_pin = str((data["guests"].get(room) or {}).get("cast_pin") or "")
                row = {
                    "room_number": room,
                    "full_name": full_name,
                    "cast_pin": gen_pin(old_pin),
                    "preferred_lang": lang,
                }
                data["guests"][room] = row
                save_db(data)
            clear_room_media(room, notify_pin=old_pin, full_reset=True)
            self.send_json(200, {"data": row, "error": None})
            return

        if path == "/api/staff/checkout":
            pin = normalize_digits(body.get("pin"))
            room = normalize_digits(body.get("room"))
            with db_lock:
                data = load_db()
                if not self.require_staff_or_reply(data, pin):
                    return
                old = data["guests"].get(room, {})
                old_pin = str(old.get("cast_pin") or "")
                row = {
                    "room_number": room,
                    "full_name": "",
                    "cast_pin": gen_pin(old_pin),
                    "preferred_lang": old.get("preferred_lang", "ar"),
                }
                data["guests"][room] = row
                save_db(data)
                auto_wipe = str((data.get("hotel_settings") or {}).get("auto_clear_apps_checkout") or "0") == "1"
            clear_room_media(room, notify_pin=old_pin, full_reset=True)
            if auto_wipe and room:
                with tv_screens_lock:
                    scr = dict(tv_screens.get(f"room-{room}") or {})
                tv_ip = str(scr.get("ip") or "").strip()
                if tv_ip and not tv_ip.startswith("127.") and scr.get("platform") == "android_tv":
                    threading.Thread(
                        target=fleet_mgr.clear_guest_apps_on_tv,
                        args=(tv_ip,),
                        daemon=True,
                    ).start()
            self.send_json(200, {"data": row, "error": None})
            return

        if path == "/api/staff/notify":
            pin = normalize_digits(body.get("pin"))
            target_room = normalize_digits(body.get("room"))
            msg = str(body.get("message") or "").strip()
            with db_lock:
                data = load_db()
                if not self.require_staff_or_reply(data, pin):
                    return
                if not msg:
                    self.send_json(400, {"error": {"message": "نص الإشعار مطلوب"}})
                    return
                row = {
                    "id": str(uuid.uuid4()),
                    "room_number": target_room or None,
                    "message": msg,
                    "created_at": now_iso(),
                }
                data["notifications"].append(row)
                save_db(data)
            self.send_json(200, {"error": None, "data": row})
            return

        if path == "/api/staff/notifications":
            pin = normalize_digits(body.get("pin"))
            with db_lock:
                data = load_db()
                if not self.require_staff_or_reply(data, pin):
                    return
                rows = list(data.get("notifications", []))
            rows.sort(key=lambda r: str(r.get("created_at", "")), reverse=True)
            self.send_json(200, {"data": rows[:20], "error": None})
            return

        if path == "/api/staff/complete-request":
            pin = normalize_digits(body.get("pin"))
            req_id = str(body.get("request_id") or "").strip()
            with db_lock:
                data = load_db()
                if not self.require_staff_or_reply(data, pin):
                    return
                for r in data.get("requests", []):
                    if str(r.get("id")) == req_id:
                        r["status"] = "done"
                        r["completed_at"] = now_iso()
                        break
                save_db(data)
            self.send_json(200, {"error": None})
            return

        if path == "/api/staff/settings":
            pin = normalize_digits(body.get("pin"))
            settings = body.get("settings") or {}
            loc_changed = False
            with db_lock:
                data = load_db()
                if not self.require_staff_or_reply(data, pin):
                    return
                cur = data.setdefault("hotel_settings", dict(DEFAULT_SETTINGS))
                for k in DEFAULT_SETTINGS:
                    if k not in settings:
                        continue
                    val = str(settings.get(k) or "").strip()
                    if k in ("prayer_city", "prayer_country", "lat", "lon") and val and val != str(cur.get(k) or ""):
                        loc_changed = True
                    if k in ("iptv_m3u_url", "golden_tv_ip"):
                        cur[k] = val
                    elif k == "auto_clear_apps_checkout":
                        cur[k] = "1" if val in ("1", "true", "yes") else "0"
                    elif val:
                        cur[k] = val
                new_tech_pin = normalize_digits(settings.get("tech_pin") or "")
                if len(new_tech_pin) >= 4:
                    data["tech_pin_hash"] = sha256_hex(new_tech_pin)
                save_db(data)
            if "iptv_m3u_url" in settings or loc_changed:
                threading.Thread(
                    target=sync_server_caches_once,
                    kwargs={"force_m3u": ("iptv_m3u_url" in settings), "force_widgets": loc_changed},
                    daemon=True,
                ).start()
            self.send_json(200, {"error": None})
            return

        if path == "/api/staff/lobby/slides":
            pin = normalize_digits(body.get("pin"))
            raw_slides = body.get("slides")
            if not isinstance(raw_slides, list):
                self.send_json(400, {"error": {"message": "صيغة الشرائح غير صالحة"}})
                return
            cleaned = []
            for item in raw_slides[:10]:
                if not isinstance(item, dict):
                    continue
                t_ar = str(item.get("title_ar") or "").strip()[:100]
                b_ar = str(item.get("body_ar") or "").strip()[:320]
                if not t_ar and not b_ar:
                    continue
                cleaned.append({
                    "id": str(item.get("id") or uuid.uuid4().hex[:8]),
                    "tag_ar": str(item.get("tag_ar") or "عرض خاص").strip()[:40],
                    "tag_en": str(item.get("tag_en") or "Featured").strip()[:40],
                    "title_ar": t_ar,
                    "title_en": str(item.get("title_en") or t_ar).strip()[:100],
                    "body_ar": b_ar,
                    "body_en": str(item.get("body_en") or b_ar).strip()[:320],
                    "qr_url": str(item.get("qr_url") or "").strip()[:300],
                    "qr_caption": str(item.get("qr_caption") or "").strip()[:80],
                    "enabled": bool(item.get("enabled", True)),
                })
            with db_lock:
                data = load_db()
                if not self.require_staff_or_reply(data, pin):
                    return
                data["lobby_slides"] = cleaned
                save_db(data)
            self.send_json(200, {"ok": True, "slides": cleaned})
            return

        if path == "/api/staff/logo/delete":
            pin = normalize_digits(body.get("pin"))
            with db_lock:
                data = load_db()
                if not self.require_staff_or_reply(data, pin):
                    return
                prev = data.pop("hotel_logo", None)
                save_db(data)
            if prev and prev.get("path") and os.path.exists(prev.get("path")):
                try:
                    os.unlink(prev["path"])
                except OSError:
                    pass
            self.send_json(200, {"ok": True})
            return

        if path == "/api/staff/channel1/meta":
            pin = normalize_digits(body.get("pin"))
            title = str(body.get("title") or "").strip()[:80]
            with db_lock:
                data = load_db()
                if not self.require_staff_or_reply(data, pin):
                    return
                ch1 = data.get("hotel_channel1")
                if not ch1 or not ch1.get("path") or not os.path.exists(ch1.get("path")):
                    self.send_json(404, {"error": {"message": "لا يوجد فيديو مثبّت حالياً"}})
                    return
                if title:
                    ch1["title"] = title
                    ch1["updated_at"] = now_iso()
                    save_db(data)
                info = {k: v for k, v in ch1.items() if k != "path"}
                info["url"] = f"/api/channel1/video?v={int(ch1.get('version') or 1)}"
            self.send_json(200, {"ok": True, "active": True, "channel": info})
            return

        if path == "/api/staff/channel1/delete":
            pin = normalize_digits(body.get("pin"))
            with db_lock:
                data = load_db()
                if not self.require_staff_or_reply(data, pin):
                    return
                prev = data.pop("hotel_channel1", None)
                save_db(data)
            if prev and prev.get("path") and os.path.exists(prev.get("path")):
                try:
                    os.unlink(prev["path"])
                except OSError:
                    pass
            self.send_json(200, {"ok": True, "active": False, "channel": None})
            return

        if path == "/api/tv/heartbeat":
            room = normalize_digits(body.get("room"))
            mode = "lobby" if str(body.get("mode") or "").strip().lower() == "lobby" else "room"
            screen_state = str(body.get("screen_state") or "portal").strip()[:32]
            app_version = str(body.get("app_version") or "web").strip()[:24]
            platform = str(body.get("platform") or "web").strip()[:24]
            dev_id = re.sub(r"[^a-zA-Z0-9_-]", "", str(body.get("device_id") or ""))[:32]
            reported_ip = str(body.get("local_ip") or "").strip()[:45]
            peer_ip = self.get_client_ip()
            client_ip = reported_ip or peer_ip
            raw_apps = body.get("installed_apps")
            cleaned_apps = {}
            if isinstance(raw_apps, dict):
                for ak, av in raw_apps.items():
                    if ak in apk_fleet_manager.TRACKED_APPS and isinstance(av, dict):
                        cleaned_apps[ak] = {
                            "pkg": str(av.get("pkg") or "")[:64],
                            "version_name": str(av.get("version_name") or "")[:32],
                            "version_code": int(av.get("version_code") or 0),
                        }

            if platform == "simulator":
                screen_id = "sim-lobby" if mode == "lobby" else f"sim-{room or dev_id}"
            elif mode == "lobby":
                screen_id = f"lobby-{dev_id or client_ip}"
            elif room:
                screen_id = f"room-{room}"
            else:
                screen_id = f"unassigned-{dev_id or client_ip}"

            now_ts = time.time()
            now_str = now_iso()
            persist_needed = False
            removed_sids = []
            with tv_screens_lock:
                prev = tv_screens.get(screen_id) or {}
                prev_dev = str(prev.get("device_id") or "").strip()
                # Protect active physical Android TVs from rogue spoofing while allowing
                # legitimate app reinstalls (same non-loopback LAN IP) or offline swaps (> TTL)
                if prev.get("platform") == "android_tv":
                    if platform != "android_tv":
                        self.send_json(200, {"ok": True, "screen_id": screen_id, "commands": []})
                        return
                    if prev_dev and dev_id and prev_dev != dev_id:
                        prev_peer = str(prev.get("peer_ip") or prev.get("ip") or "").strip()
                        is_lan_peer = peer_ip not in ("", "127.0.0.1", "::1", "unknown")
                        same_lan_tv_ip = is_lan_peer and bool(prev_peer) and (peer_ip == prev_peer)
                        prev_offline = (now_ts - float(prev.get("last_seen_ts") or 0)) > ONLINE_TTL_SEC
                        if not same_lan_tv_ip and not prev_offline:
                            self.send_json(200, {"ok": True, "screen_id": screen_id, "commands": []})
                            return

                if platform != "simulator" and dev_id and not screen_id.startswith("unassigned-"):
                    for other_sid in list(tv_screens.keys()):
                        if other_sid == screen_id or other_sid.startswith("sim-"):
                            continue
                        other_rec = tv_screens.get(other_sid) or {}
                        if other_sid == f"unassigned-{dev_id}" or str(other_rec.get("device_id") or "").strip() == dev_id:
                            tv_screens.pop(other_sid, None)
                            tv_commands.pop(other_sid, None)
                            removed_sids.append(other_sid)

                last_saved = float(prev.get("_saved_ts") or 0)
                final_apps = cleaned_apps if cleaned_apps else (prev.get("installed_apps") or {})
                apps_changed = bool(cleaned_apps and cleaned_apps != (prev.get("installed_apps") or {}))
                new_dev = dev_id or prev_dev
                if platform != "simulator" and (
                    not prev
                    or prev.get("ip") != client_ip
                    or prev.get("peer_ip") != peer_ip
                    or prev.get("device_id") != new_dev
                    or prev.get("app_version") != app_version
                    or apps_changed
                    or bool(removed_sids)
                    or (now_ts - last_saved) > 60
                ):
                    persist_needed = True
                    last_saved = now_ts
                rec = {
                    "screen_id": screen_id,
                    "room": room if mode == "room" else "",
                    "mode": mode,
                    "screen_state": screen_state,
                    "app_version": app_version,
                    "platform": platform,
                    "device_id": new_dev,
                    "ip": client_ip,
                    "peer_ip": peer_ip,
                    "installed_apps": final_apps,
                    "last_seen": now_str,
                    "last_seen_ts": now_ts,
                    "_saved_ts": last_saved,
                }
                tv_screens[screen_id] = rec
                cmds = tv_commands.pop(screen_id, [])

            with db_lock:
                data = load_db()
                if persist_needed:
                    reg = data.setdefault("screens_registry", {})
                    for rsid in removed_sids:
                        reg.pop(rsid, None)
                    reg[screen_id] = {k: v for k, v in rec.items() if not k.startswith("_")}
                    save_db(data)
                hs = dict(data.get("hotel_settings") or DEFAULT_SETTINGS)
                guest_row = dict(data.get("guests", {}).get(room) or {}) if (mode == "room" and room and room in data.get("guests", {})) else None
                tech_hash = str(data.get("tech_pin_hash") or sha256_hex(DEFAULT_TECH_PIN))

            resp_payload = {
                "ok": True,
                "screen_id": screen_id,
                "commands": cmds,
                "settings_sync": {
                    "wifi_name": hs.get("wifi_name", ""),
                    "wifi_pass": hs.get("wifi_pass", ""),
                    "reception_ext": hs.get("reception_ext", ""),
                    "hotel_name_ar": hs.get("hotel_name_ar", ""),
                    "hotel_name_en": hs.get("hotel_name_en", ""),
                    "city_name_ar": hs.get("city_name_ar", ""),
                    "city_name_en": hs.get("city_name_en", ""),
                },
            }
            if platform == "android_tv":
                resp_payload["settings_sync"]["tech_pin_hash"] = tech_hash
            if guest_row:
                resp_payload["guest"] = guest_row
            self.send_json(200, resp_payload)
            return

        if path == "/api/staff/channels/list":
            pin = normalize_digits(body.get("pin"))
            with db_lock:
                data = load_db()
                if not self.require_staff_or_reply(data, pin):
                    return
                channels = list(data.get("iptv_channels") or [])
            self.send_json(200, {"ok": True, "channels": channels})
            return

        if path == "/api/staff/channels/save":
            pin = normalize_digits(body.get("pin"))
            raw_list = body.get("channels")
            if not isinstance(raw_list, list):
                self.send_json(400, {"error": {"message": "قائمة القنوات غير صالحة"}})
                return
            cleaned = []
            for idx, item in enumerate(raw_list[:200]):
                if not isinstance(item, dict):
                    continue
                name = str(item.get("name") or "").strip()[:80]
                url = str(item.get("url") or "").strip()[:500]
                group = str(item.get("group") or "قنوات عربية").strip()[:40] or "قنوات عربية"
                cid = re.sub(r"[^a-zA-Z0-9_-]", "", str(item.get("id") or ""))[:40] or f"ch_{uuid.uuid4().hex[:8]}"
                enabled = bool(item.get("enabled", True))
                if not name or not (url.startswith(("http://", "https://", "/"))):
                    continue
                cleaned.append({"id": cid, "name": name, "group": group, "url": url, "enabled": enabled})
            with db_lock:
                data = load_db()
                if not self.require_staff_or_reply(data, pin):
                    return
                data["iptv_channels"] = cleaned
                save_db(data)
            self.send_json(200, {"ok": True, "channels": cleaned})
            return

        if path == "/api/staff/channels/reset":
            pin = normalize_digits(body.get("pin"))
            with db_lock:
                data = load_db()
                if not self.require_staff_or_reply(data, pin):
                    return
                fresh = copy_default_channels()
                data["iptv_channels"] = fresh
                save_db(data)
            self.send_json(200, {"ok": True, "channels": fresh})
            return

        def snapshot_screens(guests_map: dict):
            now_ts = time.time()
            with tv_screens_lock:
                raw_snaps = [dict(v) for v in tv_screens.values()]
            rows = []
            online_cnt = 0
            for item in raw_snaps:
                last_ts = float(item.get("last_seen_ts") or 0)
                age = max(0, int(now_ts - last_ts)) if last_ts > 0 else 999999
                is_online = last_ts > 0 and age <= ONLINE_TTL_SEC
                if is_online:
                    online_cnt += 1
                rm = str(item.get("room") or "")
                g_row = guests_map.get(rm) or {}
                rows.append(
                    {
                        "screen_id": item.get("screen_id"),
                        "room": rm,
                        "mode": item.get("mode") or "room",
                        "guest_name": str(g_row.get("full_name") or "").strip(),
                        "screen_state": item.get("screen_state") or "portal",
                        "app_version": item.get("app_version") or "—",
                        "platform": item.get("platform") or "web",
                        "ip": item.get("ip") or "—",
                        "installed_apps": item.get("installed_apps") or {},
                        "last_seen": item.get("last_seen"),
                        "seconds_ago": age,
                        "online": is_online,
                    }
                )

            def sort_screen_key(s):
                if s["mode"] == "lobby":
                    return (1, 0, s["screen_id"])
                r = s["room"]
                return (0, int(r), "") if r.isdigit() else (2, 0, s["screen_id"])

            rows.sort(key=sort_screen_key)
            return rows, online_cnt

        if path == "/api/staff/screens":
            pin = normalize_digits(body.get("pin"))
            with db_lock:
                data = load_db()
                if not self.require_staff_or_reply(data, pin):
                    return
                guests_map = dict(data.get("guests") or {})
            out, online_cnt = snapshot_screens(guests_map)
            self.send_json(200, {"ok": True, "screens": out, "online_count": online_cnt, "total_count": len(out)})
            return

        if path == "/api/staff/screens/command":
            pin = normalize_digits(body.get("pin"))
            target = str(body.get("target") or "").strip()
            command = str(body.get("command") or "").strip().lower()
            if command not in ALLOWED_TV_COMMANDS:
                self.send_json(400, {"error": {"message": "أمر التحكم غير صالح"}})
                return
            with db_lock:
                data = load_db()
                if not self.require_staff_or_reply(data, pin):
                    return

            queued = 0
            with tv_screens_lock:
                if target == "all":
                    targets = list(tv_screens.keys())
                elif target in tv_screens:
                    targets = [target]
                else:
                    clean_rm = normalize_digits(target)
                    targets = [f"room-{clean_rm}"] if clean_rm else []

                for sid in targets:
                    q = tv_commands.setdefault(sid, [])
                    if not any(c.get("command") == command for c in q):
                        q.append({"id": uuid.uuid4().hex[:8], "command": command, "ts": now_iso()})
                    if len(q) > 10:
                        del q[:-10]
                    queued += 1

            self.send_json(200, {"ok": True, "queued": queued, "command": command})
            return

        if path == "/api/staff/screens/remove":
            pin = normalize_digits(body.get("pin"))
            sid = str(body.get("screen_id") or "").strip()
            with db_lock:
                data = load_db()
                if not self.require_staff_or_reply(data, pin):
                    return
                reg = data.get("screens_registry") or {}
                if sid in reg:
                    reg.pop(sid, None)
                    save_db(data)
            with tv_screens_lock:
                tv_screens.pop(sid, None)
                tv_commands.pop(sid, None)
            self.send_json(200, {"ok": True})
            return

        if path == "/api/staff/screens/clear-sim":
            pin = normalize_digits(body.get("pin"))
            with db_lock:
                data = load_db()
                if not self.require_staff_or_reply(data, pin):
                    return
            removed = 0
            with tv_screens_lock:
                sim_keys = [k for k, v in tv_screens.items() if k.startswith("sim-") or v.get("platform") == "simulator"]
                for k in sim_keys:
                    tv_screens.pop(k, None)
                    tv_commands.pop(k, None)
                    removed += 1
            self.send_json(200, {"ok": True, "removed": removed})
            return

        if path == "/api/staff/apps/status":
            pin = normalize_digits(body.get("pin"))
            with db_lock:
                data = load_db()
                if not self.require_staff_or_reply(data, pin):
                    return
                guests_map = dict(data.get("guests") or {})
                golden_ip = str((data.get("hotel_settings") or {}).get("golden_tv_ip") or "").strip()
            screens, _ = snapshot_screens(guests_map)
            matrix = fleet_mgr.build_fleet_matrix(screens, golden_ip=golden_ip)
            self.send_json(200, {"ok": True, **matrix})
            return

        if path == "/api/staff/apps/probe-golden":
            pin = normalize_digits(body.get("pin"))
            with db_lock:
                data = load_db()
                if not self.require_staff_or_reply(data, pin):
                    return
                golden_ip = str(body.get("golden_ip") or (data.get("hotel_settings") or {}).get("golden_tv_ip") or "").strip()
            if not golden_ip:
                self.send_json(400, {"error": {"message": "أدخل عنوان IP للشاشة المرجعية أولاً"}})
                return
            ok, target, err = apk_fleet_manager.adb_connect_device(golden_ip)
            if not ok:
                self.send_json(400, {"error": {"message": err}})
                return
            pkgs = apk_fleet_manager.query_tv_app_packages(target)
            self.send_json(200, {"ok": True, "target": target, "packages": pkgs})
            return

        if path == "/api/staff/apps/pull-golden":
            pin = normalize_digits(body.get("pin"))
            app_key = str(body.get("app_key") or "").strip().lower()
            with db_lock:
                data = load_db()
                if not self.require_staff_or_reply(data, pin):
                    return
                golden_ip = str(body.get("golden_ip") or (data.get("hotel_settings") or {}).get("golden_tv_ip") or "").strip()
            if not golden_ip:
                self.send_json(400, {"error": {"message": "حدد IP الشاشة المرجعية في الإعدادات أولاً"}})
                return
            try:
                meta = fleet_mgr.pull_from_golden_tv(
                    golden_ip,
                    app_key,
                    sync_maqam_cb=self._sync_maqam_apk_into_dist,
                )
                self.send_json(200, {"ok": True, "app": {k: v for k, v in meta.items() if k != "files"}})
            except Exception as exc:
                self.send_json(400, {"error": {"message": str(exc)}})
            return

        if path == "/api/staff/apps/check-updates":
            pin = normalize_digits(body.get("pin"))
            with db_lock:
                data = load_db()
                if not self.require_staff_or_reply(data, pin):
                    return
                golden_ip = str(body.get("golden_ip") or (data.get("hotel_settings") or {}).get("golden_tv_ip") or "").strip()
            gh_info = None
            gh_err = None
            try:
                gh_info = fleet_mgr.fetch_github_latest_maqam()
            except Exception as exc:
                gh_err = str(exc)
            golden_pkgs = None
            golden_err = None
            if golden_ip and apk_fleet_manager.find_adb_bin():
                ok, target, err = apk_fleet_manager.adb_connect_device(golden_ip)
                if ok:
                    golden_pkgs = apk_fleet_manager.query_tv_app_packages(target)
                else:
                    golden_err = err
            self.send_json(
                200,
                {
                    "ok": True,
                    "github_maqam": gh_info,
                    "github_error": gh_err,
                    "golden_packages": golden_pkgs,
                    "golden_error": golden_err,
                },
            )
            return

        if path == "/api/staff/apps/fetch-github-maqam":
            pin = normalize_digits(body.get("pin"))
            with db_lock:
                data = load_db()
                if not self.require_staff_or_reply(data, pin):
                    return
            try:
                meta = fleet_mgr.download_github_maqam_to_repo(sync_maqam_cb=self._sync_maqam_apk_into_dist)
                self.send_json(200, {"ok": True, "app": {k: v for k, v in meta.items() if k != "files"}})
            except Exception as exc:
                self.send_json(400, {"error": {"message": str(exc)}})
            return

        if path == "/api/staff/apps/rollout":
            pin = normalize_digits(body.get("pin"))
            app_key = str(body.get("app_key") or "").strip().lower()
            mode = str(body.get("mode") or "all_outdated").strip().lower()
            target_sid = str(body.get("target_screen_id") or "").strip()
            with db_lock:
                data = load_db()
                if not self.require_staff_or_reply(data, pin):
                    return
                guests_map = dict(data.get("guests") or {})
            screens, _ = snapshot_screens(guests_map)
            matrix = fleet_mgr.build_fleet_matrix(screens)
            app_entry = next((a for a in matrix["apps"] if a["key"] == app_key), None)
            if not app_entry:
                self.send_json(400, {"error": {"message": "تطبيق غير معروف"}})
                return
            tvs = app_entry["fleet"]["tvs"]
            if mode == "test_one" and target_sid:
                targets = [t for t in tvs if t["screen_id"] == target_sid]
            elif mode == "all":
                targets = list(tvs)
            else:
                targets = [t for t in tvs if t["state"] != "uptodate"]

            def queue_ota_cmd(sid: str):
                with tv_screens_lock:
                    q = tv_commands.setdefault(sid, [])
                    if not any(c.get("command") == "update_apk" for c in q):
                        q.append({"id": uuid.uuid4().hex[:8], "command": "update_apk", "ts": now_iso()})

            try:
                job = fleet_mgr.start_rollout(app_key, targets, queue_ota_cb=queue_ota_cmd)
                self.send_json(200, {"ok": True, "job": job})
            except Exception as exc:
                self.send_json(400, {"error": {"message": str(exc)}})
            return

        if path == "/api/staff/apps/rollout-status":
            pin = normalize_digits(body.get("pin"))
            job_id = str(body.get("job_id") or "").strip()
            with db_lock:
                data = load_db()
                if not self.require_staff_or_reply(data, pin):
                    return
            job = fleet_mgr.get_rollout_job(job_id)
            if not job:
                self.send_json(404, {"error": {"message": "مهمة التحديث غير موجودة"}})
                return
            self.send_json(200, {"ok": True, "job": job})
            return

        if path == "/api/staff/apps/clear-guest-data":
            pin = normalize_digits(body.get("pin"))
            room = normalize_digits(body.get("room"))
            include_netflix = bool(body.get("include_netflix", False))
            with db_lock:
                data = load_db()
                if not self.require_staff_or_reply(data, pin):
                    return
            with tv_screens_lock:
                scr = dict(tv_screens.get(f"room-{room}") or {})
            tv_ip = str(scr.get("ip") or "").strip()
            if not tv_ip or scr.get("platform") != "android_tv":
                self.send_json(400, {"error": {"message": f"شاشة غرفة {room} غير مسجلة بعنوان IP فعلي"}})
                return
            pkgs = list(apk_fleet_manager.DEFAULT_CHECKOUT_WIPE_PACKAGES)
            if include_netflix:
                pkgs.extend(["com.netflix.ninja", "com.netflix.mediaclient"])
            res = fleet_mgr.clear_guest_apps_on_tv(tv_ip, pkgs)
            self.send_json(200 if res.get("ok") else 400, res)
            return

        if path == "/api/staff/backup/list":
            pin = normalize_digits(body.get("pin"))
            with db_lock:
                data = load_db()
                if not self.require_staff_or_reply(data, pin):
                    return
            self.send_json(200, {"ok": True, "backups": fleet_mgr.list_db_backups()})
            return

        if path == "/api/staff/backup/now":
            pin = normalize_digits(body.get("pin"))
            with db_lock:
                data = load_db()
                if not self.require_staff_or_reply(data, pin):
                    return
                snap = fleet_mgr.perform_db_backup(DB_PATH, reason="manual")
            self.send_json(200, {"ok": True, "backup": snap, "backups": fleet_mgr.list_db_backups()})
            return

        if path == "/api/staff/change-pin":
            old_pin = normalize_digits(body.get("old_pin"))
            new_pin = normalize_digits(body.get("new_pin"))
            with db_lock:
                data = load_db()
                if not self.require_staff_or_reply(data, old_pin):
                    return
                if len(new_pin) < 4:
                    self.send_json(400, {"error": {"message": "الرمز الجديد يجب أن يكون 4 خانات فأكثر"}})
                    return
                data["staff_pin_hash"] = sha256_hex(new_pin)
                save_db(data)
            self.send_json(200, {"error": None})
            return

        self.send_json(404, {"error": {"message": "Endpoint not found"}})


class HighConcurrencyHTTPServer(http.server.ThreadingHTTPServer):
    request_queue_size = 512
    daemon_threads = True
    allow_reuse_address = True


def main():
    global PUBLIC_URL
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8899
    bind_host = sys.argv[2] if len(sys.argv) > 2 else "0.0.0.0"
    if len(sys.argv) > 3 and sys.argv[3].strip():
        PUBLIC_URL = sys.argv[3].strip().rstrip("/")

    def shutdown_handler(_sig, _frame):
        sys.exit(0)

    signal.signal(signal.SIGTERM, shutdown_handler)
    with db_lock:
        boot_db = load_db()
        saved_screens = dict(boot_db.get("screens_registry") or {})
    with tv_screens_lock:
        for sid, entry in saved_screens.items():
            if isinstance(entry, dict):
                tv_screens[sid] = dict(entry)
    start_cache_sync_worker()
    start_backup_worker()
    start_udp_discovery_responder(port)
    server = HighConcurrencyHTTPServer((bind_host, port), HotelRequestHandler)
    print(f"Masaken Al-Nuzha Local Server running on http://{bind_host}:{port}/", flush=True)
    if PUBLIC_URL:
        print(f"Configured public guest URL: {PUBLIC_URL}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
