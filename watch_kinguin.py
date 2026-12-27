import re
from datetime import datetime, timezone

import requests

URL = "https://www.kinguin.net/category/64382/cyberpunk-2077-steam-altergift"
READER = "https://r.jina.ai/" + URL
READER_HEADERS = {"Accept": "text/plain", "X-Return-Format": "html", "X-No-Cache": "true"}
START_LIMITS = {"EUR": 14.18}
KNOWN_PASS = ["KENTO"]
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


def is_pass(name, plain):
    if not name:
        return False
    pat = re.escape(name) + r"(?:(?!Buy now).){0,120}?With KING.s Pass"
    return re.search(pat, plain, re.I) is not None


def offers_excerpt(plain):
    i = plain.find("Other Offers")
    return plain[i:i + 300] if i >= 0 else ""


def find_price(text, known_pass):
    plain = _plain(text)
    offers = find_offers(text)
    for o in offers:
        o["pass"] = o["seller"] in known_pass or is_pass(o["seller"], plain)
    normal = [o for o in offers if not o["pass"]]
    if normal:
        best = min(normal, key=lambda o: o["price"])
        return best["price"], best["cur"], offers, offers_excerpt(plain)
    meta = [
        r'product:price:amount["\']?[^>\n]*?content=["\']([0-9]+(?:[.,][0-9]+)?)',
        r'content=["\']([0-9]+(?:[.,][0-9]+)?)["\'][^>]*product:price:amount',
        r'product:price:amount:\s*([0-9]+(?:[.,][0-9]+)?)',
    ]
    if not offers:
        for p in meta:
            m = re.search(p, text, re.I)
            if m:
                return float(m.group(1).replace(",", ".")), "EUR", [], ""
        m = re.search(CUR + r"\s?" + NUM + r"\s*-\s?\d{1,2}\s?%", plain)
        if m:
            return float(m.group(2).replace(",", ".")), SYMBOLS[m.group(1)], [], ""
        m = re.search(NUM + r"\s?" + CUR + r"\s*-\s?\d{1,2}\s?%", plain)
        if m:
            return float(m.group(1).replace(",", ".")), SYMBOLS[m.group(2)], [], ""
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


def check(state, notify):
    now_dt = datetime.now(timezone.utc)
    if now_dt.minute % 10 > 1:
        return
    now = now_dt.isoformat(timespec="seconds")
    data = state.setdefault("kinguin_cp2077", {})
    known_pass = set(KNOWN_PASS) | set(data.get("pass_sellers", []))
    attempts = []
    details = []
    found = None
    for name, url, hdrs in (("reader", READER, READER_HEADERS), ("direct", URL, HEADERS)):
        try:
            r = requests.get(url, headers=hdrs, timeout=45)
        except Exception as e:
            attempts.append(f"{name}: {str(e)[:80]}")
            details.append({"name": name, "error": str(e)[:200]})
            continue
        attempts.append(f"{name}: HTTP {r.status_code}")
        details.append(_describe(name, r))
        if r.status_code == 200:
            found = find_price(r.text, known_pass)
            if found:
                attempts[-1] += " ok"
                break
            attempts[-1] += " no price"
    if not found:
        note = "; ".join(attempts)
        print("Kinguin: no price |", note)
        state["kinguin_debug"] = {"when": now, "tried": note[:300], "attempts": details}
        return
    price, cur, offers, excerpt = found
    state.pop("kinguin_debug", None)
    limits = data.setdefault("limits", {})
    if cur not in limits:
        limits[cur] = START_LIMITS.get(cur, price)
    limit = float(limits[cur])
    pass_sellers = sorted(known_pass | {o["seller"] for o in offers if o.get("pass") and o["seller"]})
    data.update({"last": price, "currency": cur, "when": now, "via": attempts[-1].split(":")[0], "offers": offers, "offers_text": excerpt, "pass_sellers": pass_sellers})
    tolerance = 0.004 if cur == "EUR" else limit * 0.01
    print("Kinguin: price", price, cur, "| alert below", round(limit - tolerance, 2))
    if price < limit - tolerance:
        p = data.get("pending")
        if p and p[0] == cur and abs(p[1] - price) < 0.005:
            p[2] += 1
        else:
            p = data["pending"] = [cur, price, 1]
        if p[2] >= CONFIRM_CHECKS:
            limits[cur] = price
            data.pop("pending", None)
            notify("Kinguin: lower price", f"Cyberpunk 2077 (Steam Altergift) is now {price:.2f} {cur} (was {limit:.2f})", URL)
    else:
        data.pop("pending", None)
