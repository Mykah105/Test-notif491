import re
from datetime import datetime, timezone

import requests

GB_URL = "https://gamingbro.com/en/new-year"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}
CONFIRM_CHECKS = 2


def _clean(html):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()


def fetch_games():
    r = requests.get(GB_URL, headers=HEADERS, timeout=20)
    r.raise_for_status()
    found = {}
    for m in re.finditer(r'<a\b[^>]*href="(?:https://gamingbro\.com)?/en/game/([^"#?/]+)"[^>]*>(.*?)</a>', r.text, re.S | re.I):
        slug = m.group(1)
        label = _clean(m.group(2))
        low = label.lower()
        if "out of stock" in low:
            status = "out"
        elif "more tomorrow" in low:
            status = "tomorrow"
        else:
            status = "available"
        found.setdefault(slug, []).append((status, label))
    games = {}
    for slug, items in found.items():
        statuses = [s for s, _ in items]
        if "out" in statuses:
            status = "out"
        elif "tomorrow" in statuses:
            status = "tomorrow"
        else:
            status = "available"
        games[slug] = (status, items[0][1][:200])
    return r, games


def check(state, notify):
    try:
        r, games = fetch_games()
    except Exception as e:
        print("GamingBro error:", e)
        return
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if not games:
        visible = _clean(re.sub(r"(?is)<(script|style).*?</\1>", " ", r.text))
        print("GamingBro: no games found | size:", len(r.text))
        state["gamingbro_debug"] = {"when": now, "status": r.status_code, "size": len(r.text), "snippet": visible[:300]}
        return
    old = state.get("gamingbro")
    if old is None:
        state["gamingbro"] = {s: v[0] for s, v in games.items()}
        print("GamingBro: now tracking", len(games), "games")
        return
    pending = state.setdefault("gamingbro_pending", {})
    print("GamingBro:", len(games), "games |", sum(1 for v in games.values() if v[0] == "available"), "in stock")
    for slug, (status, label) in games.items():
        name = re.sub(r"-\d+$", "", slug).replace("-", " ").title()
        prev = old.get(slug)
        if prev is None:
            old[slug] = status
            state["gamingbro_last_alert"] = {"when": now, "game": name, "kind": "new", "card": label}
            extra = " (currently out of stock)" if status == "out" else ""
            notify("GamingBro: new game", f"{name} was added to the New Year giveaway{extra}", GB_URL)
            continue
        if status == prev:
            pending.pop(slug, None)
            continue
        p = pending.get(slug)
        if not p or p[0] != status:
            pending[slug] = [status, 1]
        else:
            p[1] += 1
        print("GamingBro:", name, prev, "->", status, "| seen", pending[slug][1], "of", CONFIRM_CHECKS)
        if pending[slug][1] >= CONFIRM_CHECKS:
            del pending[slug]
            old[slug] = status
            if status == "available":
                state["gamingbro_last_alert"] = {"when": now, "game": name, "kind": "restock", "card": label}
                notify("GamingBro: back in stock", f"{name} is available again", GB_URL)
