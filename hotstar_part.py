"""
hotstar_part.py  –  JioHotstar Episode Notifications  (v10 FINAL)
==================================================================
Fixes in v10:
  1. Primary source = Show SSR Page (__NEXT_DATA__) via Googlebot UA:
     - Instant detection as soon as episode drops (6 AM IST, zero sitemap lag)
     - Direct episode-specific thumbnail (poster.src), title, season, ep_no, date
  2. Targeted Sitemap + Watch Page JSON-LD/og:image fallback:
     - Automatically triggers only for shows whose SSR page sorts asc (e.g. Rizz Master)
     - Extracts exact metadata + episode thumbnail from Watch Page HTML
     - Caps hs_cache to max 10 items per fallback show (prevents state.json bloat)
  3. Fixed broken show IDs & slugs:
     - Yeh Rishta Kya Kehlata Hai: 586 (was broken 1500000715)
     - Udne Ki Aasha: 1271270408 (was football clip 1260161865)
     - Oh Humnava slug corrected
  4. Fixed stale / old episode spam & Bigg Boss ID bug:
     - Never compares ep_id > last_ep across seasons (uses sent_ids + date)
     - Rejects any episode older than 1 day (never sends 15 May / 2 Feb / stale episodes)
  5. Image format fix:
     - Always uses /f_jpg/ (Telegram rejects AVIF from /f_auto/)
     - Downloads JPEG bytes and uploads directly to Telegram
"""

import os
import re
import json
import time
import datetime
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

# Only send episodes from today or yesterday IST (never send old May/Feb/stale eps)
MAX_AGE_DAYS = 1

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
    dt = datetime.datetime.fromtimestamp(int(ts), tz=datetime.timezone.utc).astimezone(IST)
    return dt.date()


def _parse_date_str(txt):
    if not txt:
        return None
    txt = str(txt).strip()
    for fmt in ("%d %b %Y", "%d %B %Y", "%Y-%m-%d"):
        try:
            return datetime.datetime.strptime(txt, fmt).date()
        except ValueError:
            pass
    m = re.match(r"(\d{4}-\d{2}-\d{2})T", txt)
    if m:
        try:
            # ISO UTC timestamp (e.g. 2026-12-02T18:30:00Z) -> convert to IST
            iso = txt.replace("Z", "+00:00")
            return datetime.datetime.fromisoformat(iso).astimezone(IST).date()
        except Exception:
            pass
    return None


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
    """Returns (latestEpisodeBroadcastDate_ts, show_poster_jpg_url)."""
    for hdr in (GBOT_API_HDR, HOTSTAR_HDR):
        try:
            r = requests.get(
                f"https://api.hotstar.com/o/v2/content/{show_id}?type=SHOW&tas=5",
                headers=hdr, timeout=10,
            )
            if r.status_code == 200:
                item = r.json()["body"]["results"]["item"]
                return item.get("latestEpisodeBroadcastDate"), _poster_url_from_item(item)
        except Exception:
            pass
    return None, None


def _episode_api_info(ep_id):
    for _ in range(2):
        try:
            r = requests.get(
                f"https://api.hotstar.com/o/v2/content/{ep_id}?type=EPISODE&tas=5",
                headers=GBOT_API_HDR, timeout=10,
            )
            if r.status_code == 200:
                return r.json()["body"]["results"]["item"]
            if r.status_code in (429, 503):
                time.sleep(2)
                continue
            break
        except Exception:
            break
    return None


# ───────────────────────────────────────────────────────────────────────────
# Primary Source: Show SSR Page (__NEXT_DATA__)
# ───────────────────────────────────────────────────────────────────────────

def _extract_ssr_episodes(show):
    """
    Fetch Show SSR HTML with Googlebot UA and parse __NEXT_DATA__
    PlayableContentWidget items.
    Returns list of episode dicts sorted newest-first by date, ep_no, ep_id.
    """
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

    eps = []
    seen = set()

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
                            sn, en, dtxt = "", "", ""
                            for tg in (data.get("tags") or []):
                                val = tg.get("value", "") if isinstance(tg, dict) else ""
                                ms = re.match(r"S(\d+)\s+E(\d+)", val, re.I)
                                if ms:
                                    sn, en = ms.group(1), ms.group(2)
                                elif re.search(r"\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4}", val):
                                    dtxt = val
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
# Fallback Source: Watch Page SSR (JSON-LD + og:image) & Targeted Sitemap
# ───────────────────────────────────────────────────────────────────────────

def _extract_watch_page_ep(show, ep_id, ep_slug):
    """Fetch Watch Page SSR HTML for rich episode metadata & episode poster."""
    watch_url = f"{SHOW_BASE}/{show['slug']}/{show['show_id']}/{ep_slug}/{ep_id}/watch"
    ep = {
        "ep_id":      ep_id,
        "ep_slug":    ep_slug,
        "title":      "Episode",
        "season_no":  "01",
        "ep_no":      "",
        "date":       None,
        "bcast":      0,
        "poster_url": None,
        "watch_url":  watch_url,
    }

    # 1. Try Watch Page SSR (JSON-LD + og:image) — never IP-blocked
    try:
        r = requests.get(watch_url, headers=GBOT_PAGE_HDR, timeout=15)
        if r.ok:
            lds = re.findall(r'<script type="application/ld\+json"[^>]*>(.*?)</script>', r.text, re.S)
            for ld_str in lds:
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
                    img = ep_obj.get("image") or ep_obj.get("thumbnailURL")
                    if img:
                        ep["poster_url"] = _to_jpg_url(img)
                elif t == "VideoObject":
                    if ld.get("name") and ep["title"] == "Episode":
                        ep["title"] = ld["name"]
                    if ld.get("uploadDate") and not ep["date"]:
                        ep["date"] = _parse_date_str(ld["uploadDate"])
                    img = ld.get("image") or ld.get("thumbnailURL")
                    if img and not ep["poster_url"]:
                        ep["poster_url"] = _to_jpg_url(img)

            if not ep["poster_url"]:
                og = re.search(r'<meta[^>]+property="og:image"[^>]+content="([^"]+)"', r.text)
                if og:
                    ep["poster_url"] = _to_jpg_url(og.group(1))
    except Exception as e:
        _log(f"  [HOTSTAR] Watch page fetch err ({ep_id}): {e}")

    # 2. Enrich / fill gaps with Episode API (Googlebot UA)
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

    if ep["date"] and not ep["bcast"]:
        ep["bcast"] = int(datetime.datetime.combine(ep["date"], datetime.time(0, 0), tzinfo=IST).timestamp())
    return ep


def _scan_sitemaps_for_shows(show_ids):
    """Scan episode sitemaps ONLY for targeted fallback show_ids (keeps top 10 per show)."""
    results = {sid: [] for sid in show_ids}
    for i in range(1, 10):
        url = f"https://www.hotstar.com/in/new-sitemap-EPISODE-{i}.xml"
        try:
            r = requests.get(url, headers=GBOT_PAGE_HDR, timeout=60)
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
# Caption & Freshness Check
# ───────────────────────────────────────────────────────────────────────────

def _caption(show, ep):
    date_obj = ep.get("date") or _ist_now().date()
    date_str = date_obj.strftime("%d %B %Y")
    sn = str(ep.get("season_no") or "01").zfill(2)
    en = str(ep.get("ep_no") or "")
    if en.isdigit():
        en = en.zfill(3) if len(en) < 3 else en
    lines = [
        "#NewEpisode #DMT #JIOHOTSTAR #Notification",
        "",
        f"Show Name: {show['name']}",
        f"Season Number: {sn}",
    ]
    if en:
        lines.append(f"Episode Number: {en}")
    lines += [
        f"Episode Title: {ep.get('title') or 'Episode'}",
        f"Release Date: {date_str}",
        f"Language: {show['lang']}",
        "",
        "Episode Link:",
        f"<code>{ep['watch_url']}</code>",
    ]
    return "\n".join(lines)


def _is_eligible(ep, last, today_ist):
    """
    Returns (True, reason) only if:
      - Not already sent (ep_id not in sent_ids and != last['ep_id'])
      - Has a valid recent release date (Today or Yesterday IST, max MAX_AGE_DAYS old)
      - Not older than last sent episode's date
    """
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
    if age_days > MAX_AGE_DAYS:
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
    # Keep hs_cache clean & small (remove huge legacy sitemap lists if any)
    old_cache = state.get("hs_cache") or {}
    if any(isinstance(v, list) and len(v) > 20 for v in old_cache.values()):
        state["hs_cache"] = {}
    else:
        state.setdefault("hs_cache", {})

    ok_count   = 0
    checked_ok = 0

    todays_shows = [s for s in TIMED_SHOWS if weekday in s["days"]]
    if not todays_shows:
        _log("[HOTSTAR] No shows scheduled today")
        return 0, True

    need_sitemap = []
    candidates   = {}   # show_id -> list of parsed episode dicts

    # ── Phase 1: Show API + SSR Show Page (__NEXT_DATA__) ─────────────────
    for show in todays_shows:
        name    = show["name"]
        show_id = show["show_id"]
        last    = state["hs_last_ep"].get(name, {})

        show_bcast_ts, show_poster = _show_api_data(show_id)
        show_bcast_date = _ts_to_ist_date(show_bcast_ts)

        # Quick skip if Show API explicitly tells us last episode is already stale (>1d old)
        # AND we still check SSR just in case, unless bcast matches already-sent date & ep_id
        ssr_eps = _extract_ssr_episodes(show)
        if ssr_eps:
            checked_ok += 1
            for ep in ssr_eps:
                if not ep["poster_url"] and show_poster:
                    ep["poster_url"] = show_poster
            candidates[show_id] = ssr_eps

        top_ssr_date = ssr_eps[0]["date"] if ssr_eps else None

        # Does SSR lag behind Show API? (e.g. Rizz Master sorts Ep 1..10 asc on SSR!)
        ssr_needs_fallback = False
        already_synced_with_api = (
            show_bcast_ts is not None
            and last.get("bcast", 0) >= show_bcast_ts
            and last.get("date") == (show_bcast_date.isoformat() if show_bcast_date else "")
        )
        if already_synced_with_api:
            _log(f"== [HOTSTAR] {name}: ShowAPI already synced ({show_bcast_date})")
            continue

        if not ssr_eps:
            ssr_needs_fallback = True
        elif show_bcast_date and top_ssr_date and show_bcast_date > top_ssr_date:
            if (today_ist - show_bcast_date).days <= MAX_AGE_DAYS:
                ssr_needs_fallback = True

        if ssr_needs_fallback:
            _log(f"== [HOTSTAR] {name}: SSR top={top_ssr_date}, ShowAPI={show_bcast_date} -> sitemap fallback")
            need_sitemap.append((show, show_poster))
        else:
            top_ep = ssr_eps[0]
            _log(f"== [HOTSTAR] {name}: SSR Ep#{top_ep['ep_no']} ({top_ep['date']}) '{top_ep['title']}'")

    # ── Phase 2: Targeted Sitemap Fallback (only for asc/missing SSR) ─────
    if need_sitemap:
        scan_ids   = [s["show_id"] for s, _ in need_sitemap]
        cache      = state["hs_cache"]
        cache_time = cache.get("_ts", 0)
        now_ts     = now.timestamp()

        if (now_ts - cache_time) > 1200 or not all(sid in cache for sid in scan_ids):
            _log(f"[HOTSTAR] Scanning sitemaps for {len(scan_ids)} fallback show(s)...")
            ep_map = _scan_sitemaps_for_shows(scan_ids)
            cache.update(ep_map)
            cache["_ts"] = now_ts
            state["hs_cache"] = cache
        else:
            ep_map = cache

        for show, show_poster in need_sitemap:
            sid  = show["show_id"]
            name = show["name"]
            last = state["hs_last_ep"].get(name, {})
            sent_ids = set(last.get("sent_ids") or [])
            if last.get("ep_id"):
                sent_ids.add(last["ep_id"])

            pairs = ep_map.get(sid, [])
            unseen = [(eid, eslug) for eid, eslug in pairs if eid not in sent_ids][:3]
            rich_eps = []
            for eid, eslug in unseen:
                ep = _extract_watch_page_ep(show, eid, eslug)
                if not ep["poster_url"] and show_poster:
                    ep["poster_url"] = show_poster
                rich_eps.append(ep)
            if rich_eps:
                checked_ok += 1
                rich_eps.sort(
                    key=lambda e: (e["date"] or datetime.date.min, int(e["ep_no"] or 0), e["ep_id"]),
                    reverse=True,
                )
                candidates[sid] = rich_eps
                top = rich_eps[0]
                _log(f"== [HOTSTAR] {name}: Sitemap+Watch Ep#{top['ep_no']} ({top['date']}) '{top['title']}'")
            else:
                _log(f"== [HOTSTAR] {name}: no unseen sitemap episodes")

    # ── Phase 3: Send Fresh Episodes (Oldest-eligible first, newest last) ──
    for show in todays_shows:
        name    = show["name"]
        show_id = show["show_id"]
        last    = state["hs_last_ep"].get(name, {})
        eps     = candidates.get(show_id, [])
        if not eps:
            continue

        pending = []
        for ep in eps:
            ok, reason = _is_eligible(ep, last, today_ist)
            if ok:
                pending.append(ep)

        if not pending:
            top = eps[0]
            _, reason = _is_eligible(top, last, today_ist)
            _log(f"  [HOTSTAR] {name}: skip ({reason})")
            continue

        # Sort chronologically (oldest eligible -> newest)
        # On first/migrated run (no last["date"]), send only the 1 latest episode (like SonyLIV/ZEE5)
        pending.sort(key=lambda e: (e["date"] or datetime.date.min, int(e["ep_no"] or 0), e["ep_id"]))
        pending = pending[-1:] if not last.get("date") else pending[-2:]

        for ep in pending:
            caption = _caption(show, ep)
            sent = _send(ep["poster_url"], caption)
            if sent:
                sent_list = list(last.get("sent_ids") or [])
                if last.get("ep_id") and last["ep_id"] not in sent_list:
                    sent_list.append(last["ep_id"])
                if ep["ep_id"] not in sent_list:
                    sent_list.append(ep["ep_id"])
                last = {
                    "ep_id":    ep["ep_id"],
                    "bcast":    ep.get("bcast", 0),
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
