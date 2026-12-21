"""Read RSS feeds, drop junk with free rules, and hand back new items."""
import calendar
import hashlib
import html
import re
import socket
import time

import feedparser

from . import config

socket.setdefaulttimeout(30)

SOURCE_NAMES = {
    "the-decoder.com": "The Decoder", "techcrunch.com": "TechCrunch", "engadget.com": "Engadget",
    "technologyreview.com": "MIT Tech Review", "testingcatalog.com": "TestingCatalog",
    "simonwillison.net": "Simon Willison", "404media.co": "404 Media", "openai.com": "OpenAI",
    "deepmind.google": "Google DeepMind", "blog.google": "Google AI", "huggingface.co": "Hugging Face",
    "anthropic.com": "Anthropic", "claude.com": "Claude", "qwenlm.github.io": "Qwen", "cursor.com": "Cursor",
}


def item_id(link: str) -> str:
    return hashlib.sha1(link.strip().encode()).hexdigest()[:14]


def source_name(link: str) -> str:
    m = re.match(r"^https?://([^/]+)", link or "", re.I)
    if not m:
        return ""
    host = m.group(1).lower().removeprefix("www.")
    for dom, name in SOURCE_NAMES.items():
        if host.endswith(dom):
            return name
    return host


def clean(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def pre_filter(title: str, link: str):
    """Same free junk rules as the collector. Returns a reason string, or '' to keep."""
    t, l = title.lower(), link.lower()
    if "/sounds/play/" in l or "/iplayer/" in l:
        return "audio/video episode"
    if re.search(r"(child|children|kid|kids|minor|minors|classmate|schoolgirl|schoolboy|teen|underage|csam)", t) \
            and re.search(r"(nude|nudes|nudif|undress|sexual|explicit|porn|abuse|exploit)", t):
        return "child safety"
    if re.match(r"^(rocket report|daily brief|this week in|the week in|week in review)", t):
        return "roundup column"
    if re.search(r"\b(three|four|five|six|seven|ten|\d+)\s+(things|takeaways|lessons|reasons)\b", t):
        return "listicle"
    if re.match(r"^\d+\s+best\b", t) or re.search(r"\bbest\s+(?:\w+\s+){1,3}(?:of|in)\s+20\d\d", t) \
            or re.search(r"\btop\s+\d+\b", t):
        return "listicle"
    if re.match(r"^(it'?s time to|it is time to|why i |i think|opinion:|editorial:|here'?s why you)", t):
        return "opinion column"
    for k in ["promo code", "coupon", "percent off", "% off", "discount", "best deals", "deals:",
              "on sale", "prime day", "black friday", "buying guide", "gift guide", "lowest price"]:
        if k in t:
            return "deals"
    return ""


def _published(entry):
    for key in ("published_parsed", "updated_parsed"):
        st = entry.get(key)
        if st:
            return calendar.timegm(st)
    return None


def fetch_all():
    """Return normalised, recent, non-junk items from every feed. Never raises."""
    now = time.time()
    out, errors = [], []
    for url, kind in config.FEEDS:
        try:
            parsed = feedparser.parse(url, agent="Mozilla/5.0 (TechPresso critic)")
            if parsed.bozo and not parsed.entries:
                raise RuntimeError(str(parsed.get("bozo_exception", "unreadable feed")))
        except Exception as e:  # one broken feed must not stop the others
            errors.append(f"{url}: {e}")
            continue
        for e in parsed.entries:
            link = (e.get("link") or e.get("id") or "").strip()
            title = clean(e.get("title", ""))
            if not link or not title:
                continue
            ts = _published(e)
            if ts and now - ts > config.MAX_AGE_HOURS * 3600:
                continue
            reason = pre_filter(title, link)
            if reason:
                continue
            summary = clean(e.get("summary") or e.get("description") or "")
            out.append({
                "id": item_id(link), "title": title, "link": link,
                "summary": summary[:700], "kind": kind, "source": source_name(link),
                "published": ts or now,
            })
    return out, errors
