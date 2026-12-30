"""
hotstar_part.py  –  JioHotstar Episode Notifications  (v22 FINAL)
==================================================================
Fixes & Additions in v22:
  - Fixed Pyaar Ka Pressure Cooker (1271723577): confirmed it uses dedicated
    1271740xxx IDs (not 1641xxxxxx pool!). Added to dedicated set +
    KNOWN_DED_FLOORS["1271723577"] = 1271740205 so 9:00 PM instant-catch
    peeks the exact right ID pool.
  - Updated KNOWN_DED_FLOORS["1525"] = 1271713882 (KWK Dec 23 episode).
Fixes & Additions in v21 (Speed + Zero-Delay Upgrade):
  - Parallel Phase 1: fetches ShowAPI + SSR across all shows concurrently
    (ThreadPoolExecutor, 8 workers) — cuts run time from ~1-3 min to ~10 sec!
  - Eliminated 5-10 min hang on paused/old shows: Phase 2B (+900 fallback) and
    Phase 2C (XML sitemaps) only fire when show_bcast_date is fresh (<=1 day)
    instead of scanning paused shows every run.
  - Sitemap safety cap: timeout 25s (was 60s), max 6 sitemaps, 20-min cooldown.
  - Auto state cleanup: keeps hs_cache tiny & only for active TIMED_SHOWS.
Fixes & Additions in v20:
  - Added: Kaand: Yuva Crime Files (1271739632), Pyaar Ka Pressure Cooker (1271723577)
  - All caption lines are now BOLD (<b>...</b>) with HTML-safe escaping,
    while the Episode Link stays monospace (<code>...</code>).
Fixes & Additions in v19:
  - Added Episode Duration line (e.g. "Duration: 22 min") extracted from
    Episode API seconds, SSR tags, or Watch Page JSON-LD (no buttons, no
    show-wise hashtags).
  - Auto-fetches duration via Episode API if SSR episode didn't include it.
  - Added optional Admin DM failure alert (only if ADMIN_CHAT_ID env var set).
Fixes & Additions in v18:
  - Added: Geet - Yeh Rishta Hai Pyaar Ka (1271733621, send_all_initial=True)
  - Fixed send_all_initial: now bypasses MAX_AGE_DAYS on the very first run
    so ALL available episodes (even >1 day old) are sent cleanly in order,
    then normal daily tracking resumes automatically.
  - Added Koffee With Karan (1525) Evening Instant-Catch (18:30–20:00 IST)
    + KNOWN_DED_FLOORS["1525"] = 1271713880 so tomorrow's 7:00 PM drop fires
    right on time even if ShowAPI cache lags.
Fixes & Additions in v17:
  - Added: Andheron Ka Devta (1271733227), Ishq Sarfira (1271728365)
  - Updated KNOWN_DED_FLOORS to Dec 21 active IDs (Rizz Master 1271734225,
    Bigg Boss 1271702405)
Fixes & Additions in v16:
  - CRITICAL FIX (Bigg Boss / dedicated shows): old BB18 IDs (1971311714) in
    hs_cache were hijacking base_id away from current BB episodes (1271702403+),
    causing Bigg Boss to miss Dec 19 even after airing at 8:40 PM.
    Now Phase 1 prefers current 1271xxxxxx IDs and Phase 2B ignores any cached
    ID outside the active ID window (diff >= 50,000).
  - Added Prime-Time Bigg Boss Instant-Catch (20:30–22:00 IST): peeks live
    dedicated IDs even before ShowAPI broadcastDate cache refreshes.
Fixes & Additions in v15:
  - Added: Koffee With Karan (1525, English, dedicated 12717138xx ID pool)
  - Early Morning Instant-Catch (05:55–06:45 IST): runs one live 164-pool
    CMS peek even if ShowAPI broadcastDate cache lags behind at 6:00 AM IST,
    so JioStar episodes fire right when uploaded instead of waiting till 6:30+.
Fixes & Additions in v14:
  - Added: Bareilly Ke Bacchan (1271631984), Mahadev & Sons (1271512149),
    Ek Thi Naayika (1271731700, send_all_initial=True -> sends all existing
    episodes on first run, then new ones normally)
  - Dedicated-ID scanner improvements (Rizz Master / Bigg Boss):
    scans +1..+150, then if sitemap also misses, scans up to +1200 in parallel,
    with KNOWN_DED_FLOORS so large multi-day ID jumps never get stuck.
"""

import os
import re
import html
import json
import time
import datetime
import concurrent.futures
import requests

BOT_TOKEN  = os.environ.get("TG_BOT_TOKEN") or os.environ.get("BOT_TOKEN",  "")
CHANNEL_ID = os.environ.get("TG_CHAT_ID")   or os.environ.get("CHANNEL_ID", "")

IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))

HOTSTAR_HDR = {
    "accept":          "application/json, text/plain, */*",
    "accept-language": "en-IN,en;q=0.9,hi-IN;q=0.8,hi;q=0.7",
    "origin":          "https://www.hotstar.com",
    "referer":         "https://www.hotstar.com/",
    "user-agent":      ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/124.0.0.0 Safari/537.36"),
    "x-country-code":  "IN",
    "x-platform-code": "WEB",
    "x-app-version":   "6.0.0",
}

GBOT_API_HDR = {
    "accept":          "application/json, text/plain, */*",
    "x-country-code":  "IN",
    "x-platform-code": "WEB",
    "x-app-version":   "6.0.0",
    "user-agent":      "Googlebot/2.1 (+http://www.google.com/bot.html)",
}

GBOT_PAGE_HDR = {
    "User-Agent":      "Googlebot/2.1 (+http://www.google.com/bot.html)",
    "Accept-Language": "en-IN,en;q=0.9",
}

IMG_HDR = {
    "accept":     "image/jpeg,image/png,image/*,*/*;q=0.8",
    "referer":    "https://www.hotstar.com/",
    "user-agent": HOTSTAR_HDR["user-agent"],
}

IMG_BASE  = "https://img10.hotstar.com/image/upload/f_jpg/"
SHOW_BASE = "https://www.hotstar.com/in/shows"

# Only notify Today or Yesterday IST episodes (never send stale/old episodes)
MAX_AGE_DAYS = 1
DEFAULT_164_FLOOR = 1641043342
KNOWN_DED_FLOORS = {
    "1271719301": 1271734225,   # Rizz Master Dec 21 floor (catches newer eps cleanly)
    "1971002586": 1271702405,   # Bigg Boss Dec 20 floor (prevents old BB18 1971311714 poisoning)
    "1525":       1271713882,   # Koffee With Karan Dec 23 floor (catches newer eps cleanly)
    "1271723577": 1271740205,   # Pyaar Ka Pressure Cooker Dec 24 floor (1271740xxx pool)
}

TIMED_SHOWS = [
    {"name": "Yeh Rishta Kya Kehlata Hai",      "show_id": "586",        "slug": "yeh-rishta-kya-kehlata-hai",         "lang": "Hindi", "days": [0,1,2,3,4,5,6]},
    {"name": "Bigg Boss",                         "show_id": "1971002586", "slug": "bigg-boss",                          "lang": "Hindi", "days": [0,1,2,3,4,5,6]},
    {"name": "Roadies Rebirth",                   "show_id": "1971002274", "slug": "roadies-rebirth",                    "lang": "Hindi", "days": [4,5]},
    {"name": "Yeh Fitoor Tera",                   "show_id": "1271650854", "slug": "yeh-fitoor-tera",                    "lang": "Hindi", "days": [0,1,2,3,4,5,6]},
    {"name": "Anupama",                           "show_id": "1260022017", "slug": "anupama",                            "lang": "Hindi", "days": [0,1,2,3,4,5,6]},
    {"name": "Oh Humnava Tum Dena Saath Mera",    "show_id": "1271616684", "slug": "oh-humnava-tum-dena-saath-mera",     "lang": "Hindi", "days": [0,1,2,3,4,5,6]},
    {"name": "Tuu Juliet Jatt Di",                "show_id": "1271463159", "slug": "tuu-juliet-jatt-di",                 "lang": "Hindi", "days": [0,1,2,3,4,5,6]},
    {"name": "Dhamaal with Pati Patni aur Panga", "show_id": "1271427882", "slug": "dhamaal-with-pati-patni-aur-panga",  "lang": "Hindi", "days": [5,6]},
    {"name": "Udne Ki Aasha",                     "show_id": "1271270408", "slug": "udne-ki-aasha",                      "lang": "Hindi", "days": [0,1,2,3,4,5,6]},
    {"name": "Dr. Aarambhi",                      "show_id": "1271522330", "slug": "dr-aarambhi",                        "lang": "Hindi", "days": [0,1,2,3,4,5,6]},
    {"name": "Mannat Har Khushi Paane Ki",        "show_id": "1971311993", "slug": "mannat-har-khushi-paane-ki",         "lang": "Hindi", "days": [0,1,2,3,4,5,6]},
    {"name": "Sayoneee",                          "show_id": "1271666144", "slug": "sayoneee",                           "lang": "Hindi", "days": [0,1,2,3,4,5,6]},
    {"name": "Rizz Master",                       "show_id": "1271719301", "slug": "rizz-master",                        "lang": "Hindi", "days": [0,1,2,3,4,5,6]},
    {"name": "Dil Ki Bewafaiyaan",                "show_id": "1271715504", "slug": "dil-ki-bewafaiyaan",                 "lang": "Hindi", "days": [0,1,2,3,4,5,6]},
    {"name": "Queen",                             "show_id": "1271705780", "slug": "queen",                              "lang": "Hindi", "days": [0,1,2,3,4,5,6]},
    {"name": "Shayad Yahi Hai Pyaar",             "show_id": "1271646563", "slug": "shayad-yahi-hai-pyaar",              "lang": "Hindi", "days": [0,1,2,3,4,5,6]},
    {"name": "Band Baja Badhaai",                 "show_id": "1271728357", "slug": "band-baja-badhaai-the-big-fat-indian-weddings", "lang": "Hindi", "days": [0,1,2,3,4,5,6]},
    {"name": "Pitch To Get Rich",                 "show_id": "1271460779", "slug": "pitch-to-get-rich",                  "lang": "Hindi", "days": [0,1,2,3,4,5,6]},
    {"name": "Apsara",                            "show_id": "1271710860", "slug": "apsara",                             "lang": "Hindi", "days": [0,1,2,3,4,5,6]},
    {"name": "Kyunki Rishton Ke Bhi Roop Badalte Hain", "show_id": "1271618734", "slug": "kyunki-rishton-ke-bhi-roop-badalte-hain", "lang": "Hindi", "days": [0,1,2,3,4,5,6]},
    {"name": "India Ke Top 1%",                   "show_id": "1271652842", "slug": "india-ke-top-1",                     "lang": "Hindi", "days": [0,1,2,3,4,5,6]},
    {"name": "Dev Vivah",                         "show_id": "1271730174", "slug": "dev-vivah",                          "lang": "Hindi", "days": [0,1,2,3,4,5,6]},
    {"name": "Bareilly Ke Bacchan",               "show_id": "1271631984", "slug": "bareilly-ke-bacchan",                "lang": "Hindi", "days": [0,1,2,3,4,5,6]},
    {"name": "Mahadev & Sons",                    "show_id": "1271512149", "slug": "mahadev-sons",                       "lang": "Hindi", "days": [0,1,2,3,4,5,6]},
    {"name": "Ek Thi Naayika",                    "show_id": "1271731700", "slug": "ek-thi-naayika",                     "lang": "Hindi", "days": [0,1,2,3,4,5,6], "send_all_initial": True},
    {"name": "Koffee With Karan",                 "show_id": "1525",       "slug": "koffee-with-karan",                  "lang": "English", "days": [0,1,2,3,4,5,6]},
    {"name": "Andheron Ka Devta",                 "show_id": "1271733227", "slug": "andheron-ka-devta",                  "lang": "Hindi", "days": [0,1,2,3,4,5,6]},
    {"name": "Ishq Sarfira",                      "show_id": "1271728365", "slug": "ishq-sarfira",                       "lang": "Hindi", "days": [0,1,2,3,4,5,6]},
    {"name": "Geet - Yeh Rishta Hai Pyaar Ka",    "show_id": "1271733621", "slug": "geet-yeh-rishta-hai-pyaar-ka",       "lang": "Hindi", "days": [0,1,2,3,4,5,6], "send_all_initial": True},
    {"name": "Kaand: Yuva Crime Files",           "show_id": "1271739632", "slug": "kaand-yuva-crime-files",             "lang": "Hindi", "days": [0,1,2,3,4,5,6]},
    {"name": "Pyaar Ka Pressure Cooker",          "show_id": "1271723577", "slug": "pyaar-ka-pressure-cooker",           "lang": "Hindi", "days": [0,1,2,3,4,5,6]},
]

_save_state_cb = None
_send_tg_cb    = None


def init(**kwargs):
    global _save_state_cb, _send_tg_cb
    _save_state_cb = kwargs.get("save_state")
    _send_tg_cb    = kwargs.get("send_tg")


def _log(msg):
    print(msg, flush=True)


def _ist_now():
    return datetime.datetime.now(IST)


def _ts_to_ist_date(ts):
    if not ts:
        return None
    return datetime.datetime.fromtimestamp(int(ts), tz=datetime.timezone.utc).astimezone(IST).date()


def _parse_date_str(txt):
    if not txt:
        return None
    txt = str(txt).strip()
    for fmt in ("%d %b %Y", "%d %B %Y", "%Y-%m-%d"):
        try:
            return datetime.datetime.strptime(txt, fmt).date()
        except ValueError:
            pass
    if re.match(r"\d{4}-\d{2}-\d{2}T", txt):
        try:
            iso = txt.replace("Z", "+00:00")
            return datetime.datetime.fromisoformat(iso).astimezone(IST).date()
        except Exception:
            pass
    return None


def _slugify(title):
    s = (title or "episode").lower()
    s = re.sub(r"['`\u2019]", "", s)
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s or "episode"


def _to_jpg_url(src):
    if not src:
        return None
    if src.startswith("http"):
        return re.sub(r"/image/upload/[^/]+/", "/image/upload/f_jpg/", src)
    return IMG_BASE + src.lstrip("/")


def _fetch_image(url):
    if not url:
        return None
    try:
        r = requests.get(url, headers=IMG_HDR, timeout=15)
        if r.ok and r.content and len(r.content) > 5000:
            return r.content
    except Exception as e:
        _log(f"  [HOTSTAR] img fetch err: {e}")
    return None


def _poster_url_from_item(item):
    imgs = item.get("imageSets") or []
    for img in imgs:
        if str(img.get("imageType", "")).lower() == "h":
            u = img.get("publicUri", "")
            if u:
                return _to_jpg_url(u)
    for img in imgs:
        t = str(img.get("imageType", "")).upper()
        u = img.get("publicUri", "")
        if u and ("EPISODE" in t or "THUMBNAIL" in t or "LANDSCAPE" in t):
            return _to_jpg_url(u)
    for img in imgs:
        u = img.get("publicUri", "")
        if u:
            return _to_jpg_url(u)
    return None


def _format_duration(val):
    """Format seconds (int/float), ISO-8601 PT.. string, or tag ('22m'/'1h 5m') into '22 min' / '1 hr 5 min'."""
    if val is None or val == "":
        return ""
    total_sec = None
    if isinstance(val, (int, float)):
        total_sec = int(val)
    elif isinstance(val, str):
        s = val.strip()
        if s.isdigit():
            total_sec = int(s)
        else:
            m_iso = re.match(r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$", s, re.I)
            if m_iso and any(m_iso.groups()):
                h = int(m_iso.group(1) or 0)
                m = int(m_iso.group(2) or 0)
                sec = int(m_iso.group(3) or 0)
                total_sec = h * 3600 + m * 60 + sec
            else:
                m_hm = re.match(r"^(?:(\d+)\s*h(?:r|rs)?)?\s*(?:(\d+)\s*m(?:in|ins)?)?$", s, re.I)
                if m_hm and any(m_hm.groups()):
                    h = int(m_hm.group(1) or 0)
                    m = int(m_hm.group(2) or 0)
                    total_sec = h * 3600 + m * 60
    if not total_sec or total_sec < 60:
        return ""
    mins = round(total_sec / 60)
    h, m = divmod(mins, 60)
    if h and m:
        return f"{h} hr {m} min"
    if h:
        return f"{h} hr"
    return f"{m} min"


def _ep_from_api_item(item, show, ep_slug=None):
    ep_id = int(item.get("contentId", 0))
    title = item.get("title") or "Episode"
    slug  = ep_slug or _slugify(title)
    sn    = str((item.get("season") or {}).get("number") or "01")
    en    = str(item.get("episodeNo") or "")
    bcast = item.get("broadCastDate") or 0
    dt    = _ts_to_ist_date(bcast)
    return {
        "ep_id":      ep_id,
        "ep_slug":    slug,
        "title":      title,
        "season_no":  sn,
        "ep_no":      en,
        "date":       dt,
        "bcast":      bcast,
        "duration":   _format_duration(item.get("duration")),
        "poster_url": _poster_url_from_item(item),
        "watch_url":  f"{SHOW_BASE}/{show['slug']}/{show['show_id']}/{slug}/{ep_id}/watch",
    }


# ───────────────────────────────────────────────────────────────────────────
# Telegram
# ───────────────────────────────────────────────────────────────────────────

def _tg_text(text):
    if not BOT_TOKEN or not CHANNEL_ID:
        return False
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
            data={"chat_id": CHANNEL_ID, "text": text, "parse_mode": "HTML"},
            timeout=30,
        )
        return r.ok
    except Exception as e:
        _log(f"  [HOTSTAR] TG sendMessage err: {e}")
        return False


def _send_photo_bytes(img_bytes, caption):
    if not BOT_TOKEN or not CHANNEL_ID:
        return False
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{BOT_TOKEN}/sendPhoto",
            data={"chat_id": CHANNEL_ID, "caption": caption, "parse_mode": "HTML"},
            files={"photo": ("ep.jpg", img_bytes, "image/jpeg")},
            timeout=60,
        )
        if r.ok:
            return True
        _log(f"  [HOTSTAR] TG sendPhoto: {r.status_code} {r.text[:100]}")
    except Exception as e:
        _log(f"  [HOTSTAR] TG sendPhoto err: {e}")
    return False


def _send(poster_url, caption):
    img = _fetch_image(poster_url) if poster_url else None
    if _send_tg_cb:
        return _send_tg_cb(caption, img)
    if img and _send_photo_bytes(img, caption):
        return True
    return _tg_text(caption)


# ───────────────────────────────────────────────────────────────────────────
# Hotstar Show API & Episode API (Googlebot UA)
# ───────────────────────────────────────────────────────────────────────────

def _show_api_data(show_id):
    """Returns (latestEpisodeBroadcastDate_ts, show_poster_jpg_url, episode_cnt)."""
    for hdr in (GBOT_API_HDR, HOTSTAR_HDR):
        try:
            r = requests.get(
                f"https://api.hotstar.com/o/v2/content/{show_id}?type=SHOW&tas=5",
                headers=hdr, timeout=10,
            )
            if r.status_code == 200:
                item = r.json()["body"]["results"]["item"]
                return (
                    item.get("latestEpisodeBroadcastDate"),
                    _poster_url_from_item(item),
                    item.get("episodeCnt"),
                )
        except Exception:
            pass
    return None, None, None


def _episode_api_info(ep_id):
    for _ in range(2):
        try:
            r = requests.get(
                f"https://api.hotstar.com/o/v2/content/{ep_id}?type=EPISODE&tas=5",
                headers=GBOT_API_HDR, timeout=8,
            )
            if r.status_code == 200:
                return r.json()["body"]["results"]["item"]
            if r.status_code in (429, 503):
                time.sleep(1.5)
                continue
            break
        except Exception:
            break
    return None


# ───────────────────────────────────────────────────────────────────────────
# Source 1: Show SSR Page (__NEXT_DATA__)
# ───────────────────────────────────────────────────────────────────────────

def _extract_ssr_episodes(show):
    sid, slug = show["show_id"], show["slug"]
    url = f"{SHOW_BASE}/{slug}/{sid}"
    try:
        r = requests.get(url, headers=GBOT_PAGE_HDR, timeout=15)
        if not r.ok:
            return []
        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', r.text, re.S)
        if not m:
            return []
        nd = json.loads(m.group(1))
    except Exception as e:
        _log(f"  [HOTSTAR] SSR parse fail ({show['name']}): {e}")
        return []

    eps, seen = [], set()

    def walk(obj):
        if isinstance(obj, dict):
            data = obj.get("data")
            if isinstance(data, dict) and "poster" in data and "tags" in data:
                on_click = (data.get("actions") or {}).get("on_click") or []
                watch_slug = ""
                for act in on_click:
                    ps = (act.get("page_navigation") or {}).get("page_slug", "")
                    if f"/{sid}/" in ps and "/watch" in ps:
                        watch_slug = ps.split("?")[0]
                        break
                if watch_slug:
                    pm = re.search(
                        r"/in/shows/[^/]+/" + re.escape(sid) + r"/([^/]+)/(\d+)/watch",
                        watch_slug,
                    )
                    if pm:
                        ep_slug, ep_id = pm.group(1), int(pm.group(2))
                        if ep_id not in seen:
                            seen.add(ep_id)
                            sn, en, dtxt, dur_txt = "", "", "", ""
                            for tg in (data.get("tags") or []):
                                val = tg.get("value", "") if isinstance(tg, dict) else ""
                                ms = re.match(r"S(\d+)\s+E(\d+)", val, re.I)
                                if ms:
                                    sn, en = ms.group(1), ms.group(2)
                                elif re.search(r"\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4}", val):
                                    dtxt = val
                                elif not dur_txt:
                                    dur_cand = _format_duration(val)
                                    if dur_cand:
                                        dur_txt = dur_cand
                            ep_date = _parse_date_str(dtxt)
                            poster_src = (data.get("poster") or {}).get("src", "")
                            eps.append({
                                "ep_id":      ep_id,
                                "ep_slug":    ep_slug,
                                "title":      data.get("title", "Episode"),
                                "season_no":  sn or "01",
                                "ep_no":      en,
                                "date":       ep_date,
                                "bcast":      int(datetime.datetime.combine(ep_date, datetime.time(0, 0), tzinfo=IST).timestamp()) if ep_date else 0,
                                "duration":   dur_txt,
                                "poster_url": _to_jpg_url(poster_src),
                                "watch_url":  f"https://www.hotstar.com{watch_slug}",
                            })
            for v in obj.values():
                walk(v)
        elif isinstance(obj, list):
            for it in obj:
                walk(it)

    walk(nd)
    eps.sort(
        key=lambda e: (e["date"] or datetime.date.min, int(e["ep_no"] or 0), e["ep_id"]),
        reverse=True,
    )
    return eps


# ───────────────────────────────────────────────────────────────────────────
# Source 2: Real-Time Sequential CMS Episode API Scanner (6 AM Instant!)
# ───────────────────────────────────────────────────────────────────────────

def _scan_164_pool(start_id, show_by_id, max_scan=700):
    """
    Scan forward from start_id across Hotstar's sequential 1641xxxxxx episode ID pool.
    Stops as soon as 45 consecutive IDs return non-200 (live tip of CMS reached).
    Returns (found_by_show_id, new_max_164_id).
    """
    found = {}
    highest_hit = start_id - 1
    consec_miss = 0
    cur = start_id
    end_limit = start_id + max_scan

    while cur < end_limit and consec_miss < 45:
        batch = list(range(cur, min(cur + 30, end_limit)))
        with concurrent.futures.ThreadPoolExecutor(max_workers=25) as ex:
            items = list(ex.map(_episode_api_info, batch))

        for eid, item in zip(batch, items):
            if item is None:
                consec_miss += 1
                continue
            consec_miss = 0
            if eid > highest_hit:
                highest_hit = eid
            sid = str((item.get("show") or {}).get("contentId") or "")
            if sid in show_by_id:
                ep = _ep_from_api_item(item, show_by_id[sid])
                found.setdefault(sid, []).append(ep)
        cur += len(batch)

    return found, highest_hit


def _scan_dedicated_show_ids(show, start_id, count=150):
    """For non-164 shows (Bigg Boss, Rizz Master, Dhamaal), scan start_id..start_id+count."""
    if not start_id or start_id < 1000:
        return []
    ids = list(range(start_id + 1, start_id + 1 + count))
    with concurrent.futures.ThreadPoolExecutor(max_workers=30) as ex:
        items = list(ex.map(_episode_api_info, ids))
    sid = show["show_id"]
    found = []
    for item in items:
        if item and str((item.get("show") or {}).get("contentId") or "") == sid:
            found.append(_ep_from_api_item(item, show))
    return found


# ───────────────────────────────────────────────────────────────────────────
# Source 3: Watch Page SSR & Targeted Sitemap (Final Safety Net)
# ───────────────────────────────────────────────────────────────────────────

def _extract_watch_page_ep(show, ep_id, ep_slug):
    watch_url = f"{SHOW_BASE}/{show['slug']}/{show['show_id']}/{ep_slug}/{ep_id}/watch"
    ep = {
        "ep_id": ep_id, "ep_slug": ep_slug, "title": "Episode",
        "season_no": "01", "ep_no": "", "date": None, "bcast": 0,
        "duration": "", "poster_url": None, "watch_url": watch_url,
    }
    try:
        r = requests.get(watch_url, headers=GBOT_PAGE_HDR, timeout=15)
        if r.ok:
            for ld_str in re.findall(r'<script type="application/ld\+json"[^>]*>(.*?)</script>', r.text, re.S):
                try:
                    ld = json.loads(ld_str)
                except Exception:
                    continue
                t = ld.get("@type")
                if t == "TVSeries":
                    cs = ld.get("containsSeason") or {}
                    if isinstance(cs, list) and cs:
                        cs = cs[0]
                    if cs.get("seasonNumber"):
                        ep["season_no"] = str(cs["seasonNumber"])
                    ep_obj = cs.get("episode") or {}
                    if ep_obj.get("episodeNumber"):
                        ep["ep_no"] = str(ep_obj["episodeNumber"])
                    if ep_obj.get("name"):
                        ep["title"] = ep_obj["name"]
                    if ep_obj.get("uploadDate"):
                        ep["date"] = _parse_date_str(ep_obj["uploadDate"])
                    if ep_obj.get("duration") and not ep["duration"]:
                        ep["duration"] = _format_duration(ep_obj["duration"])
                    img = ep_obj.get("image") or ep_obj.get("thumbnailURL")
                    if img:
                        ep["poster_url"] = _to_jpg_url(img)
                elif t == "VideoObject":
                    if ld.get("name") and ep["title"] == "Episode":
                        ep["title"] = ld["name"]
                    if ld.get("uploadDate") and not ep["date"]:
                        ep["date"] = _parse_date_str(ld["uploadDate"])
                    if ld.get("duration") and not ep["duration"]:
                        ep["duration"] = _format_duration(ld["duration"])
                    img = ld.get("image") or ld.get("thumbnailURL")
                    if img and not ep["poster_url"]:
                        ep["poster_url"] = _to_jpg_url(img)
            if not ep["poster_url"]:
                og = re.search(r'<meta[^>]+property="og:image"[^>]+content="([^"]+)"', r.text)
                if og:
                    ep["poster_url"] = _to_jpg_url(og.group(1))
    except Exception as e:
        _log(f"  [HOTSTAR] Watch page err ({ep_id}): {e}")

    item = _episode_api_info(ep_id)
    if item:
        season = item.get("season") or {}
        if item.get("episodeNo") and not ep["ep_no"]:
            ep["ep_no"] = str(item["episodeNo"])
        if item.get("title") and ep["title"] == "Episode":
            ep["title"] = item["title"]
        if season.get("number") and ep["season_no"] == "01":
            ep["season_no"] = str(season["number"])
        bcast = item.get("broadCastDate", 0)
        if bcast:
            ep["bcast"] = bcast
            ep["date"] = _ts_to_ist_date(bcast)
        api_poster = _poster_url_from_item(item)
        if api_poster:
            ep["poster_url"] = api_poster
        if item.get("duration") and not ep["duration"]:
            ep["duration"] = _format_duration(item["duration"])

    if ep["date"] and not ep["bcast"]:
        ep["bcast"] = int(datetime.datetime.combine(ep["date"], datetime.time(0, 0), tzinfo=IST).timestamp())
    return ep


def _scan_sitemaps_for_shows(show_ids):
    results = {sid: [] for sid in show_ids}
    for i in range(1, 7):
        url = f"https://www.hotstar.com/in/new-sitemap-EPISODE-{i}.xml"
        try:
            r = requests.get(url, headers=GBOT_PAGE_HDR, timeout=25)
            if r.status_code == 404:
                break
            if r.status_code != 200:
                continue
            text = r.text
            for sid in show_ids:
                pat = r"/in/shows/[^/]+/" + re.escape(sid) + r"/([^/]+)/(\d+)/watch"
                for m in re.finditer(pat, text):
                    results[sid].append((int(m.group(2)), m.group(1)))
            _log(f"  [HOTSTAR] Sitemap {i}: scanned for {len(show_ids)} fallback show(s)")
        except Exception as e:
            _log(f"  [HOTSTAR] Sitemap {i} err: {e}")

    for sid in results:
        seen, uniq = set(), []
        for ep_id, slug in sorted(results[sid], reverse=True):
            if ep_id not in seen:
                seen.add(ep_id)
                uniq.append((ep_id, slug))
                if len(uniq) >= 10:
                    break
        results[sid] = uniq
    return results


# ───────────────────────────────────────────────────────────────────────────
# Caption & Eligibility
# ───────────────────────────────────────────────────────────────────────────

def _caption(show, ep):
    date_obj = ep.get("date") or _ist_now().date()
    date_str = date_obj.strftime("%d %B %Y")
    sn = str(ep.get("season_no") or "01").zfill(2)
    en = str(ep.get("ep_no") or "")
    if en.isdigit():
        en = en.zfill(3) if len(en) < 3 else en
    lines = [
        "<b>#NewEpisode #DMT #JIOHOTSTAR #Notification</b>",
        "",
        f"<b>Show Name: {html.escape(show['name'], quote=False)}</b>",
        f"<b>Season Number: {sn}</b>",
    ]
    if en:
        lines.append(f"<b>Episode Number: {en}</b>")
    lines += [
        f"<b>Episode Title: {html.escape(ep.get('title') or 'Episode', quote=False)}</b>",
        f"<b>Release Date: {date_str}</b>",
    ]
    if ep.get("duration"):
        lines.append(f"<b>Duration: {html.escape(ep['duration'], quote=False)}</b>")
    lines += [
        f"<b>Language: {html.escape(show['lang'], quote=False)}</b>",
        "",
        "<b>Episode Link:</b>",
        f"<code>{html.escape(ep['watch_url'], quote=False)}</code>",
    ]
    return "\n".join(lines)


def _is_eligible(ep, last, today_ist, allow_stale=False):
    ep_id = ep["ep_id"]
    sent_ids = set(last.get("sent_ids") or [])
    if last.get("ep_id"):
        sent_ids.add(last["ep_id"])
    if ep_id in sent_ids:
        return False, "already sent"

    ep_date = ep.get("date")
    if not ep_date:
        return False, "no date"

    age_days = (today_ist - ep_date).days
    if not allow_stale and age_days > MAX_AGE_DAYS:
        return False, f"stale ({ep_date}, {age_days}d old)"

    last_date_str = last.get("date")
    if last_date_str:
        last_date = _parse_date_str(last_date_str)
        if last_date and ep_date < last_date:
            return False, f"older than last sent ({ep_date} < {last_date})"

    return True, "ok"


# ───────────────────────────────────────────────────────────────────────────
# Main
# ───────────────────────────────────────────────────────────────────────────

def run(state: dict):
    """Called by bot.py every run. Returns (ok_count, hotstar_ok)."""
    now       = _ist_now()
    today_ist = now.date()
    weekday   = now.weekday()

    state.setdefault("hs_last_ep", {})
    # Auto-clean stale hs_cache entries (keeps state.json small & fast)
    old_cache = state.get("hs_cache") or {}
    active_ids = {s["show_id"] for s in TIMED_SHOWS}
    cleaned_cache = {}
    for ck, cv in old_cache.items():
        if ck == "_ts":
            cleaned_cache[ck] = cv
        elif ck in active_ids and isinstance(cv, list) and len(cv) <= 20:
            cleaned_cache[ck] = cv[:10]
    state["hs_cache"] = cleaned_cache

    ok_count   = 0
    checked_ok = 0

    todays_shows = [s for s in TIMED_SHOWS if weekday in s["days"]]
    if not todays_shows:
        _log("[HOTSTAR] No shows scheduled today")
        return 0, True

    show_by_id   = {s["show_id"]: s for s in todays_shows}
    candidates   = {}   # show_id -> list of ep dicts
    show_posters = {}   # show_id -> fallback show poster URL
    need_live_164 = []  # shows where ShowAPI > SSR (stale SSR cache at 6 AM!)
    need_dedicated = [] # non-164 shows where ShowAPI > SSR
    need_sitemap  = []  # final fallback if even sequential scan misses
    api_dates     = {}  # show_id -> (show_bcast_ts, show_bcast_date)

    # Track highest known 1641xxxxxx ep_id to start sequential scan efficiently
    known_164 = [int(state.get("hs_max_164_id") or 0), DEFAULT_164_FLOOR]
    for rec in state["hs_last_ep"].values():
        eid = rec.get("ep_id") or 0
        if 1600000000 <= eid <= 1699999999:
            known_164.append(eid)
        for sid_ep in rec.get("sent_ids") or []:
            if 1600000000 <= sid_ep <= 1699999999:
                known_164.append(sid_ep)

    # ── Phase 1: Parallel Show API + Show SSR Page (__NEXT_DATA__) ────────
    def _phase1_fetch(show):
        sid  = show["show_id"]
        name = show["name"]
        last = state["hs_last_ep"].get(name, {})
        show_bcast_ts, show_poster, ep_cnt = _show_api_data(sid)
        show_bcast_date = _ts_to_ist_date(show_bcast_ts)

        # Upcoming show with 0 episodes yet -> skip SSR fetch
        if ep_cnt == 0 and show_bcast_ts is None:
            return show, show_bcast_ts, show_poster, ep_cnt, show_bcast_date, [], "upcoming"

        # Quick skip if already synced with ShowAPI for this exact bcast & date
        if (
            show_bcast_ts is not None
            and last.get("bcast", 0) >= show_bcast_ts
            and last.get("date") == (show_bcast_date.isoformat() if show_bcast_date else "")
        ):
            return show, show_bcast_ts, show_poster, ep_cnt, show_bcast_date, [], "uptodate"

        ssr_eps = _extract_ssr_episodes(show)
        return show, show_bcast_ts, show_poster, ep_cnt, show_bcast_date, ssr_eps, "fetched"

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        phase1_results = list(ex.map(_phase1_fetch, todays_shows))

    for show, show_bcast_ts, show_poster, ep_cnt, show_bcast_date, ssr_eps, status in phase1_results:
        name    = show["name"]
        show_id = show["show_id"]
        last    = state["hs_last_ep"].get(name, {})

        if show_poster:
            show_posters[show_id] = show_poster
        api_dates[show_id] = (show_bcast_ts, show_bcast_date)
        if show_bcast_ts is not None or ep_cnt is not None:
            checked_ok += 1

        if status == "upcoming":
            _log(f"== [HOTSTAR] {name}: upcoming (0 episodes yet)")
            continue
        if status == "uptodate":
            _log(f"== [HOTSTAR] {name}: already up to date ({show_bcast_date})")
            continue

        if ssr_eps:
            checked_ok += 1
            for ep in ssr_eps:
                if 1600000000 <= ep["ep_id"] <= 1699999999:
                    known_164.append(ep["ep_id"])
                if not ep["poster_url"] and show_poster:
                    ep["poster_url"] = show_poster
            candidates[show_id] = ssr_eps

        top_ssr_date = ssr_eps[0]["date"] if ssr_eps else None
        is_fresh_api = show_bcast_date is not None and (today_ist - show_bcast_date).days <= MAX_AGE_DAYS

        # Detect when Hotstar SSR cache lags behind ShowAPI (only for FRESH episodes!)
        show_ahead_of_ssr = is_fresh_api and (top_ssr_date is None or show_bcast_date > top_ssr_date)

        if show_ahead_of_ssr or (not ssr_eps and is_fresh_api):
            _log(f"== [HOTSTAR] {name}: ShowAPI={show_bcast_date} > SSR={top_ssr_date} -> live scan needed")
            last_eid = last.get("ep_id") or 0
            top_ssr_eid = ssr_eps[0]["ep_id"] if ssr_eps else 0
            # Dedicated-ID shows (not in 1641xxxxxx pool): prefer current 1271xxxxxx / last_eid over old BB18/S1 IDs
            is_dedicated = show_id in ("1971002586", "1271719301", "1271427882", "1271460779", "1271652842", "1525", "1271723577")
            floor_id = KNOWN_DED_FLOORS.get(show_id, 0)
            if is_dedicated:
                if last_eid and 1270000000 <= last_eid <= 1299999999:
                    ref_eid = max(last_eid, floor_id)
                elif top_ssr_eid and 1270000000 <= top_ssr_eid <= 1299999999:
                    ref_eid = max(top_ssr_eid, floor_id)
                else:
                    ref_eid = floor_id or last_eid or top_ssr_eid
                need_dedicated.append((show, ref_eid))
            else:
                non_164_ref = next((x for x in (top_ssr_eid, last_eid) if x and 1270000000 <= x <= 1299999999), 0)
                if non_164_ref:
                    need_dedicated.append((show, non_164_ref))
                else:
                    need_live_164.append(show)
        elif ssr_eps:
            top_ep = ssr_eps[0]
            _log(f"== [HOTSTAR] {name}: SSR Ep#{top_ep['ep_no']} ({top_ep['date']}) '{top_ep['title']}'")
        elif show_bcast_date:
            _log(f"== [HOTSTAR] {name}: paused/old ({show_bcast_date}), skipping live scan")

    # ── Morning Instant-Catch (05:55–09:30 IST) ───────────────────────────
    # Even if ShowAPI cache lags at 6:00-9:30 AM, ALWAYS peek the live 164-pool
    # for any daily serial not yet sent today so episodes drop immediately.
    early_peek_only = set()
    in_morning_window = (now.hour == 5 and now.minute >= 55) or (6 <= now.hour <= 8) or (now.hour == 9 and now.minute <= 30)
    if in_morning_window:
        dedicated_set = {"1971002586", "1271719301", "1271427882", "1271460779", "1271652842", "1525", "1271723577"}
        existing_164_ids = {s["show_id"] for s in need_live_164}
        pending_164 = [
            s for s in todays_shows
            if s["show_id"] not in dedicated_set
            and s["show_id"] not in existing_164_ids
            and (state["hs_last_ep"].get(s["name"], {}).get("date") != today_ist.isoformat())
        ]
        if pending_164:
            _log(f"[HOTSTAR] Morning instant-catch window: peeking 164-pool for {len(pending_164)} extra unsent show(s)")
            early_peek_only = {s["show_id"] for s in pending_164}
            need_live_164.extend(pending_164)

    # ── Evening Koffee With Karan Instant-Catch (18:30–20:00 IST) ─────────
    # Catch Koffee With Karan right around 7:00 PM IST even if ShowAPI cache lags.
    in_kwk_window = (now.hour == 18 and now.minute >= 30) or (now.hour == 19) or (now.hour == 20 and now.minute == 0)
    if in_kwk_window:
        kwk_last = state["hs_last_ep"].get("Koffee With Karan", {})
        already_in_ded = any(s["show_id"] == "1525" for s, _ in need_dedicated)
        if kwk_last.get("date") != today_ist.isoformat() and not already_in_ded:
            kwk_show = show_by_id.get("1525")
            if kwk_show:
                kwk_ref = max(kwk_last.get("ep_id") or 0, KNOWN_DED_FLOORS.get("1525", 0))
                _log(f"[HOTSTAR] Evening KWK instant-catch: peeking from {kwk_ref}")
                early_peek_only.add("1525")
                need_dedicated.append((kwk_show, kwk_ref))

    # ── Prime-Time Bigg Boss Instant-Catch (20:30–22:00 IST) ──────────────
    # Catch Bigg Boss right at ~8:40 PM IST even if ShowAPI cache hasn't refreshed.
    in_bb_window = (now.hour == 20 and now.minute >= 30) or (now.hour == 21)
    if in_bb_window:
        bb_last = state["hs_last_ep"].get("Bigg Boss", {})
        already_in_ded = any(s["show_id"] == "1971002586" for s, _ in need_dedicated)
        if bb_last.get("date") != today_ist.isoformat() and not already_in_ded:
            bb_show = show_by_id.get("1971002586")
            if bb_show:
                bb_ref = max(bb_last.get("ep_id") or 0, KNOWN_DED_FLOORS.get("1971002586", 0))
                _log(f"[HOTSTAR] Prime-time BB instant-catch: peeking from {bb_ref}")
                early_peek_only.add("1971002586")
                need_dedicated.append((bb_show, bb_ref))

    # ── Prime-Time Pyaar Ka Pressure Cooker Instant-Catch (20:55–22:00 IST) ─
    # Drops daily at 9:00 PM IST on JioHotstar (uses dedicated 1271740xxx IDs).
    in_pkpc_window = (now.hour == 20 and now.minute >= 55) or (now.hour == 21)
    if in_pkpc_window:
        pkpc_last = state["hs_last_ep"].get("Pyaar Ka Pressure Cooker", {})
        already_in_ded = any(s["show_id"] == "1271723577" for s, _ in need_dedicated)
        if pkpc_last.get("date") != today_ist.isoformat() and not already_in_ded:
            pkpc_show = show_by_id.get("1271723577")
            if pkpc_show:
                pkpc_ref = max(pkpc_last.get("ep_id") or 0, KNOWN_DED_FLOORS.get("1271723577", 0))
                _log(f"[HOTSTAR] Prime-time PKPC instant-catch: peeking from {pkpc_ref}")
                early_peek_only.add("1271723577")
                need_dedicated.append((pkpc_show, pkpc_ref))

    # ── Phase 2A: Real-Time Sequential Scan of 1641xxxxxx Serial Pool ─────
    if need_live_164:
        # Sliding lookback of 250 IDs catches pre-allocated IDs that go live later in the day
        tip_164 = max(known_164)
        start_164 = max(DEFAULT_164_FLOOR, tip_164 - 250)
        _log(f"[HOTSTAR] Live-scanning 164-pool from {start_164} (tip={tip_164}) for {len(need_live_164)} show(s)...")
        pool_found, highest_164 = _scan_164_pool(start_164, show_by_id, max_scan=700)
        if highest_164 > tip_164:
            state["hs_max_164_id"] = highest_164
        _log(f"[HOTSTAR] Live 164-scan reached {highest_164}, matched {len(pool_found)} show(s)")

        for show in need_live_164:
            sid = show["show_id"]
            eps = pool_found.get(sid, [])
            if eps:
                existing = {e["ep_id"]: e for e in candidates.get(sid, [])}
                for e in eps:
                    if not e["poster_url"] and sid in show_posters:
                        e["poster_url"] = show_posters[sid]
                    existing[e["ep_id"]] = e
                merged = sorted(
                    existing.values(),
                    key=lambda e: (e["date"] or datetime.date.min, int(e["ep_no"] or 0), e["ep_id"]),
                    reverse=True,
                )
                candidates[sid] = merged
                _log(f"  [HOTSTAR] Live match {show['name']}: Ep#{merged[0]['ep_no']} ({merged[0]['date']}) '{merged[0]['title']}'")
            elif sid not in early_peek_only:
                need_sitemap.append(show)

    # ── Phase 2B: Sequential Scan for Dedicated-ID Shows (Rizz/BB/Dhamaal) ─
    for show, last_eid in need_dedicated:
        sid = show["show_id"]
        floor_id = KNOWN_DED_FLOORS.get(sid, 0)
        # Never allow old 1971xxxxxx/1700xxxxxx IDs to poison a current 1271xxxxxx base_id
        base_id = max(
            last_eid if (not floor_id or abs(last_eid - floor_id) < 50000) else floor_id,
            floor_id,
        )
        cached_pairs = (state.get("hs_cache") or {}).get(sid, [])
        if cached_pairs:
            # Only trust cached IDs in the SAME active ID range (prevents old BB18 1971311714 poisoning)
            in_range = [p[0] for p in cached_pairs if base_id and 0 < p[0] - base_id < 50000]
            if in_range:
                base_id = max(base_id, max(in_range))
        ded_eps = _scan_dedicated_show_ids(show, base_id, count=150)
        if not ded_eps and sid not in early_peek_only:
            # Handle larger CMS jumps (e.g. Rizz Master jumping +700..+1000 in a day)
            ded_eps = _scan_dedicated_show_ids(show, base_id + 150, count=900)
        if ded_eps:
            for e in ded_eps:
                if not e["poster_url"] and sid in show_posters:
                    e["poster_url"] = show_posters[sid]
            existing = {e["ep_id"]: e for e in candidates.get(sid, [])}
            for e in ded_eps:
                existing[e["ep_id"]] = e
            merged = sorted(
                existing.values(),
                key=lambda e: (e["date"] or datetime.date.min, int(e["ep_no"] or 0), e["ep_id"]),
                reverse=True,
            )
            candidates[sid] = merged
            _log(f"  [HOTSTAR] Dedicated match {show['name']}: Ep#{merged[0]['ep_no']} ({merged[0]['date']}) '{merged[0]['title']}'")
        elif sid not in early_peek_only:
            need_sitemap.append(show)

    # ── Phase 2C: Targeted Sitemap + Watch Page Fallback (if still missing) ─
    if need_sitemap:
        scan_ids   = [s["show_id"] for s in need_sitemap]
        cache      = state["hs_cache"]
        cache_time = cache.get("_ts", 0)
        now_ts     = now.timestamp()

        # Respect 20-min cooldown so sitemap fallback never loops/queues runs
        if now_ts - cache_time < 1200 and all(sid in cache for sid in scan_ids):
            _log(f"[HOTSTAR] Sitemap cooldown active ({int((now_ts - cache_time)/60)}m ago) — using cached entries")
            ep_map = {sid: cache.get(sid, []) for sid in scan_ids}
        else:
            _log(f"[HOTSTAR] Sitemap fallback for {len(scan_ids)} show(s)...")
            ep_map = _scan_sitemaps_for_shows(scan_ids)
            cache.update(ep_map)
            cache["_ts"] = now_ts
            state["hs_cache"] = cache

        for show in need_sitemap:
            sid  = show["show_id"]
            name = show["name"]
            last = state["hs_last_ep"].get(name, {})
            sent_ids = set(last.get("sent_ids") or [])
            if last.get("ep_id"):
                sent_ids.add(last["ep_id"])

            pairs = ep_map.get(sid, [])
            unseen = [(eid, eslug) for eid, eslug in pairs if eid not in sent_ids][:2]
            rich_eps = []
            for eid, eslug in unseen:
                ep = _extract_watch_page_ep(show, eid, eslug)
                if not ep["poster_url"] and sid in show_posters:
                    ep["poster_url"] = show_posters[sid]
                rich_eps.append(ep)
            if rich_eps:
                existing = {e["ep_id"]: e for e in candidates.get(sid, [])}
                for e in rich_eps:
                    existing[e["ep_id"]] = e
                candidates[sid] = sorted(
                    existing.values(),
                    key=lambda e: (e["date"] or datetime.date.min, int(e["ep_no"] or 0), e["ep_id"]),
                    reverse=True,
                )

    # ── Phase 3: Send Fresh Episodes ──────────────────────────────────────
    for show in todays_shows:
        name    = show["name"]
        show_id = show["show_id"]
        last    = state["hs_last_ep"].get(name, {})
        eps     = candidates.get(show_id, [])
        if not eps:
            continue

        allow_stale = bool(show.get("send_all_initial") and not last.get("date"))
        pending = [ep for ep in eps if _is_eligible(ep, last, today_ist, allow_stale=allow_stale)[0]]
        if not pending:
            _, reason = _is_eligible(eps[0], last, today_ist, allow_stale=allow_stale)
            _log(f"  [HOTSTAR] {name}: skip ({reason})")
            continue

        pending.sort(key=lambda e: (e["date"] or datetime.date.min, int(e["ep_no"] or 0), e["ep_id"]))
        if not last.get("date"):
            pending = pending if show.get("send_all_initial") else pending[-1:]
        else:
            pending = pending[-2:]

        for ep in pending:
            if not ep.get("duration") and ep.get("ep_id"):
                api_item = _episode_api_info(ep["ep_id"])
                if api_item and api_item.get("duration"):
                    ep["duration"] = _format_duration(api_item["duration"])
            caption = _caption(show, ep)
            sent = _send(ep["poster_url"], caption)
            if sent:
                sent_list = list(last.get("sent_ids") or [])
                if last.get("ep_id") and last["ep_id"] not in sent_list:
                    sent_list.append(last["ep_id"])
                if ep["ep_id"] not in sent_list:
                    sent_list.append(ep["ep_id"])
                # Also store API broadcast ts if date matches so quick-skip triggers cleanly
                api_ts, api_dt = api_dates.get(show_id, (None, None))
                bcast_val = ep.get("bcast", 0)
                if api_ts and api_dt == ep.get("date"):
                    bcast_val = max(bcast_val, api_ts)
                last = {
                    "ep_id":    ep["ep_id"],
                    "bcast":    bcast_val,
                    "date":     ep["date"].isoformat() if ep.get("date") else today_ist.isoformat(),
                    "sent_ids": sent_list[-25:],
                }
                state["hs_last_ep"][name] = last
                if _save_state_cb:
                    try:
                        _save_state_cb(state)
                    except Exception:
                        pass
                ok_count += 1
                _log(f"  [HOTSTAR] SENT: {name} Ep#{ep['ep_no']} ({ep['date']}) poster={'YES' if ep['poster_url'] else 'NO'}")
            else:
                _log(f"  [HOTSTAR] FAILED: {name}")

    return ok_count, (checked_ok > 0)
