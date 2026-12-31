"""
netflix_prime_part.py  –  Netflix & Amazon Prime Video Hindi Movies Notifier (v2)
=================================================================================
Fixes in v2:
  - Uses flatrate monetization + 90-day lookback so theatrical Hindi movies
    that arrive later on Netflix/Prime Video are caught cleanly.
  - Per-platform first-run tracking (so Prime Video isn't skipped just because
    Netflix already sent a movie).
  - Bumped MAX_INITIAL = 2, MAX_PER_RUN = 3.
"""

import os
import re
import html
import struct
import datetime
import requests
from urllib.parse import quote, urlparse

BOT_TOKEN    = os.environ.get("TG_BOT_TOKEN") or os.environ.get("BOT_TOKEN", "")
CHANNEL_ID   = os.environ.get("TG_CHAT_ID")   or os.environ.get("CHANNEL_ID", "")
TMDB_API_KEY = os.environ.get("TMDB_API_KEY", "").strip()

WATCHMODE_API_KEY = os.environ.get("WATCHMODE_API_KEY", "").strip()

IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
TMDB_BASE = "https://api.themoviedb.org/3"
IMG_BASE  = "https://image.tmdb.org/t/p/original"

PROVIDERS = [
    {"key": "netflix", "name": "Netflix",            "provider_id": "8",   "tag": "#NETFLIX"},
    {"key": "prime",   "name": "Amazon Prime Video", "provider_id": "119", "tag": "#PRIMEVIDEO"},
]

# Netflix / Prime ke shows. Naya show = ek nayi line.
# "name" TMDB jaisa hi English naam, "platform" = "netflix" ya "prime"
TV_SHOWS = [
    {"name": "Beast Games", "platform": "prime",
     "link": "https://www.primevideo.com/detail/0P3CYGEBRJPVPXCBTT883N9SV8",
     "lang": "English",
     "prime_page": True,    # Direct Prime Video page first, TMDB safety fallback
     "resend": "2"},        # sends latest 1 episode once on next run; bump to resend again
    {"name": "The Great Indian Kapil Show", "platform": "netflix",
     "link": "https://www.netflix.com/in/title/81737430",
     "lang": "Hindi",
     "time": "20:00",  # IST: is se pehle message nahi jayega
     "netflix_page": True,     # Direct check / TMDB Full-HD + MetaHub backup
     "send_hero": False,       # OFF permanently to stop Hero Banner spam
     "send_all_latest": True,  # Sends ALL episodes of the latest season once when resend changes
     "resend": "12"},          # latest season dobara bhejna ho toh number badhao
    {"name": "India's Got Latent", "platform": "netflix",
     "link": "https://www.netflix.com/in/title/82988663",
     "lang": "Hindi",
     "netflix_page": True,
     "send_all_latest": True,  # Sends ALL episodes of the latest season once when resend changes
     "resend": "2"},
    # No "from" -> sends 1 latest episode of previous season once, then auto-catches new season!
    {"name": "Lock Upp", "platform": "netflix", "lang": "Hindi", "only_hi": True},
    {"name": "Alliance", "platform": "prime", "lang": "Hindi", "only_hi": True},
]

LOOKBACK_DAYS = 90
MAX_INITIAL   = 2   # On very first run per platform, send latest 2 movies
MAX_PER_RUN   = 3   # Avoid spam on any single run
MAX_SEEN      = 250

_send_tg_cb    = None
_save_state_cb = None


def init(**kwargs):
    global _send_tg_cb, _save_state_cb
    _send_tg_cb    = kwargs.get("send_tg")
    _save_state_cb = kwargs.get("save_state")


def _log(msg):
    print(msg, flush=True)


def _ist_now():
    return datetime.datetime.now(IST)


def _format_runtime(minutes):
    if not minutes or not isinstance(minutes, (int, float)) or minutes <= 0:
        return ""
    mins = int(round(minutes))
    h, m = divmod(mins, 60)
    if h and m:
        return f"{h} hr {m} min"
    if h:
        return f"{h} hr"
    return f"{m} min"


def _format_date(date_str):
    if not date_str:
        return _ist_now().strftime("%d %B %Y")
    try:
        return datetime.datetime.strptime(date_str[:10], "%Y-%m-%d").strftime("%d %B %Y")
    except ValueError:
        return date_str


def _fetch_image(url):
    if not url:
        return None
    try:
        r = requests.get(url, timeout=20)
        if r.status_code == 200 and len(r.content) > 2000:
            # Telegram photo limit 10 MB: badi file ho toh w1280 lo
            if len(r.content) > 10_000_000 and "/original/" in url:
                return _fetch_image(url.replace("/original/", "/w1280/"))
            return r.content
    except Exception as e:
        _log(f"  [NP] img err: {e}")
    return None


def _send(caption, img_bytes):
    if _send_tg_cb:
        return _send_tg_cb(caption, img_bytes)
    if not BOT_TOKEN or not CHANNEL_ID:
        return False
    base = f"https://api.telegram.org/bot{BOT_TOKEN}"
    try:
        if img_bytes:
            r = requests.post(
                f"{base}/sendPhoto",
                data={"chat_id": CHANNEL_ID, "caption": caption, "parse_mode": "HTML"},
                files={"photo": ("poster.jpg", img_bytes, "image/jpeg")},
                timeout=60,
            )
        else:
            r = requests.post(
                f"{base}/sendMessage",
                data={"chat_id": CHANNEL_ID, "text": caption, "parse_mode": "HTML"},
                timeout=30,
            )
        return r.ok
    except Exception as e:
        _log(f"  [NP] TG err: {e}")
        return False


def _tmdb_discover_movies(provider_id, today_ist):
    date_gte = (today_ist - datetime.timedelta(days=LOOKBACK_DAYS)).isoformat()
    date_lte = today_ist.isoformat()
    params = {
        "api_key":                     TMDB_API_KEY,
        "watch_region":                "IN",
        "with_watch_providers":        provider_id,
        "with_watch_monetization_types": "flatrate",
        "with_original_language":      "hi",
        "sort_by":                     "primary_release_date.desc",
        "primary_release_date.gte":    date_gte,
        "primary_release_date.lte":    date_lte,
        "page":                        1,
    }
    r = requests.get(f"{TMDB_BASE}/discover/movie", params=params, timeout=20)
    r.raise_for_status()
    return r.json().get("results") or []


def _tmdb_movie_details(movie_id):
    try:
        r = requests.get(
            f"{TMDB_BASE}/movie/{movie_id}",
            params={"api_key": TMDB_API_KEY},
            timeout=15,
        )
        if r.status_code == 200:
            return r.json()
    except Exception as e:
        _log(f"  [NP] details err ({movie_id}): {e}")
    return {}


def _title_poster(kind, tmdb_id):
    """Naam likha hua asli poster: pehle Hindi, phir English. kind = "movie" ya "tv"."""
    try:
        r = requests.get(f"{TMDB_BASE}/{kind}/{tmdb_id}/images",
                         params={"api_key": TMDB_API_KEY, "include_image_language": "hi,en"},
                         timeout=15)
        posters = r.json().get("posters") or []
    except Exception as e:
        _log(f"  [NP] poster list err: {type(e).__name__}")
        return None
    rank = {"hi": 2, "en": 1}
    posters = [p for p in posters if p.get("iso_639_1") in rank]
    if not posters:
        return None
    best = max(posters, key=lambda p: (rank[p["iso_639_1"]],
                                       p.get("vote_average", 0), p.get("width", 0)))
    return best["file_path"]


def _netflix_in(url):
    """Kisi bhi Netflix title link ko /in/title/<id> format me badlo."""
    m = re.search(r"netflix\.com/(?:[a-z-]+/)?title/(\d+)", url)
    return f"https://www.netflix.com/in/title/{m.group(1)}" if m else url


def _wikidata_netflix_id(kind, tmdb_id):
    """Free, bina key: TMDB -> Wikidata -> Netflix ID (P1874)."""
    try:
        qid = _tmdb_get(f"/{kind}/{tmdb_id}/external_ids").get("wikidata_id")
        if not qid:
            return None
        r = requests.get(f"https://www.wikidata.org/wiki/Special:EntityData/{qid}.json",
                         headers={"User-Agent": "ott-notify-bot/1.0"}, timeout=15)
        claims = r.json()["entities"][qid]["claims"]
        return claims["P1874"][0]["mainsnak"]["datavalue"]["value"]
    except Exception:
        return None


def _watch_link(prov, kind, tmdb_id, title):
    """Netflix / Prime ka link. Watchmode se seedha page; na mile toh us app ka search link."""
    if WATCHMODE_API_KEY:
        try:
            r = requests.get(
                f"https://api.watchmode.com/v1/title/{kind}-{tmdb_id}/sources/",
                params={"apiKey": WATCHMODE_API_KEY, "regions": "IN"}, timeout=15)
            want = "netflix" if prov["key"] == "netflix" else "prime"
            for src in r.json():
                url = src.get("web_url") or ""
                if (src.get("region") == "IN" and want in src.get("name", "").lower()
                        and url.startswith("http")):
                    return _netflix_in(url) if want == "netflix" else url
        except Exception as e:
            _log(f"  [NP] watchmode err: {type(e).__name__}")
    q = quote(title)
    if prov["key"] == "netflix":
        nid = _wikidata_netflix_id(kind, tmdb_id)
        if nid:
            return f"https://www.netflix.com/in/title/{nid}"
        return f"https://www.netflix.com/search?q={q}"
    return f"https://www.primevideo.com/search?phrase={q}"


def _build_caption(prov, movie, details):
    title   = details.get("title") or movie.get("title") or "Movie"
    rdate   = _format_date(details.get("release_date") or movie.get("release_date"))
    runtime = _format_runtime(details.get("runtime"))
    mid     = movie["id"]
    link    = _watch_link(prov, "movie", mid, title)

    lines = [
        f"<b>#NewMovie #DMT {prov['tag']} #Notification</b>",
        "",
        f"<b>Movie Name: {html.escape(title, quote=False)}</b>",
        f"<b>Platform: {html.escape(prov['name'], quote=False)}</b>",
        f"<b>Release Date: {html.escape(rdate, quote=False)}</b>",
    ]
    if runtime:
        lines.append(f"<b>Duration: {html.escape(runtime, quote=False)}</b>")
    lines += [
        "<b>Language: Hindi</b>",
        "",
        "<b>Movie Link:</b>",
        f"<code>{html.escape(link, quote=False)}</code>",
    ]
    return "\n".join(lines)


def _tmdb_get(path, **params):
    r = requests.get(f"{TMDB_BASE}{path}",
                     params={"api_key": TMDB_API_KEY, **params}, timeout=20)
    r.raise_for_status()
    return r.json()


def _image_size(data):
    """Pure-Python (width, height) reader for PNG / JPEG / WebP. Returns (None, None) if unknown."""
    if not data or len(data) < 24:
        return None, None
    # PNG
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        w, h = struct.unpack(">II", data[16:24])
        return w, h
    # JPEG
    if data[:2] == b"\xff\xd8":
        i = 2
        n = len(data)
        while i + 9 < n:
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3):
                h, w = struct.unpack(">HH", data[i + 5:i + 9])
                return w, h
            if marker in (0xD8, 0xD9, 0x01) or (0xD0 <= marker <= 0xD7):
                i += 2
                continue
            if i + 4 > n:
                break
            seg_len = struct.unpack(">H", data[i + 2:i + 4])[0]
            if seg_len < 2:
                break
            i += 2 + seg_len
        return None, None
    # WebP
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP" and len(data) >= 30:
        chunk = data[12:16]
        if chunk == b"VP8X" and len(data) >= 30:
            w = 1 + int.from_bytes(data[24:27], "little")
            h = 1 + int.from_bytes(data[27:30], "little")
            return w, h
        if chunk == b"VP8 " and len(data) >= 30:
            w, h = struct.unpack("<HH", data[26:30])
            return w & 0x3FFF, h & 0x3FFF
        if chunk == b"VP8L" and len(data) >= 25:
            b0, b1, b2, b3 = data[21:25]
            w = 1 + (((b1 & 0x3F) << 8) | b0)
            h = 1 + (((b3 & 0x0F) << 10) | (b2 << 2) | ((b1 & 0xC0) >> 6))
            return w, h
    return None, None


def _is_clean_16x9(img_bytes, min_w=300):
    """True only if image is landscape (~16:9), never portrait/square/tiny icon."""
    w, h = _image_size(img_bytes)
    if not w or not h:
        return True  # unknown format -> don't blindly drop
    ratio = w / h
    return w >= min_w and 1.35 <= ratio <= 2.2


def _pick_best_netflix_img(chunk):
    """Pick the highest-res clean episode still URL from a Netflix episode HTML snippet."""
    # Prefer srcset highest-width entry over small default src
    best_url, best_w = None, 0
    for srcset in re.findall(r'srcset=["\']([^"\']+)["\']', chunk, re.I):
        for part in srcset.split(","):
            tokens = part.strip().split()
            if not tokens:
                continue
            u = html.unescape(tokens[0])
            if "nflxso.net/" not in u or any(x in u.lower() for x in ("logo", "avatar", "blur", "icon")):
                continue
            wm = re.search(r"(\d+)w", tokens[1]) if len(tokens) > 1 else None
            w = int(wm.group(1)) if wm else 0
            if w >= best_w:
                best_url, best_w = u, w
    if best_url:
        return best_url

    imgs = re.findall(r'<img[^>]+src=["\'](https://[^"\']+nflxso\.net/[^"\']+)', chunk, re.I)
    clean = [
        html.unescape(u) for u in imgs
        if not any(x in u.lower() for x in ("logo", "avatar", "blur", "icon"))
    ]
    return clean[-1] if clean else (html.unescape(imgs[-1]) if imgs else None)


def _fetch_netflix_html(link):
    """Fetch Netflix public title page; uses curl_cffi Chrome impersonation if available."""
    hdrs = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
        "Accept-Language": "en-IN,en;q=0.9",
    }
    try:
        from curl_cffi import requests as cffi_requests
        r = cffi_requests.get(link, headers=hdrs, impersonate="chrome120", timeout=25)
        if r.status_code == 200 and len(r.text) > 5000:
            return r.text, r.status_code
    except Exception:
        pass
    r = requests.get(link, timeout=25, headers=hdrs)
    return r.text, r.status_code


def _decode_nf_text(text):
    """Unescape \\xHH, \\uXXXX, and escaped quotes inside Netflix reactContext JS."""
    def _hx(m):
        try:
            return chr(int(m.group(1), 16))
        except Exception:
            return m.group(0)
    out = re.sub(r"\\x([0-9a-fA-F]{2})", _hx, text)
    out = out.replace(r"\/", "/").replace(r"\u002F", "/").replace(r"\u002f", "/")
    out = out.replace(r"\u0026", "&").replace(r"\u0027", "'").replace(r"\u0022", '"')
    out = out.replace(r'\"', '"')
    return out


def _netflix_latest_from_ld(page):
    """Strategy 0: parse official Netflix <script type='application/ld+json'> TVSeries."""
    import json
    best = None
    for raw in re.findall(r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', page, re.S | re.I):
        try:
            data = json.loads(raw.strip())
        except Exception:
            continue
        objs = data if isinstance(data, list) else [data]
        for obj in objs:
            if not isinstance(obj, dict):
                continue
            seasons = obj.get("containsSeason") or []
            if isinstance(seasons, dict):
                seasons = [seasons]
            for s in seasons:
                if not isinstance(s, dict):
                    continue
                s_no = int(s.get("seasonNumber") or 1)
                eps = s.get("episode") or []
                if isinstance(eps, dict):
                    eps = [eps]
                for ep in eps:
                    if not isinstance(ep, dict):
                        continue
                    e_no = int(ep.get("episodeNumber") or 0)
                    title = str(ep.get("name") or "").strip()
                    img = ep.get("image") or ep.get("thumbnailUrl") or ep.get("thumbnailURL") or ""
                    if isinstance(img, dict):
                        img = img.get("url") or img.get("contentUrl") or ""
                    if isinstance(img, list) and img:
                        img = img[0]
                    if e_no and title and isinstance(img, str) and "nflxso.net" in img:
                        cand = (s_no, e_no, html.unescape(title), img)
                        if best is None or (cand[0], cand[1]) > (best[0], best[1]):
                            best = cand
    if best:
        return {"season": best[0], "episode_number": best[1], "name": best[2], "image": best[3]}
    return None


def _enclosing_json_obj(text, pos, max_span=6000):
    """Return the smallest balanced {...} substring enclosing text[pos]."""
    n = len(text)
    depth = 0
    left = -1
    for i in range(pos, max(-1, pos - max_span), -1):
        ch = text[i]
        if ch == "}":
            depth += 1
        elif ch == "{":
            if depth == 0:
                left = i
                break
            depth -= 1
    if left < 0:
        return None
    depth = 0
    for j in range(left, min(n, left + max_span * 2)):
        ch = text[j]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[left:j + 1]
    return None


def _netflix_latest_from_json(page):
    """Strategy 1: decode entire reactContext first, then parse each episode's OWN balanced JSON object."""
    dec = _decode_nf_text(page)
    seasons_found = [
        int(x) for grp in re.findall(
            r'"seasonNumber"\s*:\s*(\d{1,2})|"season"\s*:\s*(\d{1,2})\b|Season\s+(\d{1,2})\b',
            dec,
        ) for x in grp if x
    ]
    default_season = max(seasons_found) if seasons_found else 1
    best = None  # (season, ep_no, title, img_url, clean_urls)

    markers = list(re.finditer(r'"(?:episodeNumber|seq|episodeNum|episode_number)"\s*:\s*(\d{1,3})\b', dec))
    for i, m in enumerate(markers):
        ep_no = int(m.group(1))
        if ep_no <= 0 or ep_no > 200:
            continue
        # Extract THIS episode's exact balanced {...} JSON object — handles title BEFORE or AFTER seq,
        # nested stills/artwork, and NEVER leaks into Ep 13!
        win = _enclosing_json_obj(dec, m.start())
        if not win:
            next_start = markers[i + 1].start() if i + 1 < len(markers) else len(dec)
            win = dec[m.start():min(next_start, m.end() + 2500)]

        tm = (
            re.search(r'"title"\s*:\s*"([^"]{2,200})"', win)
            or re.search(r'"name"\s*:\s*"([^"]{2,200})"', win)
        )
        if not tm:
            continue
        title = html.unescape(tm.group(1)).strip()
        if not title or title.lower().startswith(("season ", "trailer", "teaser", "netflix", "the great indian kapil")):
            continue

        urls = re.findall(r'https://[^"\'\s\\<>]+nflxso\.net/[^"\'\s\\<>]+', win)
        clean_urls = list(dict.fromkeys(
            u for u in urls
            if not any(bad in u.lower() for bad in ("logo", "avatar", "icon", "boxshot", "blur", "rating", "titlelogo"))
        ))
        if not clean_urls:
            continue

        def _url_score(u):
            wm = re.search(r"[/_](\d{3,4})[x_/]", u)
            score = int(wm.group(1)) if wm else 500
            if any(b in u.lower() for b in ("small", "thumb", "320", "240", "low")):
                score -= 1000
            if any(g in u.lower() for g in ("1920", "1280", "960", "large", "hd")):
                score += 500
            return score
        clean_urls.sort(key=_url_score, reverse=True)
        img_url = clean_urls[0]

        sm = re.search(r'"(?:seasonNumber|season)"\s*:\s*(\d{1,2})\b', win)
        s_no = int(sm.group(1)) if sm else default_season

        cand = (s_no, ep_no, title, img_url, clean_urls)
        if best is None or (cand[0], cand[1]) > (best[0], best[1]):
            best = cand

    if best:
        return {"season": best[0], "episode_number": best[1], "name": best[2], "image": best[3], "images": best[4]}
    return None


def _netflix_latest_from_dom(page):
    """Strategy 2: parse official episode cards from Netflix rendered HTML DOM."""
    seasons = [int(x) for x in re.findall(r"Season\s+(\d{1,2})\b", page)]
    season_no = max(seasons) if seasons else 1
    patterns = [
        r'data-uia="episode-title"[^>]*>\s*(?:(\d{1,3})\.\s*)?([^<>]{3,200}?)\s*<',
        r">\s*(\d{1,3})\.\s+([^<>]{3,200}?)\s*<",
        r">\s*Episode\s+(\d{1,3})\s*[:\-–]\s*([^<>]{3,200}?)\s*<",
    ]
    best = None
    for pat in patterns:
        matches = list(re.finditer(pat, page, re.I))
        for idx, m in enumerate(matches, 1):
            num = int(m.group(1)) if m.group(1) else idx
            title = html.unescape(m.group(2)).strip()
            if not title or len(title) < 2:
                continue
            chunk = page[max(0, m.start() - 6000):m.start() + 1000]
            img_url = _pick_best_netflix_img(chunk)
            if not img_url:
                continue
            if best is None or num > best[0]:
                best = (num, title, img_url)
        if best:
            break
    if best:
        return {"season": season_no, "episode_number": best[0], "name": best[1], "image": best[2]}
    return None


def _netflix_latest(link):
    """DIRECT Netflix public title page se latest episode: season, number, title, official still (NO TMDB)."""
    try:
        page, code = _fetch_netflix_html(link)
        _log(f"  [TV] Netflix fetch HTTP {code}, len={len(page)}")
        if code != 200 or len(page) < 2000:
            return None

        ep = _netflix_latest_from_ld(page)
        src = "LD-JSON"
        if not ep:
            ep = _netflix_latest_from_json(page)
            src = "JSON"
        if not ep:
            ep = _netflix_latest_from_dom(page)
            src = "DOM"

        if not ep:
            dec = _decode_nf_text(page)
            mk = list(re.finditer(r'"(?:episodeNumber|seq|episodeNum|episode_number)"\s*:\s*\d{1,3}\b', dec))
            if mk:
                hi = max(mk, key=lambda x: int(re.search(r"\d+", x.group(0)).group(0)))
                snip = dec[max(0, hi.start() - 160):hi.end() + 260].replace("\n", " ")
            else:
                em = re.search(r'episode["\']?\s*[:=>]', dec, re.I)
                esnip = dec[max(0, em.start() - 80):em.end() + 180].replace("\n", " ") if em else "none"
                alts = re.findall(r'<img[^>]+alt=["\']([^"\']{3,100})["\']', page)[:6]
                imgs = re.findall(r'https://[^"\'\s\\<>]+nflxso\.net/[^"\'\s\\<>]+', dec)[:4]
                snip = f"ep_ctx={esnip} | alts={alts} | imgs={imgs}"
            _log(f"  [TV] Netflix parse miss (markers={len(mk)} snip={snip})")
            return None

        _log(f"  [TV] Netflix [{src}] matched S{ep['season']:02d}E{ep['episode_number']:02d} '{ep['name']}' img={'YES' if ep['image'] else 'NO'}")
        return ep
    except Exception as e:
        _log(f"  [TV] Netflix page err: {type(e).__name__}: {e}")
        return None


def _upgrade_netflix_url_candidates(url):
    """Try crisp 1280x720 / 1920x1080 variants of a small Netflix CDN image URL."""
    cands = [url]
    # Replace explicit WxH path/query segments (e.g. 342x192, 480x270, 640x360)
    if re.search(r"\b\d{3}x\d{3}\b", url):
        cands.append(re.sub(r"\b\d{3}x\d{3}\b", "1920x1080", url))
        cands.append(re.sub(r"\b\d{3}x\d{3}\b", "1280x720", url))
    # Replace query width/height params (e.g. ?w=342&h=192)
    if re.search(r"[?&]w=\d{2,4}\b", url):
        u1 = re.sub(r"([?&])w=\d{2,4}\b", r"\1w=1280", url)
        u1 = re.sub(r"([?&])h=\d{2,4}\b", r"\1h=720", u1)
        cands.append(u1)
    # Remove trailing resize query if CDN serves full-res without it
    if "?" in url and any(k in url for k in ("w=", "h=", "width=", "height=")):
        cands.append(url.split("?")[0])
    return list(dict.fromkeys(cands))


def _tmdb_exact_episode_still(show_name, season_no, ep_no):
    """Optional HD-only upgrade: fetch /original/ still_path for the EXACT same (season, ep_no)."""
    if not TMDB_API_KEY:
        return None
    try:
        results = _tmdb_get("/search/tv", query=show_name).get("results") or []
        want = show_name.lower()
        found = [x for x in results if x.get("name", "").lower() == want]
        if not found:
            return None
        match = max(found, key=lambda x: (x.get("original_language") == "hi", x.get("first_air_date") or ""))
        ep_data = _tmdb_get(f"/tv/{match['id']}/season/{season_no}/episode/{ep_no}")
        still_path = ep_data.get("still_path")
        if still_path:
            return _fetch_image(f"{IMG_BASE}{still_path}")
    except Exception:
        pass
    return None


def _tmdb_latest_episode_with_still(show_name, min_seen=None):
    """Fetch the latest episode + official /original/ still_path (NEVER main show backdrop!)."""
    if not TMDB_API_KEY:
        return None
    try:
        results = _tmdb_get("/search/tv", query=show_name).get("results") or []
        want = show_name.lower()
        found = [x for x in results if x.get("name", "").lower() == want]
        if not found:
            return None
        match = max(found, key=lambda x: (x.get("original_language") == "hi", x.get("first_air_date") or ""))
        info = _tmdb_get(f"/tv/{match['id']}")
        last = info.get("last_episode_to_air")
        if not last:
            return None
        season = last["season_number"]
        ep_no = last["episode_number"]
        if min_seen and [season, ep_no] < min_seen:
            _log(f"  [TV] {show_name}: TMDB latest S{season:02d}E{ep_no:02d} < seen {min_seen}, skipping")
            return None
        ep_data = _tmdb_get(f"/tv/{match['id']}/season/{season}/episode/{ep_no}")
        still_path = ep_data.get("still_path")
        return {
            "season": season,
            "episode_number": ep_no,
            "name": ep_data.get("name") or last.get("name") or f"Episode {ep_no}",
            "air_date": ep_data.get("air_date") or last.get("air_date") or _ist_now().date().isoformat(),
            "image": f"{IMG_BASE}{still_path}" if still_path else None,
            "images": [f"{IMG_BASE}{still_path}"] if still_path else [],
            "source": "tmdb-hd",
        }
    except Exception as e:
        _log(f"  [TV] {show_name}: TMDB HD fallback err: {type(e).__name__}")
        return None


def _netflix_episodes_playwright(link):
    """Render official Netflix title page in headless Chromium and return ALL rendered episodes of latest season."""
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        _log("  [TV] Playwright install nahi hai — SSR fallback try kar raha hai")
        return []

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(
                locale="en-IN",
                viewport={"width": 1366, "height": 900},
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/126.0.0.0 Safari/537.36"
                ),
            )
            page = context.new_page()
            page.goto(link, wait_until="domcontentloaded", timeout=35000)
            try:
                page.wait_for_load_state("networkidle", timeout=12000)
            except Exception:
                pass
            page.wait_for_timeout(2000)

            # Dismiss cookie/banner overlays or click "Episodes" tab if present
            for sel in [
                'button:has-text("Accept")',
                'button:has-text("Reject")',
                'button:has-text("Episodes")',
                'a:has-text("Episodes")',
            ]:
                try:
                    loc = page.locator(sel).first
                    if loc.is_visible(timeout=800):
                        loc.click(timeout=1500)
                        page.wait_for_timeout(1200)
                except Exception:
                    pass

            # Scroll down gently so lazy-loaded episode thumbnails populate
            for _ in range(7):
                page.mouse.wheel(0, 900)
                page.wait_for_timeout(700)

            result = page.evaluate("""() => {
                const bodyText = document.body ? document.body.innerText : "";
                const seasonNums = [...bodyText.matchAll(/Season\\s+(\\d{1,2})/gi)].map(m => parseInt(m[1], 10));
                const season = seasonNums.length ? Math.max(...seasonNums) : 1;

                function bestImg(el) {
                    const imgs = [...el.querySelectorAll('img')];
                    let best = "";
                    let bestScore = -1;
                    for (const img of imgs) {
                        const srcset = img.getAttribute('srcset') || "";
                        if (srcset) {
                            for (const part of srcset.split(',')) {
                                const toks = part.trim().split(/\\s+/);
                                const u = toks[0] || "";
                                if (!u.includes('nflxso.net/')) continue;
                                if (/logo|avatar|icon|rating/i.test(u)) continue;
                                const wm = (toks[1] || "").match(/(\\d+)w/);
                                const w = wm ? parseInt(wm[1], 10) : 0;
                                if (w >= bestScore) { bestScore = w; best = u; }
                            }
                        }
                        const src = img.currentSrc || img.getAttribute('src') || "";
                        if (src.includes('nflxso.net/') && !/logo|avatar|icon|rating/i.test(src)) {
                            const w = img.naturalWidth || img.width || 0;
                            if (w >= bestScore) { bestScore = w; best = src; }
                        }
                    }
                    return best;
                }

                const out = [];
                const seen = new Set();

                // Method A: match standard episode containers
                const cards = [...document.querySelectorAll(
                    '[data-uia*="episode"], .titleCardList--container, .episode-item, li, article'
                )];
                for (const card of cards) {
                    const txt = (card.innerText || "").trim();
                    if (!txt || txt.length > 1500) continue;
                    const lines = txt.split(/\\n+/).map(s => s.trim()).filter(Boolean);
                    let epNo = 0, title = "";
                    for (const ln of lines) {
                        let m = ln.match(/^(\\d{1,3})\\.\\s*(.{2,180})$/);
                        if (m) { epNo = parseInt(m[1], 10); title = m[2].trim(); break; }
                        m = ln.match(/^Episode\\s+(\\d{1,3})(?:\\s*[:\\-–]\\s*(.{2,180}))?$/i);
                        if (m) { epNo = parseInt(m[1], 10); title = (m[2] || "").trim(); break; }
                    }
                    if (!epNo || !title || seen.has(epNo)) continue;
                    const img = bestImg(card);
                    if (!img) continue;
                    seen.add(epNo);
                    out.push({ season, episode_number: epNo, name: title, image: img });
                }

                // Method B: walk upward from every nflxso.net <img> to find numbered episode cards
                if (!out.length) {
                    const allImgs = [...document.querySelectorAll('img')];
                    for (const img of allImgs) {
                        const src = img.currentSrc || img.getAttribute('src') || "";
                        if (!src.includes('nflxso.net/') || /logo|avatar|icon|rating/i.test(src)) continue;
                        let p = img.parentElement;
                        for (let d = 0; d < 5 && p; d++) {
                            const t = (p.innerText || "").trim();
                            if (t && t.length < 1200) {
                                const m = t.match(/(?:^|\\n)(\\d{1,3})\\s*\\.\\s*([^\\n]{2,180})/);
                                if (m) {
                                    const epNo = parseInt(m[1], 10);
                                    if (epNo > 0 && epNo < 200 && !seen.has(epNo)) {
                                        seen.add(epNo);
                                        out.push({ season, episode_number: epNo, name: m[2].trim(), image: src });
                                    }
                                    break;
                                }
                            }
                            p = p.parentElement;
                        }
                    }
                }

                const uias = [...new Set([...document.querySelectorAll('[data-uia]')].map(e => e.getAttribute('data-uia')))].slice(0, 20);
                const sampleImgs = [...document.querySelectorAll('img')]
                    .map(i => i.currentSrc || i.getAttribute('src') || '')
                    .filter(u => u.includes('nflxso.net/'))
                    .slice(0, 6);
                return {
                    eps: out,
                    diag: {
                        url: location.href,
                        title: document.title,
                        img_cnt: sampleImgs.length,
                        uias,
                        text: bodyText.replace(/\\s+/g, ' ').slice(0, 320),
                    },
                };
            }""")
            rendered_html = page.content()
            browser.close()

        data = (result or {}).get("eps") or []
        if data:
            eps = sorted(data, key=lambda x: (x["season"], x["episode_number"]))
            _log(f"  [TV] Playwright extracted {len(eps)} OFFICIAL Netflix episode(s) (latest: S{eps[-1]['season']:02d}E{eps[-1]['episode_number']:02d})")
            return eps

        # Fallback: parse rendered DOM HTML through LD-JSON / reactContext / DOM parsers
        ep_fallback = _netflix_latest_from_ld(rendered_html) or _netflix_latest_from_json(rendered_html) or _netflix_latest_from_dom(rendered_html)
        if ep_fallback:
            _log(f"  [TV] Playwright rendered HTML fallback matched S{ep_fallback['season']:02d}E{ep_fallback['episode_number']:02d}")
            return [ep_fallback]

        diag = (result or {}).get("diag") or {}
        _log(f"  [TV] Playwright 0 cards | url={diag.get('url')} | title={diag.get('title')} | imgs={diag.get('img_cnt')} | uias={diag.get('uias')} | text={diag.get('text')}")
        return []
    except Exception as e:
        _log(f"  [TV] Playwright err: {type(e).__name__}: {e}")
        return []


def _pick_best_netflix_photo(name, ep):
    """Download the official Netflix episode still (highest-res clean 16:9 variant)."""
    raw_candidates = ep.get("images") or ([ep["image"]] if ep.get("image") else [])
    candidates = []
    for u in raw_candidates[:5]:
        candidates.extend(_upgrade_netflix_url_candidates(u))
    candidates = list(dict.fromkeys(candidates))

    photo_bytes, best_area, best_wh, best_url = None, 0, (None, None), ""
    for url_cand in candidates[:8]:
        b = _fetch_image(url_cand)
        if not b:
            continue
        w, h = _image_size(b)
        if not _is_clean_16x9(b, min_w=700):
            continue
        area = (w or 0) * (h or 0)
        if photo_bytes is None or area > best_area:
            photo_bytes, best_area, best_wh, best_url = b, area, (w, h), url_cand
    if photo_bytes:
        _log(f"  [TV] {name}: selected BEST still {best_wh[0]}x{best_wh[1]} ({len(photo_bytes)//1024}KB) url={best_url[:80]}")
    return photo_bytes, best_wh


def _extract_netflix_hero_banner(page_html):
    """Extract the official Full-HD Netflix hero banner (.webp/.jpg) from a title page."""
    dec = _decode_nf_text(page_html)
    # Primary: Netflix's hero/storyart asset bucket (6AYY37jfdO6hpXcMjf9Yu5cnmO0)
    hits = re.findall(
        r'https://[^"\'\s\\<>]+nflxso\.net/dnm/api/v6/6AYY37jfdO6hpXcMjf9Yu5cnmO0/[^"\'\s\\<>]+\.(?:webp|jpg|jpeg|png)(?:\?[^"\'\s\\<>]*)?',
        dec, re.I,
    )
    if hits:
        return html.unescape(hits[0])
    # Fallback: og:image meta tag
    og = re.search(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']', page_html, re.I)
    if og and "nflxso.net/" in og.group(1):
        return html.unescape(og.group(1))
    return None


def _maybe_send_netflix_hero(show, state, today):
    """Send official Netflix Hero Banner automatically whenever it is new or changes (no spam)."""
    if not show.get("send_hero"):
        return 0
    name = show["name"]
    hero_seen = state.setdefault("hero_seen", {})
    try:
        page_html, code = _fetch_netflix_html(show["link"])
        if code != 200 or len(page_html) < 2000:
            return 0
        hero_url = _extract_netflix_hero_banner(page_html)
        if not hero_url:
            _log(f"  [HERO] {name}: hero banner URL nahi mila")
            return 0
        # Deduplicate using stable asset path list (ignores rotating occ-0-XXXX hosts, query params & A/B banners)
        hero_key = urlparse(hero_url).path
        prev_val = hero_seen.get(name)
        if isinstance(prev_val, list):
            seen_paths = {urlparse(x).path for x in prev_val if x}
        elif isinstance(prev_val, str) and prev_val:
            seen_paths = {urlparse(prev_val).path}
        else:
            seen_paths = set()
        if hero_key in seen_paths:
            _log(f"  [HERO] {name}: same hero banner already sent")
            return 0
        img_bytes = _fetch_image(hero_url)
        if not img_bytes:
            _log(f"  [HERO] {name}: hero banner download fail")
            return 0
        w, h = _image_size(img_bytes)
        d = datetime.date.fromisoformat(today)
        lines = [
            "<b>#HeroBanner #Netflix #Notification</b>",
            "",
            f"<b>Show Name: {html.escape(name, quote=False)}</b>",
            "<b>Type: Official Hero Banner</b>",
            f"<b>Updated Date: {d.day} {d.strftime('%B %Y')}</b>",
            f"<b>Language: {html.escape(show.get('lang', 'Hindi'), quote=False)}</b>",
            "",
            "<b>Show Link:</b>",
            f"<code>{html.escape(show['link'], quote=False)}</code>",
        ]
        if _send("\n".join(lines), img_bytes):
            seen_paths.add(hero_key)
            hero_seen[name] = sorted(seen_paths)[-20:]
            if _save_state_cb:
                try:
                    _save_state_cb(state)
                except Exception:
                    pass
            _log(f"  [HERO] SENT: {name} hero banner ({w}x{h}, {len(img_bytes)//1024}KB)")
            return 1
        _log(f"  [HERO] FAILED: {name}")
    except Exception as e:
        _log(f"  [HERO] {name} err: {type(e).__name__}: {e}")
    return 0


def _norm_show_title(s):
    """Normalize quotes/punctuation for reliable TMDB title matching (e.g. India's vs India’s)."""
    s = (s or "").lower().replace("\u2019", "'").replace("\u2018", "'")
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def _tmdb_latest_season_episodes(show_name, today):
    """Fetch ALL aired episodes of the latest season using TMDB Full-HD stills + MetaHub (keyless, zero-limit) backup."""
    if not TMDB_API_KEY:
        return []
    try:
        results = _tmdb_get("/search/tv", query=show_name).get("results") or []
        want = _norm_show_title(show_name)
        found = [x for x in results if _norm_show_title(x.get("name", "")) == want]
        if not found:
            _log(f"  [TV] {show_name}: TMDB exact match nahi mila (results={len(results)})")
            return []
        match = max(found, key=lambda x: (x.get("original_language") == "hi", x.get("first_air_date") or ""))
        info = _tmdb_get(f"/tv/{match['id']}")
        last = info.get("last_episode_to_air")
        if not last:
            return []
        season = last["season_number"]
        raw_eps = _tmdb_get(f"/tv/{match['id']}/season/{season}").get("episodes") or []
        # Keyless, zero-limit MetaHub episode still backup (requires imdb_id from TMDB external_ids)
        imdb_id = ""
        try:
            imdb_id = (_tmdb_get(f"/tv/{match['id']}/external_ids") or {}).get("imdb_id") or ""
        except Exception:
            pass
        out = []
        for x in raw_eps:
            ad = x.get("air_date") or ""
            ep_no = x.get("episode_number", 0)
            if not ad or ad > today or ep_no > last["episode_number"]:
                continue
            sp = x.get("still_path")
            cands = []
            if sp:
                cands.append(f"{IMG_BASE}{sp}")
            if imdb_id:
                cands.append(f"https://episodes.metahub.space/{imdb_id}/{season}/{ep_no}/w780.jpg")
            out.append({
                "season": season,
                "episode_number": ep_no,
                "name": x.get("name") or f"Episode {ep_no}",
                "air_date": ad,
                "image": cands[0] if cands else None,
                "images": cands,
                "source": "tmdb+metahub",
            })
        out.sort(key=lambda e: e["episode_number"])
        _log(f"  [TV] {show_name}: loaded {len(out)} aired episode(s) of Season {season:02d} (imdb={imdb_id or 'none'})")
        return out
    except Exception as e:
        _log(f"  [TV] {show_name}: TMDB season err: {type(e).__name__}")
        return []


def _run_direct_netflix_show(show, state, today):
    """Official Netflix Hero Banner + Playwright episode check -> TMDB Full-HD + MetaHub fallback."""
    name = show["name"]
    seen = state.setdefault("tv_seen", {})
    done = state.setdefault("tv_resend", {})
    resending = bool(show.get("resend") and done.get(name) != show["resend"])

    # Always check & send official Hero Banner whenever it is new/changed (even before 8 PM or if eps=0)
    sent_hero = _maybe_send_netflix_hero(show, state, today)

    if not resending and "time" in show and _ist_now().strftime("%H:%M") < show["time"]:
        _log(f"  [TV] {name}: time {show['time']} IST se pehle hai, wait kar raha hai")
        return sent_hero

    # Primary: TMDB Full-HD API + MetaHub backup (exact ep->still mapping, zero Ep12-on-Ep13 mixup, ALL eps 1..latest).
    # Raw Netflix HTML regex only runs as last resort when TMDB has no data (and never overrides send_all_latest).
    eps = _netflix_episodes_playwright(show["link"]) if show.get("use_playwright") else []
    if not eps:
        eps = _tmdb_latest_season_episodes(name, today)
    if not eps and not (resending and show.get("send_all_latest")):
        single = _netflix_latest(show["link"])
        eps = [single] if single else []

    if not eps:
        _log(f"  [TV] {name}: koi episode nahi mila — next run me retry karega")
        return sent_hero

    if resending and show.get("send_all_latest"):
        # Send ALL episodes of the latest season once in exact order (E01..latest)
        latest_season = max(e["season"] for e in eps)
        to_send = sorted((e for e in eps if e["season"] == latest_season), key=lambda x: x["episode_number"])
    elif resending:
        to_send = [max(eps, key=lambda x: (x["season"], x["episode_number"]))]
    else:
        prev = seen.get(name)
        if prev:
            to_send = sorted((e for e in eps if [e["season"], e["episode_number"]] > prev), key=lambda x: (x["season"], x["episode_number"]))
        else:
            to_send = [max(eps, key=lambda x: (x["season"], x["episode_number"]))]

    if not to_send:
        top = max(eps, key=lambda x: (x["season"], x["episode_number"]))
        _log(f"  [TV] {name}: S{top['season']:02d}E{top['episode_number']:02d} already sent")
        return sent_hero

    sent_count = 0
    for ep in to_send:
        season = ep["season"]
        photo_bytes, _ = _pick_best_netflix_photo(name, ep)
        if not photo_bytes:
            _log(f"  [TV] {name}: S{season:02d}E{ep['episode_number']:02d} episode still abhi nahi mili — skip (Hero Banner backup OFF)")
            continue

        d = datetime.date.fromisoformat(ep.get("air_date") or today)
        language = show.get("lang", "Hindi")
        lines = [
            "<b>#NewEpisode #Netflix #Notification</b>",
            "",
            f"<b>Show Name: {html.escape(name, quote=False)}</b>",
            f"<b>Season Number: {season:02d}</b>",
            f"<b>Episode Number: {ep['episode_number']:02d}</b>",
            f"<b>Episode Title: {html.escape(ep['name'], quote=False)}</b>",
            f"<b>Release Date: {d.day} {d.strftime('%B %Y')}</b>",
            f"<b>Language: {html.escape(language, quote=False)}</b>",
            "",
            "<b>Show Link:</b>",
            f"<code>{html.escape(show['link'], quote=False)}</code>",
        ]
        if _send("\n".join(lines), photo_bytes):
            seen[name] = [season, ep["episode_number"]]
            if _save_state_cb:
                try:
                    _save_state_cb(state)
                except Exception:
                    pass
            sent_count += 1
            src_tag = ep.get("source") or "direct-netflix"
            _log(f"  [TV] SENT ({src_tag}): {name} S{season:02d}E{ep['episode_number']:02d}")
        else:
            _log(f"  [TV] FAILED: {name} S{season:02d}E{ep['episode_number']:02d}")

    if sent_count > 0 and show.get("resend"):
        done[name] = show["resend"]
    return sent_hero + sent_count


def _clean_amazon_hd_url(url):
    """Upgrade small Amazon/Prime CDN thumbnails to clean full-res ._V1_.jpg."""
    if not url:
        return url
    u = html.unescape(url).replace("\\/", "/")
    if "media-amazon.com/" in u or "ssl-images-amazon.com/" in u:
        u = re.sub(r"\._V1_.*?\.(jpg|jpeg|png|webp)$", r"._V1_.\1", u, flags=re.I)
    return u


def _extract_iso_date(text):
    if not text:
        return ""
    m = re.search(r"(\d{4}-\d{2}-\d{2})", str(text))
    return m.group(1) if m else ""


def _prime_episodes(link, today=None):
    """DIRECT Prime Video detail page parser: returns list of episodes sorted by (season, episode_number).
    Filters out episodes whose embedded release date is strictly after `today` (YYYY-MM-DD).
    """
    try:
        page, code = _fetch_netflix_html(link)
        _log(f"  [TV] Prime fetch HTTP {code}, len={len(page)}")
        if code != 200 or len(page) < 3000:
            return []

        import json
        by_key = {}  # (season, ep_no) -> dict

        def _put(s_no, e_no, title, img, air_date="", src="json"):
            if not (e_no and 0 < e_no <= 200 and title):
                return
            if today and air_date and air_date > today:
                return
            key = (s_no, e_no)
            prev = by_key.get(key)
            if prev is None:
                by_key[key] = {
                    "season": s_no,
                    "episode_number": e_no,
                    "name": title,
                    "image": img or None,
                    "air_date": air_date or "",
                    "source": src,
                }
            else:
                if not prev.get("image") and img:
                    prev["image"] = img
                if not prev.get("air_date") and air_date:
                    prev["air_date"] = air_date
                if len(title) > len(prev.get("name") or "") and not prev["name"].lower().startswith("episode "):
                    prev["name"] = title

        # Strategy 0: application/ld+json TVSeries
        for raw in re.findall(r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', page, re.S | re.I):
            try:
                data = json.loads(raw.strip())
            except Exception:
                continue
            objs = data if isinstance(data, list) else [data]
            for obj in objs:
                if not isinstance(obj, dict):
                    continue
                seasons = obj.get("containsSeason") or []
                if isinstance(seasons, dict):
                    seasons = [seasons]
                for s in seasons:
                    if not isinstance(s, dict):
                        continue
                    s_no = int(s.get("seasonNumber") or 1)
                    eps = s.get("episode") or []
                    if isinstance(eps, dict):
                        eps = [eps]
                    for ep in eps:
                        if not isinstance(ep, dict):
                            continue
                        e_no = int(ep.get("episodeNumber") or 0)
                        title = html.unescape(str(ep.get("name") or "").strip())
                        img = ep.get("image") or ep.get("thumbnailUrl") or ""
                        if isinstance(img, dict):
                            img = img.get("url") or img.get("contentUrl") or ""
                        ad = _extract_iso_date(ep.get("datePublished") or ep.get("releaseDate") or ep.get("uploadDate") or "")
                        _put(s_no, e_no, title, _clean_amazon_hd_url(img) if isinstance(img, str) else None, ad, "ld-json")

        # Strategy 1: embedded JSON episode objects with Amazon CDN still
        dec = _decode_nf_text(page)
        seasons_found = [int(x) for x in re.findall(r'"seasonNumber"\s*:\s*(\d{1,2})\b', dec)]
        default_season = max(seasons_found) if seasons_found else 1
        for m in re.finditer(r'"episodeNumber"\s*:\s*(\d{1,3})\b', dec):
            ep_no = int(m.group(1))
            if ep_no <= 0 or ep_no > 200:
                continue
            win = _enclosing_json_obj(dec, m.start()) or dec[max(0, m.start() - 500):min(len(dec), m.end() + 1800)]
            tm = re.search(r'"(?:title|name)"\s*:\s*"([^"]{2,200})"', win)
            if not tm:
                continue
            title = html.unescape(tm.group(1)).strip()
            urls = re.findall(r'https://[^"\'\s\\<>]*(?:media-amazon|ssl-images-amazon)\.com/[^"\'\s\\<>]+\.(?:jpg|jpeg|png|webp)', win, re.I)
            img_url = _clean_amazon_hd_url(urls[0]) if urls else None
            sm = re.search(r'"seasonNumber"\s*:\s*(\d{1,2})\b', win)
            s_no = int(sm.group(1)) if sm else default_season
            dm = re.search(r'"(?:releaseDate|airDate|datePublished|premiereDate|availableDate)"\s*:\s*"([^"]{8,32})"', win)
            ad = _extract_iso_date(dm.group(1)) if dm else ""
            _put(s_no, ep_no, title, img_url, ad, "json")

        out = sorted(by_key.values(), key=lambda x: (x["season"], x["episode_number"]))
        if out:
            top = out[-1]
            _log(f"  [TV] Prime parsed {len(out)} episode(s) (latest: S{top['season']:02d}E{top['episode_number']:02d} '{top['name']}')")
            return out

        has_captcha = any(k in page.lower() for k in ("captcha", "robot check", "validatecaptcha"))
        _log(f"  [TV] Prime parse miss (captcha={has_captcha}, len={len(page)}) — TMDB fallback")
        return []
    except Exception as e:
        _log(f"  [TV] Prime page err: {type(e).__name__}: {e}")
        return []


def _prime_latest(link):
    """Backward-compatible wrapper returning latest episode dict or None."""
    eps = _prime_episodes(link)
    return eps[-1] if eps else None


def _run_shows(state):
    """Har show ke naye episodes. Supports direct Netflix & direct Prime checks."""
    seen = state.setdefault("tv_seen", {})
    today = _ist_now().date().isoformat()
    sent = 0
    for show in TV_SHOWS:
        if show.get("netflix_page") and show.get("link"):
            sent += _run_direct_netflix_show(show, state, today)
            continue

        # Direct Prime Video check + TMDB air_date safety (never sends future eps like S03E10 early; sends ALL dropped eps e.g. E06 & E07!)
        if show.get("prime_page") and show.get("link"):
            name = show["name"]
            done = state.setdefault("tv_resend", {})
            resending = bool(show.get("resend") and done.get(name) != show["resend"])
            if not (resending and show.get("send_all_season")):
                prime_eps = _prime_episodes(show["link"], today)
                tmdb_air = {}
                tmdb_still = {}
                tmdb_season_info = None
                if TMDB_API_KEY:
                    try:
                        results = _tmdb_get("/search/tv", query=name).get("results") or []
                        want = _norm_show_title(name)
                        found = [x for x in results if _norm_show_title(x.get("name", "")) == want]
                        match = max(found, key=lambda x: (x.get("original_language") == "hi", x.get("first_air_date") or ""), default=None)
                        if match:
                            info = _tmdb_get(f"/tv/{match['id']}")
                            s_no = (info.get("last_episode_to_air") or {}).get("season_number")
                            if not s_no and prime_eps:
                                s_no = prime_eps[-1]["season"]
                            if s_no:
                                tmdb_season_info = (match["id"], s_no)
                                t_eps = _tmdb_get(f"/tv/{match['id']}/season/{s_no}").get("episodes") or []
                                for te in t_eps:
                                    e_no = te.get("episode_number")
                                    ad = te.get("air_date") or ""
                                    if e_no:
                                        tmdb_air[(s_no, e_no)] = ad
                                        if te.get("still_path"):
                                            tmdb_still[(s_no, e_no)] = f"{IMG_BASE}{te['still_path']}"
                                        # Ensure TMDB-aired episodes are also present even if Prime HTML omitted one
                                        if ad and ad <= today and not any(p["season"] == s_no and p["episode_number"] == e_no for p in prime_eps):
                                            prime_eps.append({
                                                "season": s_no,
                                                "episode_number": e_no,
                                                "name": te.get("name") or f"Episode {e_no}",
                                                "image": tmdb_still.get((s_no, e_no)),
                                                "air_date": ad,
                                                "source": "tmdb",
                                            })
                    except Exception as e:
                        _log(f"  [TV] {name}: Prime TMDB cross-check err {type(e).__name__}")

                # Filter out strictly future episodes using TMDB air_date (blocks S03E10 Jan 2027!)
                eligible = []
                for p_ep in prime_eps:
                    k = (p_ep["season"], p_ep["episode_number"])
                    ad = p_ep.get("air_date") or tmdb_air.get(k) or ""
                    if ad and ad > today:
                        continue
                    if not p_ep.get("image") and k in tmdb_still:
                        p_ep["image"] = tmdb_still[k]
                    p_ep["air_date"] = ad or today
                    eligible.append(p_ep)
                eligible.sort(key=lambda x: (x["season"], x["episode_number"]))

                if eligible:
                    prev = seen.get(name)
                    if resending:
                        to_send = [eligible[-1]]
                    elif prev:
                        to_send = [e for e in eligible if [e["season"], e["episode_number"]] > prev][:MAX_PER_RUN]
                    else:
                        to_send = [eligible[-1]]

                    if not to_send:
                        top = eligible[-1]
                        _log(f"  [TV] {name}: S{top['season']:02d}E{top['episode_number']:02d} already sent (Prime direct)")
                        continue

                    sent_prime = 0
                    for p_ep in to_send:
                        key = [p_ep["season"], p_ep["episode_number"]]
                        pb = None
                        if p_ep.get("image"):
                            cand_pb = _fetch_image(p_ep["image"])
                            if cand_pb and _is_clean_16x9(cand_pb):
                                pb = cand_pb
                        if not pb and (p_ep["season"], p_ep["episode_number"]) in tmdb_still:
                            cand_pb = _fetch_image(tmdb_still[(p_ep["season"], p_ep["episode_number"])])
                            if cand_pb and _is_clean_16x9(cand_pb):
                                pb = cand_pb
                        if not pb:
                            _log(f"  [TV] {name}: S{p_ep['season']:02d}E{p_ep['episode_number']:02d} poster missing/bad ratio — retry next run")
                            break
                        d = datetime.date.fromisoformat(p_ep.get("air_date") or today)
                        lines = [
                            "<b>#NewEpisode #PrimeVideo #Notification</b>",
                            "",
                            f"<b>Show Name: {html.escape(name, quote=False)}</b>",
                            f"<b>Season Number: {p_ep['season']:02d}</b>",
                            f"<b>Episode Number: {p_ep['episode_number']:02d}</b>",
                            f"<b>Episode Title: {html.escape(p_ep['name'], quote=False)}</b>",
                            f"<b>Release Date: {d.day} {d.strftime('%B %Y')}</b>",
                            f"<b>Language: {html.escape(show.get('lang', 'English'), quote=False)}</b>",
                            "",
                            "<b>Show Link:</b>",
                            f"<code>{html.escape(show['link'], quote=False)}</code>",
                        ]
                        if _send("\n".join(lines), pb):
                            seen[name] = key
                            if _save_state_cb:
                                try:
                                    _save_state_cb(state)
                                except Exception:
                                    pass
                            sent_prime += 1
                            sent += 1
                            _log(f"  [TV] SENT (DIRECT PRIME): {name} S{p_ep['season']:02d}E{p_ep['episode_number']:02d}")
                        else:
                            _log(f"  [TV] FAILED: {name} S{p_ep['season']:02d}E{p_ep['episode_number']:02d}")
                            break
                    if sent_prime > 0 and show.get("resend"):
                        done[name] = show["resend"]
                    continue

        if not TMDB_API_KEY:
            continue
        name = show["name"]
        prov = next(p for p in PROVIDERS if p["key"] == show["platform"])
        try:
            results = _tmdb_get("/search/tv", query=name).get("results") or []
            want = name.lower()
            found = [x for x in results
                     if x.get("name", "").lower() == want
                     or x.get("name", "").lower().startswith(want + ":")]
            # ek naam ke kai show hon toh Hindi wala aur sabse naya lo
            match = max(found, key=lambda x: (x.get("original_language") == "hi",
                                              x.get("first_air_date") or ""), default=None)
            if match and (show.get("only_hi") or "from" in show) and match.get("original_language") != "hi":
                match = None
            if not match:
                _log(f"  [TV] {name}: TMDB pe nahi mila (naam check karo)")
                continue
            info = _tmdb_get(f"/tv/{match['id']}")
            last = info.get("last_episode_to_air")
            if not last and not show.get("send_all_season"):
                _log(f"  [TV] {name}: abhi koi episode nahi aaya")
                continue
            target_season = show.get("send_all_season")
            done = state.setdefault("tv_resend", {})
            resending = bool(show.get("resend") and done.get(name) != show["resend"])
            if target_season and resending:
                season = int(target_season)
            else:
                season = last["season_number"] if last else int(target_season)
            eps = _tmdb_get(f"/tv/{match['id']}/season/{season}").get("episodes") or []
        except Exception as e:
            _log(f"  [TV] {name}: TMDB err {type(e).__name__}")
            continue

        if target_season and resending:
            aired = sorted(
                (x for x in eps if x.get("air_date") and x["air_date"] <= today),
                key=lambda x: x["episode_number"],
            )
        else:
            aired = [x for x in eps if x.get("air_date") and x["air_date"] <= today]
        aired = [x for x in aired if x["air_date"] >= show.get("from", "")]
        orig_prev = seen.get(name)
        if resending:
            seen.pop(name, None)
        prev = seen.get(name)
        if prev:
            new = [x for x in aired if [season, x["episode_number"]] > prev][:MAX_PER_RUN]
        elif target_season and resending:
            new = aired  # Send ALL aired episodes of requested season (E01..latest)
        else:
            new = aired[:MAX_PER_RUN] if "from" in show else aired[-1:]

        page = _netflix_latest(show["link"]) if show.get("netflix_page") else None
        if page:
            season = page["season"]
            same = [x for x in aired if x["episode_number"] == page["episode_number"]
                    and last["season_number"] == season]
            page["air_date"] = same[0]["air_date"] if same else today
            if same and same[0].get("still_path"):
                page["still_path"] = same[0]["still_path"]
            new = [page] if [season, page["episode_number"]] != seen.get(name) else []
        elif show.get("netflix_page") and orig_prev:
            # Never downgrade/overwrite to an older TMDB episode when Netflix page fetch failed
            cur_last = [last["season_number"], last["episode_number"]]
            if cur_last < orig_prev:
                _log(f"  [TV] {name}: Netflix page miss & TMDB ({cur_last}) < seen ({orig_prev}), skipping")
                seen[name] = orig_prev
                new = []

        for ep in new:
            if ep["air_date"] == today and "time" in show:
                if _ist_now().strftime("%H:%M") < show["time"]:
                    break
                if not (ep.get("image") or ep.get("still_path")):
                    _log(f"  [TV] {name}: episode poster abhi TMDB pe nahi, agle run me")
                    break
            title = ep.get("name") or f"Episode {ep['episode_number']}"
            tag = "#Netflix" if show["platform"] == "netflix" else "#PrimeVideo"
            code = info.get("original_language", "")
            language = {"hi": "Hindi", "en": "English", "ta": "Tamil", "te": "Telugu"}.get(code, code.upper())
            d = datetime.date.fromisoformat(ep["air_date"])
            link = show.get("link") or _watch_link(prov, "tv", match["id"], name)
            lines = [
                f"<b>#NewEpisode {tag} #Notification</b>",
                "",
                f"<b>Show Name: {html.escape(name, quote=False)}</b>",
                f"<b>Season Number: {season:02d}</b>",
                f"<b>Episode Number: {ep['episode_number']:02d}</b>",
                f"<b>Episode Title: {html.escape(title, quote=False)}</b>",
                f"<b>Release Date: {d.day} {d.strftime('%B %Y')}</b>",
                f"<b>Language: {language}</b>",
                "",
                "<b>Show Link:</b>",
                f"<code>{html.escape(link, quote=False)}</code>",
            ]
            # Prefer real episode still (NOT main red show poster!):
            # 1) TMDB official episode still_path (/original/)
            # 2) Netflix page episode still (landscape >= 300px wide)
            # 3) For netflix_page shows, WAIT for next run instead of sending main red poster
            photo_bytes = None
            if ep.get("still_path"):
                b = _fetch_image(f"{IMG_BASE}{ep['still_path']}")
                if b and _is_clean_16x9(b):
                    photo_bytes = b
                    _log(f"  [TV] {name}: using official TMDB 16:9 episode still")
            if not photo_bytes and ep.get("image"):
                b = _fetch_image(ep["image"])
                if b and _is_clean_16x9(b):
                    photo_bytes = b
                    _log(f"  [TV] {name}: using official Netflix episode still")
                elif b:
                    w, h = _image_size(b)
                    _log(f"  [TV] {name}: rejected bad-ratio Netflix img ({w}x{h})")
            if not photo_bytes and show.get("netflix_page"):
                _log(f"  [TV] {name}: episode still abhi nahi mila — main show poster skip, next run me try karega")
                if orig_prev:
                    seen[name] = orig_prev
                break
            if not photo_bytes:
                fallback = (info.get("backdrop_path") or _title_poster("tv", match["id"])
                            or info.get("poster_path"))
                if fallback:
                    photo_bytes = _fetch_image(f"{IMG_BASE}{fallback}")
                    _log(f"  [TV] {name}: using official TMDB landscape fallback")
            if not _send("\n".join(lines), photo_bytes):
                _log(f"  [TV] FAILED: {name}")
                break
            seen[name] = [season, ep["episode_number"]]
            if _save_state_cb:
                try:
                    _save_state_cb(state)
                except Exception:
                    pass
            sent += 1
            if show.get("resend"):
                done[name] = show["resend"]
            _log(f"  [TV] SENT: {name} S{season}E{ep['episode_number']}")
    return sent


def run(state: dict):
    """Called by bot.py every run. Returns (ok_count, np_ok)."""
    ok_count = _run_shows(state)
    if not TMDB_API_KEY:
        _log("== [NETFLIX/PRIME] TMDB_API_KEY set nahi hai, sirf direct Netflix shows chale")
        return ok_count, True

    today_ist = _ist_now().date()
    seen = list(state.get("tmdb_sent") or [])
    seen_set = set(seen)
    any_ok = False

    for prov in PROVIDERS:
        prov_first_run = not any(k.startswith(f"{prov['key']}_") for k in seen_set)
        _log(f"== [{prov['name'].upper()}] Checking Hindi movies...")
        try:
            movies = _tmdb_discover_movies(prov["provider_id"], today_ist)
            any_ok = True
        except Exception as e:
            _log(f"  [NP] {prov['name']} discover err: {e}")
            continue

        if not movies:
            _log("  Naya kuch nahi")
            continue

        new_items = []
        for m in movies:
            item_key = f"{prov['key']}_{m['id']}"
            if item_key not in seen_set:
                new_items.append((item_key, m))

        if not new_items:
            _log("  Naya kuch nahi")
            continue

        if prov_first_run:
            # Mark older ones seen so first run never spams the channel
            for item_key, _ in new_items[MAX_INITIAL:]:
                seen.append(item_key)
                seen_set.add(item_key)
            to_send = list(reversed(new_items[:MAX_INITIAL]))
        else:
            to_send = list(reversed(new_items[:MAX_PER_RUN]))

        for item_key, m in to_send:
            details = _tmdb_movie_details(m["id"])
            img_path = (_title_poster("movie", m["id"]) or details.get("poster_path") or m.get("poster_path")
                        or details.get("backdrop_path") or m.get("backdrop_path"))
            img_url  = f"{IMG_BASE}{img_path}" if img_path else None
            caption  = _build_caption(prov, m, details)
            img_bytes = _fetch_image(img_url)
            if _send(caption, img_bytes):
                seen.append(item_key)
                seen_set.add(item_key)
                state["tmdb_sent"] = seen[-MAX_SEEN:]
                if _save_state_cb:
                    try:
                        _save_state_cb(state)
                    except Exception:
                        pass
                ok_count += 1
                _log(f"  [NP] SENT: {prov['name']} - {m.get('title')} poster={'YES' if img_bytes else 'NO'}")
            else:
                _log(f"  [NP] FAILED: {prov['name']} - {m.get('title')}")

    state["tmdb_sent"] = seen[-MAX_SEEN:]
    return ok_count, any_ok
