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
import html
import datetime
import requests

BOT_TOKEN    = os.environ.get("TG_BOT_TOKEN") or os.environ.get("BOT_TOKEN", "")
CHANNEL_ID   = os.environ.get("TG_CHAT_ID")   or os.environ.get("CHANNEL_ID", "")
TMDB_API_KEY = os.environ.get("TMDB_API_KEY", "").strip()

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
    {"name": "Beast Games", "platform": "prime"},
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


def _build_caption(prov, movie, details):
    title   = details.get("title") or movie.get("title") or "Movie"
    rdate   = _format_date(details.get("release_date") or movie.get("release_date"))
    runtime = _format_runtime(details.get("runtime"))
    mid     = movie["id"]
    link    = f"https://www.themoviedb.org/movie/{mid}/watch?locale=IN"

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


def _run_shows(state):
    """Har show ke naye episodes. Pehli baar sirf latest 1 episode."""
    seen = state.setdefault("tv_seen", {})
    today = _ist_now().date().isoformat()
    sent = 0
    for show in TV_SHOWS:
        name = show["name"]
        prov = next(p for p in PROVIDERS if p["key"] == show["platform"])
        try:
            results = _tmdb_get("/search/tv", query=name).get("results") or []
            match = next((x for x in results
                          if x.get("name", "").lower() == name.lower()), None)
            if not match:
                _log(f"  [TV] {name}: TMDB pe nahi mila (naam check karo)")
                continue
            info = _tmdb_get(f"/tv/{match['id']}")
            last = info.get("last_episode_to_air")
            if not last:
                _log(f"  [TV] {name}: abhi koi episode nahi aaya")
                continue
            season = last["season_number"]
            eps = _tmdb_get(f"/tv/{match['id']}/season/{season}").get("episodes") or []
        except Exception as e:
            _log(f"  [TV] {name}: TMDB err {type(e).__name__}")
            continue

        aired = [x for x in eps if x.get("air_date") and x["air_date"] <= today
                 and x["episode_number"] <= last["episode_number"]]
        prev = seen.get(name)
        if prev:
            new = [x for x in aired if [season, x["episode_number"]] > prev][:MAX_PER_RUN]
        else:
            new = aired[-1:]

        for ep in new:
            title = ep.get("name") or f"Episode {ep['episode_number']}"
            lines = [
                f"<b>#NewEpisode #DMT {prov['tag']} #Notification</b>",
                "",
                f"<b>Show Name: {html.escape(name, quote=False)}</b>",
                f"<b>Platform: {prov['name']}</b>",
                f"<b>Season {season}, Episode {ep['episode_number']}: {html.escape(title, quote=False)}</b>",
                f"<b>Release Date: {_format_date(ep['air_date'])}</b>",
            ]
            runtime = _format_runtime(ep.get("runtime"))
            if runtime:
                lines.append(f"<b>Duration: {runtime}</b>")
            img = ep.get("still_path") or info.get("backdrop_path")
            if not _send("\n".join(lines), _fetch_image(f"{IMG_BASE}{img}" if img else None)):
                _log(f"  [TV] FAILED: {name}")
                break
            seen[name] = [season, ep["episode_number"]]
            sent += 1
            _log(f"  [TV] SENT: {name} S{season}E{ep['episode_number']}")
    return sent


def run(state: dict):
    """Called by bot.py every run. Returns (ok_count, np_ok)."""
    if not TMDB_API_KEY:
        _log("== [NETFLIX/PRIME] TMDB_API_KEY set nahi hai, skip kar raha hai")
        return 0, True

    today_ist = _ist_now().date()
    seen = list(state.get("tmdb_sent") or [])
    seen_set = set(seen)
    ok_count = _run_shows(state)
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
            img_path = details.get("backdrop_path") or m.get("backdrop_path") or details.get("poster_path") or m.get("poster_path")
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
