"""SonyLIV + ZEE5 + Dangal Play serials -> Telegram notifier (multi-show)."""
import html
import json
import os
import re
import sys
import threading
import concurrent.futures
from datetime import datetime, timedelta, timezone
from urllib.parse import quote, urlparse

import requests

try:
    from curl_cffi import requests as cffi_requests
    HAS_CURL_CFFI = True
except ImportError:
    HAS_CURL_CFFI = False

# Dangal Play ka response AES se encrypted aata hai. 'cryptography' install na ho toh
# sirf Dangal wala hissa skip hoga, baaki bot (SonyLIV/ZEE5) bilkul normal chalega.
try:
    from cryptography.hazmat.primitives import padding as _padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    HAS_CRYPTO = True
except ImportError:
    HAS_CRYPTO = False

# ---------------------------------------------------------------
# SONYLIV SHOWS: (naam, show_id, link wala slug)
# link: https://www.sonyliv.com/shows/<slug>-<show_id>
# ---------------------------------------------------------------
SHOWS = [
    {"name": "Taarak Mehta Ka Ooltah Chashmah", "id": 1700000084,
     "slug": "taarak-mehta-ka-ooltah-chashmah"},
    {"name": "Hastinapur Ke Veer", "id": 1790007734,
     "slug": "hastinapur-ke-veer"},
    {"name": "Kyunki Papa Kehte Hain", "id": 1790007859,
     "slug": "kyunki-papa-kehte-hain"},
    {"name": "Hui Gumm Yaadein Ek Doctor Do Zindagiyaan", "id": 1790006770,
     "slug": "hui-gumm-yaadein-ek-doctor-do-zindagiyaan"},
    {"name": "Family Full House with Rohit Sharma", "id": 1790007851,
     "slug": "family-full-house-with-rohit-sharma"},
    {"name": "Indian Game Show", "id": 1790007836,
     "slug": "indian-game-show"},
    {"name": "Kaun Banega Crorepati", "id": 1700000195,
     "slug": "kaun-banega-crorepati"},
    {"name": "Pushpa Impossible", "id": 1700000921,
     "slug": "pushpa-impossible"},
    {"name": "Lo Chudail Chali Sasural", "id": 1790007924,
     "slug": "lo-chudail-chali-sasural"},
    {"name": "Indian Idol - Legends Return", "id": 1790007916,
     "slug": "indian-idol-legends-return"},
]

# ---------------------------------------------------------------
# ZEE5 SHOWS: show page ka link hota hai
# https://www.zee5.com/tv-shows/details/<slug>/<id>
# ---------------------------------------------------------------
ZEE5_SHOWS = [
    {"name": "Tumm Se Tumm Tak", "id": "0-6-4z5727104", "slug": "tumm-se-tumm-tak"},
    {"name": "Humari Radha", "id": "0-6-4z5990458", "slug": "humari-radha"},
    {"name": "Tu Hi Re Dil Mein", "id": "0-6-4z5906051", "slug": "tu-hi-re-dil-mein"},
    {"name": "Lakshmi Nivas", "id": "0-6-4z5891598", "slug": "lakshmi-nivas"},
    {"name": "Ganga Mai Ki Betiyan", "id": "0-6-4z5793364", "slug": "ganga-mai-ki-betiyan"},
    {"name": "Vasudha", "id": "0-6-4z5612471", "slug": "vasudha"},
    {"name": "Sach Subhash Chandra Show", "id": "0-6-4z5865856", "slug": "sach-subhash-chandra-show"},
    {"name": "Dilo Ki Ram Leela", "id": "0-6-4z51028474", "slug": "dilo-ki-ram-leela"},
    {"name": "Sa Re Ga Ma Pa", "id": "0-6-4z51079670", "slug": "sa-re-ga-ma-pa-2026"},
    {"name": "Jagadhatri", "id": "0-6-4z5853175", "slug": "jagadhatri"},
    {"name": "Shubh Shagun Shehnaaiyan", "id": "0-6-4z51106676", "slug": "shubh-shagun-shehnaaiyan"},
    {"name": "Super Smart", "id": "0-6-4z51114703", "slug": "super-smart"},
    {"name": "Mom Talks: Maa Ki Baat Maa Ke Jazbaat", "id": "0-6-4z5929613", "slug": "mom-talks-maa-ki-baat-maa-ke-jazbaat"},
    {"name": "Men Will Be Men", "id": "0-6-4z51080627", "slug": "men-will-be-men"},
]
ZEE5_PAGE = "https://www.zee5.com/tv-shows/details/{slug}/{id}"

# ---------------------------------------------------------------
# DANGAL PLAY SHOWS: neeche list me link ya series_id do
# ---------------------------------------------------------------
DANGAL_SHOWS = [
    {"name": "Kaisi Teri Dillagi", "series_id": 1739},
    {"name": "Ishq Junooni", "link": "https://www.dangalplay.com/shows/ishq-junooni/ep-31-60/ishq-junooni-ep-number-31"},
    {"name": "Sohni", "link": "https://www.dangalplay.com/home/sohni-ep-01-digital"},
    {"name": "Rimjhim", "link": "https://www.dangalplay.com/shows/rimjhim/ep-1-30/rimjhim-ep-number-01"},
    {"name": "Mann Atisundar", "link": "https://www.dangalplay.com/shows/mann-atisundar/ep-1-30/mann-atisundar-ep-number-01-1"},
    {"name": "Pati Bhramachari", "link": "https://www.dangalplay.com/shows/pati-bhramachari/ep-1-30-1/pati-bhramachari-ep-number-01"},
    {"name": "Hamari Bhabhi Number 1", "link": "https://www.dangalplay.com/shows/hamari-bhabhi-number-1/ep-1-30/hamari-bhabhi-number-1-ep-number-01"},
    {"name": "Mehak Tere Ishq Ki", "series_id": 1745},
    {"name": "Mann Sundar", "link": "https://www.dangalplay.com/shows/mann-sundar-ep-number-01"},
    {"name": "Saanche Darbar Ki Jai", "series_id": 1744},
]
# Naya show: ya toh {"name": "...", "link": "<us show ke kisi bhi episode ka link>"}
# (bot link se series_id khud nikaal leta hai), ya {"name": "...", "series_id": NUMBER}.

API_BASE = (
    "https://apiv3.sonyliv.com/AGL/4.8/A/ENG/WEB/IN/RJ/TRAY/SEARCH/VOD"
    "?objectSubType=ORIGINALS,TV_SHOWS,SPORTS,MOVIES&filter_contentSubtype=EPISODE"
    "&title={title}&orderBy=originalAirDate&sortOrder=desc"
    "&isUser=true&ab_segment=AB_DetailPage_Disable&kids_safe=false&kids_age_group=noage"
    "&segment_id=AB_DetailPage_Disable&utm_medium=organic&isPageV2=true"
    "&layout=landscape_layout&id=1239_1654&utm_source=google&from=0&to=14"
)
STATE_FILE = "state.json"
IST = timezone(timedelta(hours=5, minutes=30))

NOTIFY_MODE = os.environ.get("NOTIFY_MODE", "air")

# TG_BOT_TOKEN / TG_CHAT_ID chalte hain; purane naam BOT_TOKEN / CHANNEL_ID bhi chalenge
TOKEN = os.environ.get("TG_BOT_TOKEN") or os.environ.get("BOT_TOKEN", "")
CHAT_ID = os.environ.get("TG_CHAT_ID") or os.environ.get("CHANNEL_ID", "")
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Origin": "https://www.sonyliv.com",
    "Referer": "https://www.sonyliv.com/",
}
ZEE5_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-IN,en;q=0.9,hi;q=0.8",
    "Referer": "https://www.google.com/",
    "Upgrade-Insecure-Requests": "1",
}


def norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


# =================================================================
# SONYLIV
# =================================================================
def fetch_episodes(show):
    url = API_BASE.format(title=quote(show["name"], safe=""))
    r = requests.get(url, headers=HEADERS, timeout=30)
    if r.status_code != 200:
        raise RuntimeError(f"API status {r.status_code}: {r.text[:200]}")
    data = r.json()
    if data.get("resultCode") != "OK":
        raise RuntimeError(f"Unexpected response: {json.dumps(data)[:200]}")

    metas = []
    for c in data["resultObj"]["containers"]:
        m = c.get("metadata", {})
        if m.get("contentSubtype") != "EPISODE" or not m.get("episodeNumber"):
            continue
        m["_parents"] = [p.get("parentId") for p in c.get("parents", [])]
        metas.append(m)

    eps = [m for m in metas if show["id"] in m["_parents"]]
    if not eps:
        eps = [m for m in metas if norm(show["name"]) in norm(m.get("title"))]
        if eps:
            print(f"  (fallback title match use hua: {show['name']})")
    eps.sort(key=lambda m: int(m["episodeNumber"]), reverse=True)
    return eps


def avail_time(m):
    if NOTIFY_MODE == "switch":
        iso = (m.get("emfAttributes", {}).get("entitlementSwitchTime") or {}).get("_in")
        if iso:
            return datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return datetime.fromtimestamp(m["originalAirDate"] / 1000, tz=timezone.utc)


def episode_link(show, m):
    title = re.sub(r"['`\u2019]", "", m.get("episodeTitle", "").lower())
    slug = re.sub(r"[^a-z0-9]+", "-", title).strip("-")
    return (
        f"https://www.sonyliv.com/shows/{show['slug']}-{show['id']}/"
        f"{slug}-{m['contentId']}?watch=true"
    )


def build_caption(show, m, link):
    when = avail_time(m).astimezone(IST).strftime("%d %B %Y")
    lines = [
        "<b>#NewEpisode #DMT #SONYLIV #Notification</b>",
        "",
        f"<b>Show Name: {html.escape(show['name'], quote=False)}</b>",
    ]
    season = m.get("season")
    if season not in (None, ""):
        try:
            lines.append(f"<b>Season Number: {int(season):02d}</b>")
        except (TypeError, ValueError):
            lines.append(f"<b>Season Number: {html.escape(str(season), quote=False)}</b>")
    lines += [
        f"<b>Episode Number: {m['episodeNumber']}</b>",
        f"<b>Episode Title: {html.escape(m.get('episodeTitle', ''), quote=False)}</b>",
        f"<b>Release Date: {when}</b>",
        "<b>Language: Hindi</b>",
        "",
        "<b>Show Link:</b>",
        f"<code>{html.escape(link, quote=False)}</code>",
    ]
    return "\n".join(lines)


def get_image(url):
    if not url:
        return None
    try:
        r = requests.get(url, headers=HEADERS, timeout=30)
        if r.status_code == 200 and r.content:
            return r.content
        print("  Poster download failed:", r.status_code)
    except requests.RequestException as e:
        print("  Poster error:", e)
    return None


def get_poster(m):
    emf = m.get("emfAttributes", {})
    return get_image(emf.get("landscape_thumb") or emf.get("thumbnail"))


def send_tg(caption, poster):
    base = f"https://api.telegram.org/bot{TOKEN}"
    if poster:
        r = requests.post(
            f"{base}/sendPhoto",
            data={"chat_id": CHAT_ID, "caption": caption, "parse_mode": "HTML"},
            files={"photo": ("poster.jpg", poster)},
            timeout=60,
        )
    else:
        r = requests.post(
            f"{base}/sendMessage",
            data={"chat_id": CHAT_ID, "text": caption, "parse_mode": "HTML"},
            timeout=60,
        )
    print("  Telegram status:", r.status_code, r.text[:150])
    return r.status_code == 200


def send_telegram(show, m):
    link = episode_link(show, m)
    caption = build_caption(show, m, link)
    return send_tg(caption, get_poster(m))


# =================================================================
# ZEE5 (Bypass Akamai WAF using Chrome Impersonation)
# =================================================================
def fetch_zee5_page_html(url):
    """Akamai WAF ko bypass karke ZEE5 page lata hai."""
    if HAS_CURL_CFFI:
        try:
            r = cffi_requests.get(
                url,
                headers=ZEE5_HEADERS,
                impersonate="chrome120",
                timeout=30,
            )
            if r.status_code == 200:
                return r.text
        except Exception as e:
            print(f"  [curl_cffi error]: {e}")

    r = requests.get(url, headers=ZEE5_HEADERS, timeout=30)
    if r.status_code == 200:
        return r.text
    return ""


def _zee5_season(it):
    ps = it.get("partOfSeason")
    if isinstance(ps, dict) and ps.get("seasonNumber") not in (None, ""):
        return ps["seasonNumber"]
    return it.get("seasonNumber")


def fetch_zee5_episodes(show):
    """Show ke episodes extract karta hai."""
    url = ZEE5_PAGE.format(**show)
    html_text = fetch_zee5_page_html(url)
    if not html_text:
        print("  ZEE5 HTML nahi mil saka (Akamai block ya timeout)")
        return []

    blocks = re.findall(
        r'<script[^>]*type=[\'"]application/ld\+json[\'"][^>]*>(.*?)</script>',
        html_text, re.S,
    )
    eps, seen_ids = [], set()
    for b in blocks:
        try:
            data = json.loads(b)
        except json.JSONDecodeError:
            continue
        items_to_check = data if isinstance(data, list) else [data]
        for d in items_to_check:
            if not isinstance(d, dict):
                continue
            for it in d.get("itemListElement") or []:
                if isinstance(it, dict) and isinstance(it.get("item"), dict):
                    it = it["item"]
                link = (it or {}).get("url") or ""
                m = re.search(r"(0-1-[0-9a-zA-Z_\-]+)", link)
                if not m or m.group(1) in seen_ids:
                    continue
                seen_ids.add(m.group(1))
                eps.append({
                    "id": m.group(1),
                    "title": it.get("name") or "",
                    "url": link,
                    "image": it.get("image") or "",
                    "desc": it.get("description") or "",
                    "number": it.get("episodeNumber"),
                    "season": _zee5_season(it),
                    "date": it.get("uploadDate") or it.get("datePublished") or it.get("dateCreated") or "",
                    "keys": sorted(it.keys()),
                })

    if not eps:
        matches = re.findall(
            r'href=[\'"](/tv-shows/details/[^\'"]*?(0-1-[0-9a-zA-Z_\-]+)[^\'"]*?)[\'"]',
            html_text,
        )
        for link, ep_id in matches:
            if ep_id in seen_ids:
                continue
            seen_ids.add(ep_id)
            full_url = f"https://www.zee5.com{link}"
            eps.append({
                "id": ep_id,
                "title": f"Episode {ep_id}",
                "url": full_url,
                "image": "",
                "desc": "",
                "number": None,
            })

    return eps


def zee5_release_date(e):
    m = re.search(r"([A-Z][a-z]+ \d{1,2}, \d{4})", e.get("title") or "")
    if m:
        try:
            return datetime.strptime(m.group(1), "%B %d, %Y").strftime("%d %B %Y")
        except ValueError:
            pass
    try:
        return datetime.strptime((e.get("date") or "")[:10], "%Y-%m-%d").strftime("%d %B %Y")
    except ValueError:
        return datetime.now(IST).strftime("%d %B %Y")


def zee5_caption(show, e):
    lines = [
        "<b>#NewEpisode #ZEE5 #Notification</b>",
        "",
        f"<b>Show Name: {html.escape(show['name'], quote=False)}</b>",
    ]
    season = e.get("season")
    if season not in (None, ""):
        try:
            lines.append(f"<b>Season Number: {int(season):02d}</b>")
        except (TypeError, ValueError):
            lines.append(f"<b>Season Number: {html.escape(str(season), quote=False)}</b>")
    if e.get("number"):
        lines.append(f"<b>Episode Number: {html.escape(str(e['number']), quote=False)}</b>")
    lines += [
        f"<b>Episode Title: {html.escape(e['title'], quote=False)}</b>",
        f"<b>Release Date: {zee5_release_date(e)}</b>",
        "<b>Language: Hindi</b>",
        "",
        "<b>Show Link:</b>",
        f"<code>{html.escape(e['url'], quote=False)}</code>",
    ]
    return "\n".join(lines)


def zee5_poster(e):
    url = e.get("image") or ""
    if not url:
        return None
    url = url.replace("f_avif", "f_jpg").replace("w_438,h_254", "w_1920,h_1080")
    return get_image(url)


# =================================================================
# DANGAL PLAY (guest token + encrypted episode list)
# =================================================================
DANGAL_SITE = "https://www.dangalplay.com"
DANGAL_API = "https://dangal-api.dangalplay.com/microplay/v1"
DANGAL_IMG = "https://img-enterr10.videostech.cloud/thumb"
DANGAL_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/145.0.0.0 Safari/537.36"
)
DANGAL_KEY = b"89H49I12T20E542N17D4E5A47R184LKL"
DANGAL_IV = b"0543737198408118"
DANGAL_APP_AUTH = "abd07061a3dd9851e3c9dd551e68e2688c5500a5139a561299a4ffbe40584f233f41d2b974b99122998fad15277a03408953d6e36ee6bbe9186b5cfb2a291f230a926bfef04810c774e7de5e94c5bf5f"


def dangal_headers():
    return {
        "Origin": DANGAL_SITE,
        "Referer": DANGAL_SITE + "/",
        "User-Agent": DANGAL_UA,
        "Accept": "application/json, text/plain, */*",
    }


def dangal_decrypt(hex_text):
    dec = Cipher(algorithms.AES(DANGAL_KEY), modes.CBC(DANGAL_IV)).decryptor()
    raw = dec.update(bytes.fromhex(hex_text)) + dec.finalize()
    unpad = _padding.PKCS7(128).unpadder()
    return json.loads(unpad.update(raw) + unpad.finalize())


def dangal_get_token():
    """Bina login ka guest token (roz naya banta hai, bot har run me khud leta hai)."""
    r = requests.post(
        f"{DANGAL_API}/generate/authToken/device/desktop/platform/web",
        json={},
        headers={**dangal_headers(), "Content-Type": "application/json",
                 "authorization": DANGAL_APP_AUTH},
        timeout=30,
    )
    if r.status_code != 200:
        raise RuntimeError(f"Dangal token status {r.status_code}: {r.text[:150]}")
    return r.json()["authToken"]


def dangal_api_get(path, token):
    headers = {
        **dangal_headers(),
        "authtoken": token,
        "country": "IN",
        "language": "EN",
        "state": "Haryana",
        "city": "Gurgaon",
        "profileid": "1",
    }
    r = requests.get(
        f"{DANGAL_API}/{path}/device/desktop/platform/web", headers=headers, timeout=30
    )
    if r.status_code != 200:
        raise RuntimeError(f"Dangal API status {r.status_code}: {r.text[:150]}")
    j = r.json()
    if j.get("code") != 1:
        raise RuntimeError(f"Dangal API code {j.get('code')} for {path}")
    return dangal_decrypt(j["result"])


def dangal_released(ep):
    try:
        t = datetime.strptime(ep["startDate"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=IST)
        return t <= datetime.now(IST)
    except Exception:
        return True


def dangal_newest_season_id(seasons):
    best, best_n = seasons[0]["seasonID"], -1
    for s in seasons:
        nums = [int(x) for x in re.findall(r"\d+", s.get("seasonTitle", ""))]
        if nums and max(nums) > best_n:
            best, best_n = s["seasonID"], max(nums)
    return best


def dangal_latest_episodes(series_id, token):
    """Released episodes, purane se naye order me (last = sabse naya)."""
    seasons = dangal_api_get(
        f"season/list/seriesId/{series_id}/limit/10/offset/0", token
    )["season"]
    if not seasons:
        return []
    season_id = dangal_newest_season_id(seasons)
    base = f"user/content/list/seasonId/{season_id}/limit/10"
    page = dangal_api_get(f"{base}/offset/0", token)
    eps = page.get("content", [])
    total = int(page.get("totalCount") or len(eps))
    if total > len(eps) and len(eps) > 1 and int(eps[0]["id"]) < int(eps[-1]["id"]):
        eps = dangal_api_get(f"{base}/offset/{total - 10}", token).get("content", [])
    eps = [e for e in eps if e.get("contentType") == "video" and dangal_released(e)]
    return sorted(eps, key=lambda e: int(e["id"]))


def dangal_slug_candidates(link):
    parts = [p for p in urlparse(link).path.split("/") if p]
    cands = []
    if parts:
        cands.append(parts[-1])
    if len(parts) >= 2 and parts[0] == "shows":
        cands.append(parts[1])
    return list(dict.fromkeys(cands))


def dangal_series_id(show, state, token):
    """Link se series_id nikalta hai (ek baar nikal gaya toh state me save ho jata hai)."""
    if show.get("series_id"):
        return int(show["series_id"])
    link = show.get("link", "")
    cached = state["dangal_series"].get(link)
    if cached:
        return int(cached)
    errors = []
    for slug in dangal_slug_candidates(link):
        try:
            c = dangal_api_get(
                f"content/detail/slug/{quote(slug, safe='')}", token
            ).get("content") or {}
            sid = c.get("seriesID") or c.get("seriesId")
            if sid:
                state["dangal_series"][link] = int(sid)
                save_state(state)
                return int(sid)
            errors.append(f"{slug}: seriesID nahi mila")
        except Exception as e:
            errors.append(f"{slug}: {e}")
    raise RuntimeError("series_id nahi mila (" + "; ".join(errors) + ")")


def dangal_poster(ep_id):
    for w, h in ((1920, 1080), (1280, 720), (480, 270)):
        try:
            r = requests.get(
                DANGAL_IMG,
                params={"fn": f"5005_{ep_id}_rectangle_16x9", "w": w, "h": h, "platform": "web"},
                headers={"Referer": DANGAL_SITE + "/", "User-Agent": DANGAL_UA},
                timeout=30,
            )
            if (r.status_code == 200 and r.content
                    and r.headers.get("content-type", "").startswith("image")):
                return r.content
            print("  Dangal poster failed:", r.status_code)
        except requests.RequestException as e:
            print("  Dangal poster error:", e)
    return None


def dangal_caption(show, e):
    try:
        when = datetime.strptime(e["startDate"], "%Y-%m-%d %H:%M:%S").strftime("%d %B %Y")
    except Exception:
        when = datetime.now(IST).strftime("%d %B %Y")
    link = f"{DANGAL_SITE}/{e['permalink']}"
    lines = [
        "<b>#NewEpisode #DMT #DANGALPLAY #Notification</b>",
        "",
        f"<b>Show Name: {html.escape(show['name'], quote=False)}</b>",
    ]
    m = re.search(r"EP\s*#?\s*(\d+)", e.get("title", ""), re.I)
    if m:
        lines.append(f"<b>Episode Number: {m.group(1)}</b>")
    lines += [
        f"<b>Episode Title: {html.escape(e.get('title', ''), quote=False)}</b>",
        f"<b>Release Date: {when}</b>",
        "<b>Language: Hindi</b>",
        "",
        "<b>Show Link:</b>",
        f"<code>{html.escape(link, quote=False)}</code>",
    ]
    return "\n".join(lines)


# =================================================================
# STATE
# =================================================================
def load_state():
    try:
        with open(STATE_FILE) as f:
            state = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        state = {}
    if "last_episode" in state:
        tm = str(SHOWS[0]["id"])
        state.setdefault("shows", {})[tm] = {
            "last_episode": state.pop("last_episode"),
            "last_content_id": state.pop("last_content_id", None),
        }
    state.setdefault("shows", {})
    state.setdefault("zee5", {})
    state.setdefault("dangal", {})
    state.setdefault("dangal_series", {})
    state.setdefault("timed", {})
    state.setdefault("hotstar", {})
    state.setdefault("timed_ep", {})
    state.setdefault("hs_sent", {})
    state.setdefault("hs_cache", {})
    state.setdefault("yt_sent", {})
    state.setdefault("yt_channel_ids", {})
    state.setdefault("sunnxt_sent", {})
    return state


def save_state(state):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)


# =================================================================
# PROCESS
# =================================================================
_state_lock = threading.Lock()


def _safe_save(state):
    with _state_lock:
        save_state(state)


def _send_and_pin_alert(issues, state):
    """Send ONE clean warning inside the channel and auto-pin it (silent, no spam)."""
    sig = "|".join(sorted(issues))
    if not issues:
        # Everything healthy again -> unpin old alert if present
        old_id = state.pop("alert_msg_id", None)
        state.pop("alert_sig", None)
        if old_id:
            try:
                requests.post(
                    f"https://api.telegram.org/bot{TOKEN}/unpinChatMessage",
                    data={"chat_id": CHAT_ID, "message_id": old_id},
                    timeout=15,
                )
                print("  [ALERT] Recovered — old pinned alert unpinned")
            except Exception as e:
                print("  [ALERT] unpin err:", e)
        return

    if state.get("alert_sig") == sig:
        return  # Same issue already pinned — don't spam every run

    # Unpin previous alert before pinning updated one
    old_id = state.get("alert_msg_id")
    if old_id:
        try:
            requests.post(
                f"https://api.telegram.org/bot{TOKEN}/unpinChatMessage",
                data={"chat_id": CHAT_ID, "message_id": old_id},
                timeout=15,
            )
        except Exception:
            pass

    when = datetime.now(IST).strftime("%d %B %Y, %I:%M %p IST")
    lines = [
        "<b>⚠️ #StatusAlert #Notification</b>",
        "",
        "<b>Kuch OTT source check fail hua hai:</b>",
    ]
    for item in issues:
        lines.append(f"<b>• {html.escape(item, quote=False)}</b>")
    lines += [
        "",
        f"<b>Time: {when}</b>",
        "<b>(Auto-unpin ho jayega jab normal ho jayega)</b>",
    ]
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{TOKEN}/sendMessage",
            data={
                "chat_id": CHAT_ID,
                "text": "\n".join(lines),
                "parse_mode": "HTML",
                "disable_notification": True,
            },
            timeout=20,
        )
        if r.ok:
            msg_id = (r.json().get("result") or {}).get("message_id")
            state["alert_sig"] = sig
            if msg_id:
                state["alert_msg_id"] = msg_id
                pr = requests.post(
                    f"https://api.telegram.org/bot{TOKEN}/pinChatMessage",
                    data={
                        "chat_id": CHAT_ID,
                        "message_id": msg_id,
                        "disable_notification": True,
                    },
                    timeout=15,
                )
                print("  [ALERT] Sent & pin status:", pr.status_code)
    except Exception as e:
        print("  [ALERT] send/pin err:", e)


def process_show(show, state, now):
    eps = fetch_episodes(show)
    if not eps:
        print(f"  [{show['name']}] Koi episode nahi mila (naam/ID check karo)")
        return False
    live = [m for m in eps if avail_time(m) <= now]
    print(f"  [{show['name']}] Latest on API: {eps[0]['episodeNumber']} | Live: "
          f"{[m['episodeNumber'] for m in live][:3]}")

    with _state_lock:
        rec = state["shows"].get(str(show["id"]), {})
    last = rec.get("last_episode")
    if last is None:
        pending = live[:1]
    else:
        pending = sorted((m for m in live if int(m["episodeNumber"]) > last),
                         key=lambda m: int(m["episodeNumber"]))
    if not pending:
        print(f"  [{show['name']}] Naya kuch nahi")
        return True

    for m in pending:
        if send_telegram(show, m):
            with _state_lock:
                state["shows"][str(show["id"])] = {
                    "last_episode": int(m["episodeNumber"]),
                    "last_content_id": m["contentId"],
                }
                save_state(state)
        else:
            return False
    return True


def process_zee5_show(show, state):
    eps = fetch_zee5_episodes(show)
    if not eps:
        print(f"  [ZEE5] {show['name']}: Koi episode nahi mila")
        return False
    print(f"  [ZEE5] {show['name']}: latest '{eps[0]['title']}' | total: {len(eps)}")

    with _state_lock:
        rec = state["zee5"].get(show["id"])
    if rec is None:
        seen = [e["id"] for e in eps[1:]]
        pending = eps[:1]
    else:
        seen = list(rec.get("seen", []))
        pending = [e for e in reversed(eps) if e["id"] not in seen]

    if not pending:
        print(f"  [ZEE5] {show['name']}: Naya kuch nahi")
        return True

    for e in pending:
        if not e.get("number") or e.get("season") in (None, ""):
            print("  (ZEE5 JSON-LD me season/episode number nahi mila, keys:", e.get("keys"), ")")
        if send_tg(zee5_caption(show, e), zee5_poster(e)):
            seen.append(e["id"])
            with _state_lock:
                state["zee5"][show["id"]] = {"seen": seen[-300:]}
                save_state(state)
        else:
            return False
    return True


def process_dangal_show(show, state, token):
    series_id = dangal_series_id(show, state, token)
    eps = dangal_latest_episodes(series_id, token)
    if not eps:
        print(f"  [DANGAL] {show['name']}: Koi episode nahi mila (series_id {series_id})")
        return False
    show = {**show, "name": show.get("name") or eps[-1].get("seriesTitle") or "Dangal Play Show"}
    print(f"  [DANGAL] {show['name']}: latest {eps[-1]['title']} | released: {len(eps)}")

    key = str(series_id)
    with _state_lock:
        rec = state["dangal"].get(key)
    if rec is None:
        pending = eps[-1:]
    else:
        last = int(rec.get("last_id", 0))
        pending = [e for e in eps if int(e["id"]) > last]

    if not pending:
        print(f"  [DANGAL] {show['name']}: Naya kuch nahi")
        return True

    for e in pending:
        if send_tg(dangal_caption(show, e), dangal_poster(e["id"])):
            with _state_lock:
                state["dangal"][key] = {"last_id": int(e["id"])}
                save_state(state)
        else:
            return False
    return True


def main():
    if not TOKEN or not CHAT_ID:
        print("TG_BOT_TOKEN / TG_CHAT_ID set nahi hain (workflow ke env aur GitHub Secrets ke naam check karo)")
        sys.exit(1)

    state = load_state()
    now = datetime.now(timezone.utc)
    ok = 0
    sony_ok = zee_ok = dang_ok = hs_ok = yt_ok = sn_ok = 0

    # --- JioHotstar FIRST (instant morning 6 AM & prime-time alerts!) ---
    try:
        import hotstar_part
        hotstar_part.init(
            send_tg=send_tg, get_image=get_image, save_state=_safe_save, IST=IST,
            HAS_CURL_CFFI=HAS_CURL_CFFI, cffi_requests=globals().get("cffi_requests"),
        )
        h_ok, hs_ok = hotstar_part.run(state)
        ok += h_ok
    except Exception as e:
        print("== [HOTSTAR] hotstar_part.py chala nahi (baaki OTTs theek chal rahe hain):", repr(e))

    # --- SonyLIV (safe parallel: 6 workers) ---
    print(f"== [SONYLIV] Checking {len(SHOWS)} shows (parallel)...")
    def _run_sony(show):
        try:
            return process_show(show, state, now)
        except Exception as e:
            print(f"  [SONYLIV] {show['name']} ERROR:", e)
            return False
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        for res in ex.map(_run_sony, SHOWS):
            if res:
                ok += 1
                sony_ok += 1

    # --- ZEE5 (gentle parallel: 3 workers to stay fast & safe) ---
    print(f"== [ZEE5] Checking {len(ZEE5_SHOWS)} shows (parallel)...")
    def _run_zee5(show):
        try:
            return process_zee5_show(show, state)
        except Exception as e:
            print(f"  [ZEE5] {show['name']} ERROR:", e)
            return False
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
        for res in ex.map(_run_zee5, ZEE5_SHOWS):
            if res:
                ok += 1
                zee_ok += 1

    # --- Dangal Play (safe parallel: 6 workers) ---
    if DANGAL_SHOWS:
        if not HAS_CRYPTO:
            print("== [DANGAL] 'cryptography' install nahi hai, Dangal skip "
                  "(requirements.txt me 'cryptography' add karo)")
        else:
            dangal_token = None
            try:
                dangal_token = dangal_get_token()
            except Exception as e:
                print("== [DANGAL] token ERROR:", e)
            if dangal_token:
                print(f"== [DANGAL] Checking {len(DANGAL_SHOWS)} shows (parallel)...")
                def _run_dangal(show):
                    try:
                        return process_dangal_show(show, state, dangal_token)
                    except Exception as e:
                        print(f"  [DANGAL] {show['name']} ERROR:", e)
                        return False
                with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
                    for res in ex.map(_run_dangal, DANGAL_SHOWS):
                        if res:
                            ok += 1
                            dang_ok += 1

    # --- YouTube Channels ---
    try:
        import youtube_part
        y_ok, yt_ok = youtube_part.run(state)
        ok += y_ok
    except Exception as e:
        print("== [YOUTUBE] youtube_part.py chala nahi:", repr(e))

    # --- SunNXT Hindi Shows ---
    try:
        import sunnxt_part
        s_ok, sn_ok = sunnxt_part.run(state)
        ok += s_ok
    except Exception as e:
        print("== [SUNNXT] sunnxt_part.py chala nahi:", repr(e))

    # --- Netflix & Amazon Prime Video (Hindi Movies via TMDB) ---
    np_ok = False
    try:
        import netflix_prime_part
        netflix_prime_part.init(send_tg=send_tg, save_state=_safe_save)
        n_ok, np_ok = netflix_prime_part.run(state)
        ok += n_ok
    except Exception as e:
        print("== [NETFLIX/PRIME] netflix_prime_part.py chala nahi:", repr(e))

    # --- Summary ---
    print("=== SUMMARY (kaun kitna theek chala) ===")
    print(f"SonyLIV : {sony_ok}/{len(SHOWS)} shows")
    print(f"ZEE5    : {zee_ok}/{len(ZEE5_SHOWS)} shows")
    print(f"Dangal  : {dang_ok}/{len(DANGAL_SHOWS)} shows")
    print(f"Hotstar : {'theek chala' if hs_ok else 'NAHI chala / block'}")
    print(f"YouTube : {'theek chala' if yt_ok else 'NAHI chala / koi video nahi'}")
    print(f"SunNXT  : {'theek chala' if sn_ok else 'NAHI chala / koi episode nahi'}")
    print(f"NF/Prime: {'theek chala' if np_ok else 'NAHI chala / skip'}")

    # --- Auto Pinned Channel Status Alert (no personal DM, no spam) ---
    issues = []
    if SHOWS and sony_ok == 0:
        issues.append("SonyLIV down / blocked")
    if ZEE5_SHOWS and zee_ok == 0:
        issues.append("ZEE5 down / Akamai block")
    if DANGAL_SHOWS and HAS_CRYPTO and dang_ok == 0:
        issues.append("Dangal Play down / token error")
    if not hs_ok:
        issues.append("JioHotstar blocked / timeout")
    _send_and_pin_alert(issues, state)

    _safe_save(state)
    if ok == 0:
        print("Koi bhi show kaam nahi kiya")
        sys.exit(1)


if __name__ == "__main__":
    main()
