#!/usr/bin/env python3
"""Centralized App Fleet Repository, APK Manifest Parser, ADB Rollout & DB Backup Helpers.

Supports single `.apk` files, split-APK `.apks`/`.xapk`/`.zip` bundles, pulling packages
from a single designated Golden Android TV box over LAN ADB, batch silent rollout to hotel
TVs, GitHub latest-release detection for MAQAM TV, and rotating JSON DB backups.
"""

import concurrent.futures
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
import threading
import time
import urllib.request
import uuid
import zipfile
from datetime import datetime, timezone

GITHUB_LATEST_RELEASE_API = "https://api.github.com/repos/esalahdal1/TV-Welcome-IPTV/releases/latest"

TRACKED_APPS = {
    "maqam": {
        "key": "maqam",
        "name_ar": "مَقَام — MAQAM TV",
        "name_en": "MAQAM TV",
        "packages": ["com.example.tv_guest_welcome"],
        "wipe_on_checkout": False,
        "notes": "التطبيق الرئيسي للترحيب والقنوات والمراقبة",
    },
    "youtube": {
        "key": "youtube",
        "name_ar": "يوتيوب التلفاز",
        "name_en": "YouTube TV",
        "packages": ["com.google.android.youtube.tv", "com.google.android.youtube"],
        "wipe_on_checkout": True,
        "notes": "يدعم المسح التلقائي لجلسات النزيل عند المغادرة",
    },
    "shahid": {
        "key": "shahid",
        "name_ar": "شاهد (Shahid)",
        "name_en": "Shahid",
        "packages": ["net.mbc.shahidTV", "net.mbc.shahid", "net.mbc.shahid.tv"],
        "wipe_on_checkout": True,
        "notes": "منصة البث العربية — يدعم مسح حساب النزيل عند المغادرة",
    },
    "netflix": {
        "key": "netflix",
        "name_ar": "نتفلكس (Netflix)",
        "name_en": "Netflix",
        "packages": ["com.netflix.ninja", "com.netflix.mediaclient"],
        "wipe_on_checkout": False,
        "notes": "قد يتطلب إصداراً متوافقاً مع شهادة الجهاز (اختبر على شاشة واحدة أولاً)",
    },
    "prime": {
        "key": "prime",
        "name_ar": "برايم فيديو",
        "name_en": "Prime Video",
        "packages": ["com.amazon.amazonvideo.livingroom", "com.amazon.avod.thirdpartyclient"],
        "wipe_on_checkout": True,
        "notes": "يدعم التثبيت الصامت ومسح الجلسة عند المغادرة",
    },
    "appletv": {
        "key": "appletv",
        "name_ar": "آبل تي في (Apple TV)",
        "name_en": "Apple TV",
        "packages": ["com.apple.atve.androidtv.appletv", "com.apple.atve.androidtv"],
        "wipe_on_checkout": True,
        "notes": "يدعم التثبيت الصامت ومسح الجلسة عند المغادرة",
    },
    "airscreen": {
        "key": "airscreen",
        "name_ar": "مستقبل البث (AirScreen)",
        "name_en": "AirScreen",
        "packages": ["com.ionitech.airscreen"],
        "wipe_on_checkout": False,
        "notes": "مستقبل AirPlay / Cast للآيفون والأندرويد",
    },
}

DEFAULT_CHECKOUT_WIPE_PACKAGES = [
    "com.google.android.youtube.tv",
    "com.google.android.youtube",
    "net.mbc.shahidTV",
    "net.mbc.shahid",
    "net.mbc.shahid.tv",
    "com.amazon.amazonvideo.livingroom",
    "com.amazon.avod.thirdpartyclient",
    "com.apple.atve.androidtv.appletv",
    "com.apple.atve.androidtv",
]


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# Pure-Python Binary AndroidManifest.xml (AXML) Parser
# ---------------------------------------------------------------------------
def _read_u8(buf: bytes, off: int) -> int:
    return buf[off]


def _read_u16(buf: bytes, off: int) -> int:
    return struct.unpack_from("<H", buf, off)[0]


def _read_u32(buf: bytes, off: int) -> int:
    return struct.unpack_from("<I", buf, off)[0]


def _read_i32(buf: bytes, off: int) -> int:
    return struct.unpack_from("<i", buf, off)[0]


def _decode_axml_strings(buf: bytes, chunk_start: int, chunk_size: int) -> list:
    header_size = _read_u16(buf, chunk_start + 2)
    str_count = _read_u32(buf, chunk_start + 8)
    flags = _read_u32(buf, chunk_start + 16)
    strings_start = _read_u32(buf, chunk_start + 20)
    is_utf8 = (flags & 0x100) != 0
    offsets_base = chunk_start + header_size
    data_base = chunk_start + strings_start
    limit = min(len(buf), chunk_start + chunk_size)

    out = []
    for i in range(str_count):
        if offsets_base + (i + 1) * 4 > limit:
            out.append("")
            continue
        pos = data_base + _read_u32(buf, offsets_base + i * 4)
        if pos >= limit:
            out.append("")
            continue
        try:
            if is_utf8:
                # Two variable-length integers: UTF-16 char count, then UTF-8 byte count
                c = _read_u8(buf, pos)
                pos += 1
                if c & 0x80:
                    pos += 1
                b = _read_u8(buf, pos)
                pos += 1
                if b & 0x80:
                    b2 = _read_u8(buf, pos)
                    pos += 1
                    byte_len = ((b & 0x7F) << 8) | b2
                else:
                    byte_len = b
                out.append(buf[pos:min(limit, pos + byte_len)].decode("utf-8", errors="ignore"))
            else:
                u16_len = _read_u16(buf, pos)
                pos += 2
                if u16_len & 0x8000:
                    u16_low = _read_u16(buf, pos)
                    pos += 2
                    u16_len = ((u16_len & 0x7FFF) << 16) | u16_low
                out.append(buf[pos:min(limit, pos + u16_len * 2)].decode("utf-16le", errors="ignore"))
        except Exception:
            out.append("")
    return out


def parse_axml_manifest(raw: bytes) -> dict:
    """Extract package, versionCode, and versionName from binary AndroidManifest.xml bytes."""
    info = {"package": "", "version_code": 0, "version_name": ""}
    if len(raw) < 16 or _read_u16(raw, 0) != 0x0003:
        return info
    offset = _read_u16(raw, 2)
    strings = []
    res_ids = []
    total = len(raw)

    while offset + 8 <= total:
        ctype = _read_u16(raw, offset)
        chdr = _read_u16(raw, offset + 2)
        csize = _read_u32(raw, offset + 4)
        if csize < 8 or offset + csize > total:
            break

        if ctype == 0x0001:
            strings = _decode_axml_strings(raw, offset, csize)
        elif ctype == 0x0180:
            count = (csize - chdr) // 4
            res_ids = [_read_u32(raw, offset + chdr + idx * 4) for idx in range(count)]
        elif ctype == 0x0102:
            if offset + 36 <= offset + csize:
                tag_idx = _read_i32(raw, offset + 20)
                tag_name = strings[tag_idx] if 0 <= tag_idx < len(strings) else ""
                if tag_name == "manifest":
                    attr_start = offset + chdr + _read_u16(raw, offset + 24)
                    attr_off = max(offset + 36, attr_start)
                    attr_size = _read_u16(raw, offset + 26) or 20
                    attr_count = _read_u16(raw, offset + 28)
                    for idx in range(attr_count):
                        pos = attr_off + idx * attr_size
                        if pos + 20 > offset + csize:
                            break
                        name_idx = _read_i32(raw, pos + 4)
                        raw_val_idx = _read_i32(raw, pos + 8)
                        val_type = _read_u8(raw, pos + 15)
                        val_data = _read_u32(raw, pos + 16)
                        attr_name = strings[name_idx] if 0 <= name_idx < len(strings) else ""
                        res_id = res_ids[name_idx] if 0 <= name_idx < len(res_ids) else 0

                        if attr_name == "package":
                            if 0 <= raw_val_idx < len(strings):
                                info["package"] = strings[raw_val_idx].strip()
                            elif val_type == 0x03 and 0 <= val_data < len(strings):
                                info["package"] = strings[val_data].strip()
                        elif res_id == 0x0101021B or attr_name == "versionCode":
                            if val_type in (0x10, 0x11):
                                info["version_code"] = int(val_data)
                        elif res_id == 0x0101021C or attr_name == "versionName":
                            if 0 <= raw_val_idx < len(strings):
                                info["version_name"] = strings[raw_val_idx].strip()
                            elif val_type == 0x03 and 0 <= val_data < len(strings):
                                info["version_name"] = strings[val_data].strip()
                            elif val_type in (0x10, 0x11):
                                info["version_name"] = str(val_data)
                    break
        offset += csize
    return info


def parse_apk_file(apk_path: str) -> dict:
    """Read package, versionCode, versionName, size, and SHA-256 from a single APK file."""
    meta = {
        "package": "",
        "version_code": 0,
        "version_name": "",
        "size": os.path.getsize(apk_path),
        "sha256": file_sha256(apk_path),
    }
    try:
        with zipfile.ZipFile(apk_path, "r") as zf:
            if "AndroidManifest.xml" in zf.namelist():
                parsed = parse_axml_manifest(zf.read("AndroidManifest.xml"))
                meta.update({k: v for k, v in parsed.items() if v})
    except Exception:
        pass
    return meta


# ---------------------------------------------------------------------------
# ADB Discovery & Execution Helpers
# ---------------------------------------------------------------------------
def find_adb_bin() -> str:
    for cand in (
        os.environ.get("TVIP_ADB_BIN") or "",
        shutil.which("adb") or "",
        "/usr/bin/adb",
        "/usr/local/bin/adb",
        "/opt/homebrew/bin/adb",
    ):
        if cand and os.path.exists(cand) and os.access(cand, os.X_OK):
            return cand
    return ""


_ADB_HOME_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".android")
try:
    os.makedirs(_ADB_HOME_DIR, exist_ok=True)
except OSError:
    _ADB_HOME_DIR = tempfile.gettempdir()


def set_adb_home(path: str) -> None:
    global _ADB_HOME_DIR
    os.makedirs(path, exist_ok=True)
    _ADB_HOME_DIR = path


def normalize_adb_target(ip: str) -> str:
    clean = str(ip or "").strip()
    if not clean:
        return ""
    if ":" in clean:
        return clean
    return f"{clean}:5555"


def run_adb(args: list, timeout: int = 25) -> tuple:
    adb = find_adb_bin()
    if not adb:
        return 127, "", "أداة ADB غير مثبّتة على السيرفر"
    try:
        os.makedirs(_ADB_HOME_DIR, exist_ok=True)
        adb_home_parent = os.path.dirname(_ADB_HOME_DIR)
        env = dict(os.environ)
        env["HOME"] = adb_home_parent
        env["ANDROID_SDK_HOME"] = adb_home_parent
        env["ANDROID_USER_HOME"] = _ADB_HOME_DIR
        proc = subprocess.run(
            [adb] + args,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()
    except subprocess.TimeoutExpired:
        return 124, "", "انتهت مهلة الاتصال عبر ADB"
    except Exception as exc:
        return 1, "", str(exc)


def adb_connect_device(ip: str) -> tuple:
    target = normalize_adb_target(ip)
    if not target:
        return False, "", "عنوان IP غير صالح"
    rc, out, err = run_adb(["connect", target], timeout=8)
    combined = f"{out} {err}".strip()
    st_rc, st_out, st_err = run_adb(["-s", target, "get-state"], timeout=6)
    if st_rc == 0 and st_out.strip() == "device":
        return True, target, ""
    if "unauthorized" in f"{combined} {st_out} {st_err}".lower():
        return False, target, "يرجى قبول نافذة السماح بالتصحيح (Always allow) على شاشة التلفاز"
    return False, target, combined or st_err or st_out or f"تعذر الاتصال بـ {target} عبر ADB"


def query_tv_app_packages(target: str) -> dict:
    """Query installed package versionName/versionCode on a connected ADB TV for all tracked apps."""
    found = {}
    for app_key, spec in TRACKED_APPS.items():
        for pkg in spec["packages"]:
            rc, out, _ = run_adb(["-s", target, "shell", "dumpsys", "package", pkg], timeout=8)
            if rc != 0 or "Unable to find package" in out or not out:
                continue
            vc_m = re.search(r"versionCode=(\d+)", out)
            vn_m = re.search(r"versionName=([^\s\r\n]+)", out)
            if vc_m or vn_m:
                found[app_key] = {
                    "pkg": pkg,
                    "version_code": int(vc_m.group(1)) if vc_m else 0,
                    "version_name": vn_m.group(1).strip() if vn_m else "",
                }
                break
    return found


# ---------------------------------------------------------------------------
# App Repository Manager
# ---------------------------------------------------------------------------
class AppFleetManager:
    def __init__(self, scripts_dir: str, apk_dist_path: str):
        self.scripts_dir = scripts_dir
        self.apk_dist_path = apk_dist_path
        self.repo_dir = os.path.join(scripts_dir, "app_repo")
        self.backups_dir = os.path.join(scripts_dir, "backups")
        os.makedirs(self.repo_dir, exist_ok=True)
        os.makedirs(self.backups_dir, exist_ok=True)
        self.jobs_lock = threading.Lock()
        self.rollout_jobs = {}

    def _app_dir(self, app_key: str) -> str:
        return os.path.join(self.repo_dir, app_key)

    def _meta_path(self, app_key: str) -> str:
        return os.path.join(self._app_dir(app_key), "meta.json")

    def get_repo_app_meta(self, app_key: str) -> dict | None:
        mp = self._meta_path(app_key)
        if not os.path.exists(mp):
            if app_key == "maqam" and os.path.exists(self.apk_dist_path):
                parsed = parse_apk_file(self.apk_dist_path)
                return {
                    "app_key": "maqam",
                    "package": parsed.get("package") or "com.example.tv_guest_welcome",
                    "version_code": int(parsed.get("version_code") or 0),
                    "version_name": parsed.get("version_name") or "",
                    "files": [self.apk_dist_path],
                    "split_count": 1,
                    "size": int(parsed.get("size") or os.path.getsize(self.apk_dist_path)),
                    "sha256": parsed.get("sha256") or "",
                    "source": "apk_dist",
                    "updated_at": datetime.fromtimestamp(
                        os.path.getmtime(self.apk_dist_path), timezone.utc
                    ).strftime("%Y-%m-%dT%H:%M:%SZ"),
                }
            return None
        try:
            with open(mp, "r", encoding="utf-8") as f:
                meta = json.load(f)
            app_dir = self._app_dir(app_key)
            files = [os.path.join(app_dir, fn) for fn in (meta.get("filenames") or [])]
            if not files or not all(os.path.exists(p) for p in files):
                return None
            meta["files"] = files
            return meta
        except Exception:
            return None

    def _commit_staged_apks(
        self,
        app_key: str,
        staged_dir: str,
        apk_filenames: list,
        source: str,
        sync_maqam_cb=None,
    ) -> dict:
        if app_key not in TRACKED_APPS:
            raise ValueError("معرّف التطبيق غير معروف")
        if not apk_filenames:
            raise ValueError("لم يتم العثور على أي ملف .apk صالح")

        # Prioritize base.apk / main package manifest first
        ordered = sorted(
            apk_filenames,
            key=lambda n: (0 if "base" in n.lower() else 1, n.lower()),
        )
        parsed = {}
        total_size = 0
        main_file = os.path.join(staged_dir, ordered[0])
        for fn in ordered:
            fp = os.path.join(staged_dir, fn)
            total_size += os.path.getsize(fp)
            if not parsed.get("package"):
                cand = parse_apk_file(fp)
                if cand.get("package"):
                    parsed = cand
                    main_file = fp

        expected_pkgs = set(TRACKED_APPS[app_key]["packages"])
        found_pkg = parsed.get("package") or ""
        if found_pkg and found_pkg not in expected_pkgs:
            raise ValueError(
                f"حزمة الملف ({found_pkg}) لا تطابق التطبيق المحدد ({', '.join(sorted(expected_pkgs))})"
            )

        app_dir = self._app_dir(app_key)
        tmp_dir = app_dir + ".tmp_" + uuid.uuid4().hex[:6]
        os.makedirs(tmp_dir, exist_ok=True)
        for fn in ordered:
            shutil.copy2(os.path.join(staged_dir, fn), os.path.join(tmp_dir, fn))

        meta = {
            "app_key": app_key,
            "package": found_pkg or TRACKED_APPS[app_key]["packages"][0],
            "version_code": int(parsed.get("version_code") or 0),
            "version_name": str(parsed.get("version_name") or "").strip(),
            "filenames": ordered,
            "split_count": len(ordered),
            "size": total_size,
            "sha256": file_sha256(main_file),
            "source": source,
            "updated_at": _now_iso(),
        }
        with open(os.path.join(tmp_dir, "meta.json"), "w", encoding="utf-8") as mf:
            json.dump(meta, mf, ensure_ascii=False, indent=2)

        old_dir = app_dir + ".old_" + uuid.uuid4().hex[:6]
        if os.path.exists(app_dir):
            os.replace(app_dir, old_dir)
        os.replace(tmp_dir, app_dir)
        shutil.rmtree(old_dir, ignore_errors=True)

        if app_key == "maqam" and len(ordered) == 1 and callable(sync_maqam_cb):
            sync_maqam_cb(os.path.join(app_dir, ordered[0]), meta)

        out = dict(meta)
        out["files"] = [os.path.join(app_dir, fn) for fn in ordered]
        return out

    def store_uploaded_bundle(self, app_key: str, upload_path: str, orig_name: str, sync_maqam_cb=None) -> dict:
        if app_key not in TRACKED_APPS:
            raise ValueError("تطبيق غير مدعوم")
        ext = os.path.splitext(orig_name or upload_path)[1].lower()
        staged = tempfile.mkdtemp(prefix="maqam_app_stage_")
        try:
            if ext == ".apk":
                shutil.copy2(upload_path, os.path.join(staged, "base.apk"))
                return self._commit_staged_apks(app_key, staged, ["base.apk"], "manual_upload", sync_maqam_cb)
            if ext in (".zip", ".apks", ".xapk"):
                apk_names = []
                with zipfile.ZipFile(upload_path, "r") as zf:
                    for member in zf.infolist():
                        if member.is_dir():
                            continue
                        low = member.filename.lower()
                        if not low.endswith(".apk") or "__macosx" in low or ".." in low:
                            continue
                        base_fn = re.sub(r"[^a-zA-Z0-9._-]", "_", os.path.basename(member.filename))
                        if not base_fn.lower().endswith(".apk"):
                            continue
                        if base_fn in apk_names:
                            base_fn = f"{len(apk_names)}_{base_fn}"
                        dest = os.path.join(staged, base_fn)
                        with zf.open(member, "r") as src, open(dest, "wb") as out:
                            shutil.copyfileobj(src, out, 65536)
                        apk_names.append(base_fn)
                return self._commit_staged_apks(app_key, staged, apk_names, "bundle_upload", sync_maqam_cb)
            raise ValueError("صيغة الملف غير مدعومة — استخدم .apk أو حزمة .apks / .zip")
        finally:
            shutil.rmtree(staged, ignore_errors=True)

    def pull_from_golden_tv(self, golden_ip: str, app_key: str, sync_maqam_cb=None) -> dict:
        if app_key not in TRACKED_APPS:
            raise ValueError("تطبيق غير مدعوم")
        ok, target, err = adb_connect_device(golden_ip)
        if not ok:
            raise RuntimeError(err)

        found_pkg = ""
        pm_paths = []
        for cand_pkg in TRACKED_APPS[app_key]["packages"]:
            rc, out, _ = run_adb(["-s", target, "shell", "pm", "path", cand_pkg], timeout=10)
            if rc == 0 and "package:" in out:
                lines = [ln.strip() for ln in out.splitlines() if ln.strip().startswith("package:")]
                if lines:
                    found_pkg = cand_pkg
                    pm_paths = [ln.split("package:", 1)[1].strip() for ln in lines]
                    break
        if not pm_paths:
            raise RuntimeError(f"التطبيق ({TRACKED_APPS[app_key]['name_en']}) غير مثبّت على الشاشة المرجعية {target}")

        staged = tempfile.mkdtemp(prefix="maqam_golden_")
        try:
            saved_names = []
            for idx, remote_path in enumerate(pm_paths):
                bn = os.path.basename(remote_path) or f"part_{idx}.apk"
                clean_bn = re.sub(r"[^a-zA-Z0-9._-]", "_", bn)
                if clean_bn in saved_names:
                    clean_bn = f"{idx}_{clean_bn}"
                local_fp = os.path.join(staged, clean_bn)
                prc, pout, perr = run_adb(["-s", target, "pull", remote_path, local_fp], timeout=120)
                if prc != 0 or not os.path.exists(local_fp):
                    raise RuntimeError(f"تعذر سحب الحزمة من الشاشة المرجعية: {perr or pout}")
                saved_names.append(clean_bn)

            meta = self._commit_staged_apks(app_key, staged, saved_names, f"golden_tv:{target}", sync_maqam_cb)
            # If binary AXML omitted versionName/code (or as cross-check), read dumpsys cleanly
            if not meta.get("version_code") or not meta.get("version_name"):
                rc_d, d_out, _ = run_adb(["-s", target, "shell", "dumpsys", "package", found_pkg], timeout=8)
                if rc_d == 0:
                    vc_m = re.search(r"versionCode=(\d+)", d_out)
                    vn_m = re.search(r"versionName=([^\s\r\n]+)", d_out)
                    if vc_m and not meta.get("version_code"):
                        meta["version_code"] = int(vc_m.group(1))
                    if vn_m and not meta.get("version_name"):
                        meta["version_name"] = vn_m.group(1).strip()
                    mp = self._meta_path(app_key)
                    if os.path.exists(mp):
                        disk_meta = {k: v for k, v in meta.items() if k != "files"}
                        with open(mp, "w", encoding="utf-8") as mf:
                            json.dump(disk_meta, mf, ensure_ascii=False, indent=2)
            return meta
        finally:
            shutil.rmtree(staged, ignore_errors=True)

    def fetch_github_latest_maqam(self) -> dict:
        req = urllib.request.Request(
            GITHUB_LATEST_RELEASE_API,
            headers={"User-Agent": "MasakenHotelServer/1.0", "Accept": "application/vnd.github+json"},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            doc = json.loads(resp.read().decode("utf-8"))
        assets = doc.get("assets") or []
        apk_asset = None
        for a in assets:
            nm = str(a.get("name") or "").lower()
            if nm.endswith(".apk"):
                apk_asset = a
                break
        return {
            "ok": True,
            "tag": doc.get("tag_name") or "latest",
            "name": doc.get("name") or "",
            "published_at": doc.get("published_at") or "",
            "download_url": apk_asset.get("browser_download_url") if apk_asset else "",
            "asset_name": apk_asset.get("name") if apk_asset else "",
            "size": int(apk_asset.get("size") or 0) if apk_asset else 0,
        }

    def download_github_maqam_to_repo(self, sync_maqam_cb=None) -> dict:
        rel = self.fetch_github_latest_maqam()
        dl_url = rel.get("download_url") or ""
        if not dl_url:
            raise RuntimeError("لم يتم العثور على ملف APK في آخر إصدار على GitHub")
        staged = tempfile.mkdtemp(prefix="maqam_gh_")
        try:
            dest = os.path.join(staged, "base.apk")
            req = urllib.request.Request(dl_url, headers={"User-Agent": "MasakenHotelServer/1.0"})
            with urllib.request.urlopen(req, timeout=60) as resp, open(dest, "wb") as out:
                shutil.copyfileobj(resp, out, 65536)
            return self._commit_staged_apks("maqam", staged, ["base.apk"], "github_release", sync_maqam_cb)
        finally:
            shutil.rmtree(staged, ignore_errors=True)

    def build_fleet_matrix(self, screens: list, golden_ip: str = "") -> dict:
        """Compile per-app status across all registered screens + server repo."""
        android_screens = [
            s for s in screens
            if (s.get("platform") == "android_tv")
            or (s.get("platform") != "simulator" and str(s.get("ip") or "").strip())
        ]
        # Prefer dedicated android_tv screens for fleet counters
        fleet_tvs = [s for s in android_screens if s.get("platform") == "android_tv"]
        apps_summary = []
        for app_key, spec in TRACKED_APPS.items():
            repo = self.get_repo_app_meta(app_key)
            repo_vc = int((repo or {}).get("version_code") or 0)
            repo_vn = str((repo or {}).get("version_name") or "").strip()

            installed_cnt = 0
            uptodate_cnt = 0
            outdated_cnt = 0
            missing_cnt = 0
            tv_rows = []
            for tv in fleet_tvs:
                apps_map = tv.get("installed_apps") or {}
                inst = apps_map.get(app_key)
                if not inst and app_key == "maqam" and tv.get("app_version"):
                    inst = {
                        "pkg": spec["packages"][0],
                        "version_name": str(tv.get("app_version") or "").replace("v", ""),
                        "version_code": 0,
                    }
                if inst:
                    installed_cnt += 1
                    tv_vc = int(inst.get("version_code") or 0)
                    tv_vn = str(inst.get("version_name") or "").strip()
                    if repo:
                        is_up = (
                            (repo_vc > 0 and tv_vc >= repo_vc)
                            or (repo_vc == 0 and repo_vn and tv_vn == repo_vn)
                        )
                    else:
                        is_up = True
                    if is_up:
                        uptodate_cnt += 1
                    else:
                        outdated_cnt += 1
                    state_code = "uptodate" if is_up else "outdated"
                else:
                    missing_cnt += 1
                    state_code = "missing"

                tv_rows.append({
                    "screen_id": tv.get("screen_id"),
                    "room": tv.get("room") or "",
                    "mode": tv.get("mode") or "room",
                    "ip": tv.get("ip") or "",
                    "online": bool(tv.get("online")),
                    "state": state_code,
                    "version_name": (inst or {}).get("version_name") or "—",
                    "version_code": int((inst or {}).get("version_code") or 0),
                })

            apps_summary.append({
                "key": app_key,
                "name_ar": spec["name_ar"],
                "name_en": spec["name_en"],
                "packages": spec["packages"],
                "wipe_on_checkout": spec["wipe_on_checkout"],
                "notes": spec["notes"],
                "repo_available": bool(repo),
                "repo": {
                    "version_name": repo_vn or "—",
                    "version_code": repo_vc,
                    "size": int((repo or {}).get("size") or 0),
                    "split_count": int((repo or {}).get("split_count") or 0),
                    "sha256": (repo or {}).get("sha256") or "",
                    "source": (repo or {}).get("source") or "",
                    "updated_at": (repo or {}).get("updated_at") or "",
                } if repo else None,
                "fleet": {
                    "total_tvs": len(fleet_tvs),
                    "installed": installed_cnt,
                    "uptodate": uptodate_cnt,
                    "outdated": outdated_cnt,
                    "missing": missing_cnt,
                    "tvs": tv_rows,
                },
            })

        return {
            "adb_available": bool(find_adb_bin()),
            "golden_tv_ip": golden_ip,
            "total_tvs": len(fleet_tvs),
            "apps": apps_summary,
        }

    def start_rollout(self, app_key: str, targets: list, queue_ota_cb=None) -> dict:
        meta = self.get_repo_app_meta(app_key)
        if not meta or not meta.get("files"):
            raise ValueError("لا توجد نسخة لهذا التطبيق محفوظة على السيرفر بعد — ارفع الملف أو اسحبه من الشاشة المرجعية أولاً")
        if not targets:
            raise ValueError("لا توجد شاشات مطابقة للتحديث حالياً")

        job_id = uuid.uuid4().hex[:10]
        job = {
            "id": job_id,
            "app_key": app_key,
            "app_name": TRACKED_APPS[app_key]["name_ar"],
            "version_name": meta.get("version_name") or "",
            "version_code": meta.get("version_code") or 0,
            "total": len(targets),
            "done": 0,
            "succeeded": 0,
            "failed": 0,
            "finished": False,
            "started_at": _now_iso(),
            "results": {
                t["screen_id"]: {
                    "screen_id": t["screen_id"],
                    "room": t.get("room") or "",
                    "ip": t.get("ip") or "",
                    "status": "queued",
                    "message": "في الطابور",
                }
                for t in targets
            },
        }
        with self.jobs_lock:
            self.rollout_jobs[job_id] = job
            if len(self.rollout_jobs) > 20:
                oldest = list(self.rollout_jobs.keys())[:-20]
                for k in oldest:
                    self.rollout_jobs.pop(k, None)

        apk_files = list(meta["files"])

        def install_one(t: dict):
            sid = t["screen_id"]
            ip = str(t.get("ip") or "").strip()
            with self.jobs_lock:
                job["results"][sid]["status"] = "installing"
                job["results"][sid]["message"] = "جارٍ التثبيت..."

            ok_flag = False
            final_msg = ""
            if ip and not ip.startswith("127.") and find_adb_bin():
                conn_ok, target, conn_err = adb_connect_device(ip)
                if conn_ok:
                    cmd = (
                        ["-s", target, "install", "-r", "-d"] + apk_files
                        if len(apk_files) == 1
                        else ["-s", target, "install-multiple", "-r", "-d"] + apk_files
                    )
                    rc, out, err = run_adb(cmd, timeout=180)
                    if rc == 0 and "Success" in f"{out} {err}":
                        ok_flag = True
                        final_msg = "تم التثبيت صامتاً عبر ADB"
                    else:
                        final_msg = (err or out or "فشل التثبيت عبر ADB")[:160]
                else:
                    final_msg = conn_err
            elif not ip:
                final_msg = "لا يوجد عنوان IP مسجل للشاشة"
            else:
                final_msg = "ADB غير متاح على السيرفر لهذه الشاشة"

            if not ok_flag and app_key == "maqam" and callable(queue_ota_cb):
                queue_ota_cb(sid)
                ok_flag = True
                final_msg = f"تم إرسال أمر تحديث OTA للشاشة ({final_msg})" if final_msg else "تم إرسال أمر تحديث OTA للشاشة"

            with self.jobs_lock:
                job["results"][sid]["status"] = "success" if ok_flag else "failed"
                job["results"][sid]["message"] = final_msg
                job["done"] += 1
                if ok_flag:
                    job["succeeded"] += 1
                else:
                    job["failed"] += 1

        def coordinator():
            with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
                list(pool.map(install_one, targets))
            with self.jobs_lock:
                job["finished"] = True
                job["finished_at"] = _now_iso()

        threading.Thread(target=coordinator, daemon=True).start()
        return self.get_rollout_job(job_id)

    def get_rollout_job(self, job_id: str) -> dict | None:
        with self.jobs_lock:
            job = self.rollout_jobs.get(job_id)
            if not job:
                return None
            out = dict(job)
            out["results"] = list(job["results"].values())
            return out

    def clear_guest_apps_on_tv(self, ip: str, packages: list | None = None) -> dict:
        pkgs = packages or list(DEFAULT_CHECKOUT_WIPE_PACKAGES)
        ok, target, err = adb_connect_device(ip)
        if not ok:
            return {"ok": False, "ip": ip, "error": err, "cleared": []}
        cleared = []
        for pkg in pkgs:
            rc, out, _ = run_adb(["-s", target, "shell", "pm", "clear", pkg], timeout=12)
            if rc == 0 and "Success" in out:
                cleared.append(pkg)
        return {"ok": True, "ip": ip, "cleared": cleared}

    # -----------------------------------------------------------------------
    # Rotating DB Backups
    # -----------------------------------------------------------------------
    def perform_db_backup(self, db_path: str, reason: str = "auto", keep: int = 14) -> dict | None:
        if not os.path.exists(db_path):
            return None
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        fname = f"local_hotel_db_{stamp}_{reason}.json"
        dest = os.path.join(self.backups_dir, fname)
        tmp = dest + ".tmp"
        shutil.copy2(db_path, tmp)
        os.replace(tmp, dest)

        snaps = sorted(
            [f for f in os.listdir(self.backups_dir) if f.startswith("local_hotel_db_") and f.endswith(".json")]
        )
        for stale in snaps[:-keep]:
            try:
                os.unlink(os.path.join(self.backups_dir, stale))
            except OSError:
                pass
        return {
            "filename": fname,
            "size": os.path.getsize(dest),
            "created_at": _now_iso(),
        }

    def list_db_backups(self) -> list:
        if not os.path.exists(self.backups_dir):
            return []
        files = sorted(
            [f for f in os.listdir(self.backups_dir) if f.startswith("local_hotel_db_") and f.endswith(".json")],
            reverse=True,
        )
        out = []
        for fn in files:
            fp = os.path.join(self.backups_dir, fn)
            try:
                st = os.stat(fp)
                out.append({
                    "filename": fn,
                    "size": st.st_size,
                    "updated_at": datetime.fromtimestamp(st.st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                })
            except OSError:
                pass
        return out
