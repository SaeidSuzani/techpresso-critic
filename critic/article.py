"""Fetch the full article text for free (plain HTTP + trafilatura, with a regex fallback)."""
import html
import re
import urllib.request

try:
    import trafilatura
except ImportError:  # still works without it, just less cleanly
    trafilatura = None

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")


def _download(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})
    with urllib.request.urlopen(req, timeout=20) as r:
        raw = r.read(3_000_000)
        charset = r.headers.get_content_charset() or "utf-8"
    return raw.decode(charset, errors="replace")


def _regex_extract(page: str) -> str:
    page = re.sub(r"<(script|style|noscript|svg|nav|header|footer|aside|form|figure)[\s\S]*?</\1>", " ", page, flags=re.I)
    m = re.search(r"<article[\s\S]*?</article>", page, re.I)
    scope = m.group(0) if m else page
    paras = []
    for _, inner in re.findall(r"<(p|h2|h3|li)[^>]*>([\s\S]*?)</\1>", scope, re.I):
        s = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", inner))).strip()
        if len(s) > 40 and not re.search(r"cookie|subscribe|newsletter|sign up|advertis", s, re.I):
            paras.append(s)
    return "\n".join(dict.fromkeys(paras))


def full_text(url: str, fallback: str, max_chars: int):
    """Return (text, is_full_article)."""
    body = ""
    try:
        page = _download(url)
        if trafilatura:
            body = trafilatura.extract(page, include_comments=False, include_tables=False) or ""
        if len(body) < 600:
            body = _regex_extract(page)
    except Exception:
        body = ""
    if len(body) >= 600:
        return (body[:max_chars] + (" …" if len(body) > max_chars else "")), True
    return fallback, False
