import hashlib
import json
import os
import re
import sys
from urllib.parse import urljoin

import requests

TOPIC = os.environ.get("NTFY_TOPIC", "")
STATE_FILE = "state.json"
UA = {"User-Agent": "Mozilla/5.0"}

AW_BASE = "https://eu.alienwarearena.com"
AW_LIST = AW_BASE + "/esi/featured-tile-data/Giveaway"
AW_FALLBACK = AW_BASE + "/ucf/show/2176399/boards/contest-and-giveaways-global/Giveaway"
AW_HEADERS = {**UA, "X-Requested-With": "XMLHttpRequest"}

AMD_URL = "https://www.amdgaming.com/promotions"
AMD_HEADERS = {**UA, "Accept": "application/json, text/javascript, */*; q=0.01",
               "X-Requested-With": "XMLHttpRequest"}


def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except Exception:
        return {}


def save_state(state):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=1, sort_keys=True)


def notify(title, message, url=None):
    headers = {"Title": title, "Priority": "high"}
    if url:
        headers["Click"] = url
    try:
        requests.post(f"https://ntfy.sh/{TOPIC}", data=message.encode("utf-8"),
                      headers=headers, timeout=20).raise_for_status()
    except Exception as e:
        print("Notification failed:", e)


def handle(state, raw_key, title, count, url):
    key = hashlib.sha1(raw_key.encode()).hexdigest()[:12]
    print(title, "->", count)
    if key not in state and count == 0:
        notify("New giveaway listed", f"{title}: no keys yet", url)
    if count > 0 and not state.get(key):
        notify("Key available!", f"{title}: {count} keys", url)
    state[key] = count > 0


# ---------- Alienware ----------
def aw_list():
    items = []
    try:
        r = requests.get(AW_LIST, headers=AW_HEADERS, timeout=20)
        r.raise_for_status()
        print("AW fields:", sorted(r.json()["data"][0]))
        for g in r.json()["data"][:8]:
            if g.get("url"):
                items.append((urljoin(AW_BASE, g["url"]), g.get("title", "Giveaway")))
    except Exception as e:
        print("Alienware: could not load list:", e)
    return items or [(AW_FALLBACK, "Latest giveaway")]


def aw_total_keys(url):
    r = requests.get(url, headers=AW_HEADERS, timeout=20)
    r.raise_for_status()
    m = re.search(r"var\s+countryKeys\s*=\s*", r.text)
    if not m:
        raise ValueError("countryKeys not found on page")
    data, _ = json.JSONDecoder().raw_decode(r.text[m.end():])
    total = 0
    if isinstance(data, dict):
        for tiers in data.values():
            values = tiers.values() if isinstance(tiers, dict) else tiers
            for v in values:
                try:
                    total += int(v)
                except (TypeError, ValueError):
                    pass
    return total


def check_alienware(state):
    for url, title in aw_list():
        try:
            count = aw_total_keys(url)
        except Exception as e:
            print("Alienware error:", url, "-", e)
            continue
        handle(state, "aw|" + url, title, count, url)


# ---------- AMD ----------
def check_amd(state):
    ctype = "?"
    try:
        r = requests.get(AMD_URL, headers=AMD_HEADERS, timeout=20)
        ctype = r.headers.get("Content-Type", "?")
        r.raise_for_status()
        items = r.json()["items"]
    except Exception as e:
        print("AMD error:", e, "| status/content-type:", ctype)
        return
    print("AMD: read", len(items), "giveaways")
    print("AMD fields:", sorted({k for it in items for k in it}))
    print("AMD statuses:", sorted({str(it.get("status")) for it in items}))
    for it in items:
        if it.get("deleted") or it.get("status") != "active":
            count = 0
        else:
            try:
                count = int(it.get("keysAvailable") or 0)
            except (TypeError, ValueError):
                count = 0
        handle(state, "amd|" + str(it.get("id")), it.get("title", "Giveaway"), count, AMD_URL)


# ---------- Alienware vault timers ----------
VAULT_PAGES = [
    ("Battle Pass Store", AW_BASE + "/battle-store"),
    ("Game Vault", AW_BASE + "/marketplace/game-vault"),
]


def check_vaults(state):
    from datetime import datetime, timezone
    for name, url in VAULT_PAGES:
        try:
            r = requests.get(url, headers=UA, timeout=20)
            r.raise_for_status()
            m = re.search(r'opens in:?\s*<[a-z]+[^>]*data-countdown="([^"]+)"', r.text, re.I)
            if not m:
                m = re.search(r'data-unlock-date="([^"]+)"', r.text)
            if not m:
                print(name, "-> no timer found")
                continue
            raw = m.group(1)
            print(name, "-> timer value:", raw)
            if raw.isdigit():
                n = int(raw)
                target = datetime.fromtimestamp(n / 1000 if n > 10**11 else n, tz=timezone.utc)
            else:
                target = datetime.fromisoformat(raw)
                if target.tzinfo is None:
                    target = target.replace(tzinfo=timezone.utc)
            minutes = (target - datetime.now(timezone.utc)).total_seconds() / 60
            print(name, "-> opens in", round(minutes, 1), "min")
            if 0 < minutes <= 6:
                key = hashlib.sha1(("vault|" + url + "|" + raw).encode()).hexdigest()[:12]
                if not state.get(key):
                    notify(name + " opening soon", f"{name} opens in about {round(minutes)} minutes", url)
                state[key] = True
        except Exception as e:
            print("Vault error:", name, "-", e)


# ---------- Lenovo game key drops ----------
LENOVO_BASE = "https://gaming.lenovo.com"
LENOVO_LIST = LENOVO_BASE + "/game-key-drops"
LENOVO_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


def check_lenovo(state):
    from datetime import datetime, timezone
    try:
        r = requests.get(LENOVO_LIST, headers=LENOVO_HEADERS, timeout=20)
        r.raise_for_status()
        links = sorted(set(re.findall(r'href="((?:https://gaming\.lenovo\.com)?/game-key-drops/post/[^"#?]+)"', r.text)))[:15]
    except Exception as e:
        print("Lenovo error:", e)
        return
    print("Lenovo: found", len(links), "drop posts")
    for link in links:
        try:
            url = urljoin(LENOVO_BASE, link)
            p = requests.get(url, headers=LENOVO_HEADERS, timeout=20)
            p.raise_for_status()
            m = re.search(r"Start date.{0,300}?(\d{1,2})/(\d{1,2})/(\d{4})\s+(\d{1,2}):(\d{2})\s*([AP]M)", p.text, re.S)
            if not m:
                print("Lenovo:", url[-40:], "-> no start date found")
                continue
            mo, d, y, hh, mm, ap = m.groups()
            hh = int(hh) % 12 + (12 if ap == "PM" else 0)
            start = datetime(int(y), int(mo), int(d), hh, int(mm), tzinfo=timezone.utc)
            t = re.search(r"<title>(.*?)</title>", p.text, re.S)
            name = re.sub(r"\(Coming Soon\)\s*|\s*-\s*Game Key Drops", "", t.group(1)).strip() if t else "Lenovo drop"
            minutes = (start - datetime.now(timezone.utc)).total_seconds() / 60
            print("Lenovo:", name, "-> opens in", round(minutes, 1), "min")
            if 0 < minutes <= 6:
                key = hashlib.sha1(("lenovo|" + url + "|" + start.isoformat()).encode()).hexdigest()[:12]
                if not state.get(key):
                    notify("Lenovo drop opening soon", f"{name} opens in about {round(minutes)} minutes", url)
                state[key] = True
        except Exception as e:
            print("Lenovo error:", e)


# ---------- UPskill applications banner ----------
def upskill_debug(state, kind, r):
    from datetime import datetime, timezone
    html = re.sub(r"(?is)<(script|style).*?</\1>", " ", r.text)
    visible = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()
    state["upskill_debug"] = {
        "when": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "kind": kind,
        "status": r.status_code,
        "size": len(r.text),
        "snippet": visible[:300],
    }


def check_upskill(state):
    from datetime import datetime, timezone
    if datetime.now(timezone.utc).minute % 10 > 1:
        return
    try:
        r = requests.get("https://upskill.pt/", headers=UA, timeout=20)
        r.raise_for_status()
    except Exception as e:
        print("UPskill error:", e)
        return
    text = r.text.lower()
    key = hashlib.sha1(b"upskill-banner").hexdigest()[:12]
    miss_key = hashlib.sha1(b"upskill-misses").hexdigest()[:12]
    challenged = "request is being verified" in text or "one moment, please" in text
    if challenged:
        state["upskill_blocked"] = int(state.get("upskill_blocked", 0)) + 1
        print("UPskill: bot check page, ignoring | blocked so far:", state["upskill_blocked"])
        upskill_debug(state, "bot check", r)
        return
    if "upskill" not in text:
        print("UPskill: page does not look right, ignoring | status:", r.status_code, "| size:", len(r.text))
        upskill_debug(state, "odd page", r)
        return
    closed = "candidaturas encerradas" in text
    print("UPskill: banner closed =", closed, "| size:", len(r.text))
    if closed:
        state[key] = True
        state[miss_key] = 0
        return
    upskill_debug(state, "banner missing", r)
    if not state.get(key):
        print("UPskill: closed banner text not found yet")
        return
    misses = int(state.get(miss_key, 0)) + 1
    state[miss_key] = misses
    print("UPskill: banner missing", misses, "of 3")
    if misses >= 3:
        notify("UPskill: check applications", "The 'applications closed' banner has been gone for 3 checks in a row. Applications may be open. Log in to the portal and check Cursos em Aberto.", "https://upskill.pt/")
        state[key] = False
        state[miss_key] = 0


# ---------- GamingBro New Year giveaway ----------
GB_URL = "https://gamingbro.com/en/new-year"


def check_gamingbro(state):
    from datetime import datetime, timezone
    try:
        r = requests.get(GB_URL, headers=LENOVO_HEADERS, timeout=20)
        r.raise_for_status()
    except Exception as e:
        print("GamingBro error:", e)
        return
    games = {}
    for m in re.finditer(r'<a\b[^>]*href="(?:https://gamingbro\.com)?/en/game/([^"#?/]+)"[^>]*>(.*?)</a>', r.text, re.S | re.I):
        slug = m.group(1)
        label = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", m.group(2))).lower()
        if "out of stock" in label:
            status = "out"
        elif "more tomorrow" in label:
            status = "tomorrow"
        else:
            status = "available"
        games[slug] = status
    if not games:
        visible = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", re.sub(r"(?is)<(script|style).*?</\1>", " ", r.text))).strip()
        print("GamingBro: no games found | size:", len(r.text))
        state["gamingbro_debug"] = {
            "when": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "status": r.status_code,
            "size": len(r.text),
            "snippet": visible[:300],
        }
        return
    old = state.get("gamingbro")
    if old is None:
        state["gamingbro"] = games
        print("GamingBro: now tracking", len(games), "games")
        return
    print("GamingBro:", len(games), "games |", sum(1 for s in games.values() if s == "available"), "in stock")
    for slug, status in games.items():
        name = re.sub(r"-\d+$", "", slug).replace("-", " ").title()
        prev = old.get(slug)
        if prev is None:
            extra = " (currently out of stock)" if status == "out" else ""
            notify("GamingBro: new game", f"{name} was added to the New Year giveaway{extra}", GB_URL)
        elif status == "available" and prev != "available":
            notify("GamingBro: back in stock", f"{name} is available again", GB_URL)
        old[slug] = status


# ---------- Token renewal reminder (every 89 days) ----------
TOKEN_START = "2026-11-21"


def check_token_reminder(state):
    from datetime import datetime, timedelta, timezone
    start = datetime.strptime(TOKEN_START, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    now = datetime.now(timezone.utc)
    k = int((now - start).days // 89)
    if k < 1:
        return
    due = (start + timedelta(days=89 * k)).replace(hour=10)
    key = hashlib.sha1(("tokremind|" + str(k)).encode()).hexdigest()[:12]
    if due <= now < due + timedelta(days=3) and not state.get(key):
        notify("Replace your token", "Your GitHub timer token expires tomorrow if you set it for 90 days. Make a new one and update it on cron-job.org.")
        state[key] = True


if not TOPIC:
    print("NTFY_TOPIC secret is missing")
    sys.exit(1)


state = load_state()
check_alienware(state)
check_amd(state)
check_vaults(state)
check_lenovo(state)
check_upskill(state)
check_gamingbro(state)
check_token_reminder(state)
save_state(state)
