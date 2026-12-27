import re
import time
from datetime import datetime, timezone

import requests

PRODUCTS = [
    {
        "id": "cp2077",
        "name": "Cyberpunk 2077 (Steam Altergift)",
        "url": "https://www.kinguin.net/category/64382/cyberpunk-2077-steam-altergift",
    },
    {
        "id": "cp2077_eu",
        "name": "Cyberpunk 2077 EU PC (Steam Altergift)",
        "url": "https://www.kinguin.net/category/64252/cyberpunk-2077-eu-steam-altergift",
    },
]
STATE_KEY = "kinguin_cp2077"
PER_EUR = {"EUR": 1.0, "USD": 1.1125}
TOLERANCE = 0.005
READER_HEADERS = {"Accept": "text/plain", "X-Return-Format": "html", "X-No-Cache": "true"}
CONFIRM_CHECKS = 2
SYMBOLS = {"€": "EUR", "$": "USD", "£": "GBP", "EUR": "EUR", "USD": "USD", "GBP": "GBP"}
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}
CUR = r"(€|\$|£|EUR|USD|GBP)"
NUM = r"([0-9]+(?:[.,][0-9]{2}))"
OFFER_RE = re.compile(r'"@type"\s*:\s*"Offer"\s*,\s*"price"\s*:\s*"?([0-9]+(?:[.,][0-9]+)?)"?\s*,\s*"priceCurrency"\s*:\s*"([A-Za-z]{3})"')


def _plain(md):
    md = re.sub(r"(?is)<(script|style).*?</\1>", " ", md)
    md = re.sub(r"<[^>]+>", " ", md)
    md = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", md)
    md = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", md)
    return re.sub(r"\s+", " ", md).strip()


def find_offers(html):
    offers = []
    seen = set()
    matches = list(OFFER_RE.finditer(html))
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else m.end() + 600
        seller = re.search(r'"name"\s*:\s*"([^"]+)"', html[m.end():min(end, m.end() + 600)])
        name = seller.group(1) if seller else None
        price = float(m.group(1).replace(",", "."))
        key = (name, price)
        if key in seen:
            continue
        seen.add(key)
        offers.append({"seller": name, "price": price, "cur": m.group(2).upper()})
    return offers


def find_price(text):
    offers = find_offers(text)
    if offers:
        best = min(offers, key=lambda o: o["price"])
        return best["price"], best["cur"], offers
    plain = _plain(text)
    meta = [
        r'product:price:amount["\']?[^>\n]*?content=["\']([0-9]+(?:[.,][0-9]+)?)',
        r'content=["\']([0-9]+(?:[.,][0-9]+)?)["\'][^>]*product:price:amount',
        r'product:price:amount:\s*([0-9]+(?:[.,][0-9]+)?)',
    ]
    for p in meta:
        m = re.search(p, text, re.I)
        if m:
            return float(m.group(1).replace(",", ".")), "EUR", []
    m = re.search(CUR + r"\s?" + NUM + r"\s*-\s?\d{1,2}\s?%", plain)
    if m:
        return float(m.group(2).replace(",", ".")), SYMBOLS[m.group(1)], []
    m = re.search(NUM + r"\s?" + CUR + r"\s*-\s?\d{1,2}\s?%", plain)
    if m:
        return float(m.group(1).replace(",", ".")), SYMBOLS[m.group(2)], []
    return None


def _describe(name, r):
    plain = _plain(r.text)
    return {
        "name": name,
        "status": r.status_code,
        "size": len(r.text),
        "text": plain[:300],
        "offers": find_offers(r.text)[:6],
    }


def fetch_product(state, prod, now):
    reader = "https://r.jina.ai/" + prod["url"]
    attempts = []
    details = []
    found = None
    via = ""
    for name, url, hdrs in (("reader", reader, READER_HEADERS), ("direct", prod["url"], HEADERS)):
        try:
            r = requests.get(url, headers=hdrs, timeout=45)
        except Exception as e:
            attempts.append(f"{name}: {str(e)[:80]}")
            details.append({"name": name, "error": str(e)[:200]})
            continue
        attempts.append(f"{name}: HTTP {r.status_code}")
        details.append(_describe(name, r))
        if r.status_code == 200:
            found = find_price(r.text)
            if found:
                attempts[-1] += " ok"
                via = name
                break
            attempts[-1] += " no price"
    debug_key = "kinguin_debug_" + prod["id"]
    if not found:
        note = "; ".join(attempts)
        print("Kinguin", prod["id"], ": no price |", note)
        state[debug_key] = {"when": now, "tried": note[:300], "attempts": details}
        return None
    state.pop(debug_key, None)
    price, cur, offers = found
    if cur not in PER_EUR:
        print("Kinguin", prod["id"], ": unknown currency", cur)
        return None
    eur = round(price / PER_EUR[cur], 2)
    print("Kinguin", prod["id"], ": cheapest", price, cur, "=", eur, "EUR via", via)
    return {"prod": prod, "price": price, "cur": cur, "eur": eur, "offers": offers, "via": via}


def check(state, notify):
    now_dt = datetime.now(timezone.utc)
    if now_dt.minute % 10 > 1:
        return
    now = now_dt.isoformat(timespec="seconds")
    state.pop("kinguin_debug", None)
    state.pop("kinguin_cp2077_eu", None)
    results = []
    for i, prod in enumerate(PRODUCTS):
        if i:
            time.sleep(3)
        try:
            res = fetch_product(state, prod, now)
        except Exception as e:
            print("Kinguin", prod["id"], "crashed:", e)
            continue
        if res:
            results.append(res)
    if not results:
        return
    data = state.setdefault(STATE_KEY, {})
    data.pop("pass_sellers", None)
    data.pop("offers_text", None)
    if not data.get("unified"):
        data["unified"] = True
        data["limits"] = {"EUR": 15.0}
        data.pop("pending", None)
    per = data.setdefault("products", {})
    for res in results:
        per[res["prod"]["id"]] = {"last": res["price"], "currency": res["cur"], "eur": res["eur"], "when": now, "via": res["via"], "offers": res["offers"]}
    limits = data.setdefault("limits", {})
    best = min(results, key=lambda r: r["eur"])
    price = best["eur"]
    if "EUR" not in limits:
        limits["EUR"] = price
        print("Kinguin: starting point is", price, "EUR on", best["prod"]["id"])
    limit = float(limits["EUR"])
    data.update({"last": price, "currency": "EUR", "when": now, "cheapest_on": best["prod"]["id"]})
    for k in ("offers", "via"):
        data.pop(k, None)
    print("Kinguin: cheapest overall", price, "EUR on", best["prod"]["id"], "| alert below", round(limit * (1 - TOLERANCE), 2))
    if price < limit * (1 - TOLERANCE):
        p = data.get("pending")
        if p and abs(p[0] - price) < 0.03:
            p[1] += 1
        else:
            p = data["pending"] = [price, 1]
        if p[1] >= CONFIRM_CHECKS:
            limits["EUR"] = price
            data.pop("pending", None)
            shown = f"{best['price']:.2f} {best['cur']}"
            notify("Kinguin: lower price", f"Cheapest is now about {price:.2f} EUR ({shown}) on {best['prod']['name']} (was {limit:.2f})", best["prod"]["url"])
    else:
        data.pop("pending", None)
