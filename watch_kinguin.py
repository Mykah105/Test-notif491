import re
from datetime import datetime, timezone

import requests

URL = "https://www.kinguin.net/category/64382/cyberpunk-2077-steam-altergift"
START_LIMIT = 14.18
CONFIRM_CHECKS = 2
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


def _clean(html):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()


def find_price(html):
    patterns = [
        r'product:price:amount["\'][^>]*content=["\']([0-9]+(?:[.,][0-9]+)?)',
        r'content=["\']([0-9]+(?:[.,][0-9]+)?)["\'][^>]*product:price:amount',
    ]
    for p in patterns:
        m = re.search(p, html, re.I)
        if m:
            return float(m.group(1).replace(",", "."))
    return None


def _debug(state, now, r, error=None):
    entry = {"when": now}
    if error:
        entry["error"] = error[:200]
    if r is not None:
        visible = _clean(re.sub(r"(?is)<(script|style).*?</\1>", " ", r.text))
        entry.update({"status": r.status_code, "size": len(r.text), "snippet": visible[:300]})
    state["kinguin_debug"] = entry


def check(state, notify):
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        r = requests.get(URL, headers=HEADERS, timeout=20)
    except Exception as e:
        print("Kinguin error:", e)
        _debug(state, now, None, error=str(e))
        return
    if r.status_code != 200:
        print("Kinguin: HTTP", r.status_code, "| size:", len(r.text))
        _debug(state, now, r)
        return
    price = find_price(r.text)
    if price is None:
        print("Kinguin: price not found | size:", len(r.text))
        _debug(state, now, r)
        return
    state.pop("kinguin_debug", None)
    data = state.setdefault("kinguin_cp2077", {"limit": START_LIMIT})
    limit = float(data.get("limit", START_LIMIT))
    data["last"] = price
    data["when"] = now
    print("Kinguin: price", price, "| alert below", limit)
    if price < limit - 0.004:
        p = data.get("pending")
        if p and abs(p[0] - price) < 0.005:
            p[1] += 1
        else:
            p = data["pending"] = [price, 1]
        if p[1] >= CONFIRM_CHECKS:
            data["limit"] = price
            data.pop("pending", None)
            notify("Kinguin: lower price", f"Cyberpunk 2077 (Steam Altergift) is now {price:.2f} EUR (was {limit:.2f})", URL)
    else:
        data.pop("pending", None)
