"""New posts of the main channel, read from its linked discussion group.

Telegram copies every channel post into the linked discussion group (is_automatic_forward).
Comments under a post are replies to that copy, so the bot only has to be in the group.
"""
import re
import time

from . import config, telegram
from .feeds import source_name

URL_RE = re.compile(r"https?://[^\s<>()\"'«»]+")


def _text(m):
    return m.get("text") or m.get("caption") or ""


def _urls(m):
    urls = [e["url"] for e in (m.get("entities") or []) + (m.get("caption_entities") or [])
            if e.get("type") == "text_link" and e.get("url")]
    urls += URL_RE.findall(_text(m))
    out = []
    for u in urls:
        u = u.rstrip(".,،؛)")
        if not re.match(r"https?://(t\.me|telegram\.me)/", u) and u not in out:
            out.append(u)
    return out


def _from_channel(m):
    if not m.get("is_automatic_forward"):
        return False
    want = config.TELEGRAM_CHANNEL.lstrip("@").lower()
    origin = (m.get("forward_origin") or {}).get("chat") or m.get("forward_from_chat") or {}
    for c in (m.get("sender_chat") or {}, origin):
        if str(c.get("username", "")).lower() == want or str(c.get("id")) == config.TELEGRAM_CHANNEL:
            return True
    return False


def fetch_posts(store):
    """Return (new post items, error or None). Advances the Telegram update offset in state."""
    try:
        updates = telegram.get_updates(store.state.get("tg_offset"))
    except telegram.TelegramError as e:
        return [], str(e)
    items = []
    for u in updates or []:
        store.state["tg_offset"] = u["update_id"] + 1
        m = u.get("message") or {}
        if not _from_channel(m):
            continue
        text = _text(m).strip()
        if len(text) < config.MIN_POST_CHARS:
            continue
        if any(k in text for k in config.SKIP_MARKERS):
            continue
        urls = _urls(m)
        origin = m.get("forward_origin") or {}
        ch_msg = origin.get("message_id") or m.get("forward_from_message_id")
        post_link = f"https://t.me/{config.TELEGRAM_CHANNEL.lstrip('@')}/{ch_msg}" if ch_msg else ""
        items.append({
            "id": f"tg-{m['chat']['id']}-{m['message_id']}",
            "title": text.split("\n")[0].strip()[:200],
            "summary": text[:3000],
            "link": urls[0] if urls else post_link,
            "post_link": post_link,
            "source": source_name(urls[0]) if urls else "TechPresso",
            "kind": "post",
            "published": m.get("date") or time.time(),
            "chat_id": m["chat"]["id"],
            "reply_to": m["message_id"],
        })
    return items, None


# ---------------------------------------------------------------- manual run for one post
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"


def _get(url):
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "fa,en;q=0.8"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read().decode("utf-8", errors="replace")


def _norm(t):
    """First 80 letters of a text, without spaces or invisible marks, for comparing two copies."""
    return re.sub(r"[\s\u200c\u200e\u200f]+", "", t)[:80]


def manual_post(link):
    """Build a queue item for any public channel post, e.g. https://t.me/Techpressoo/1794.

    Telegram's public pages give the post text and, through the comments widget, the id of
    the post's copy in the discussion group, so the comment lands under the right post.
    """
    import html as _html
    m = re.match(r"https?://t\.me/(?:s/)?([A-Za-z0-9_]+)/(\d+)", (link or "").strip())
    if not m:
        raise ValueError(f"not a channel post link: {link!r}")
    channel, msg_id = m.group(1), int(m.group(2))

    page = _get(f"https://t.me/{channel}/{msg_id}?embed=1")
    t = re.search(r'<div class="tgme_widget_message_text[^"]*"[^>]*>([\s\S]*?)</div>', page)
    if not t:
        raise ValueError("post text not found (is the channel public and the link right?)")
    raw = t.group(1)
    links = [_html.unescape(u) for u in re.findall(r'href="([^"]+)"', raw)]
    text = re.sub(r"<br\s*/?>", "\n", raw)
    text = _html.unescape(re.sub(r"<[^>]+>", "", text)).strip()

    disc = _get(f"https://t.me/{channel}/{msg_id}?embed=1&discussion=1")
    d = re.search(r'data-post-id="(\d+)"', disc)
    if not d:
        raise ValueError("this post has no comments section (or it could not be read)")
    # The widget gives the id of a comment (or of the post itself when there are none).
    # The post's copy in the group comes just before its comments: walk back to the message
    # whose text is the post's text.
    group = config.TELEGRAM_GROUP.lstrip("@")
    want = _norm(text)
    root = None
    for gid in range(int(d.group(1)), max(int(d.group(1)) - 40, 0), -1):
        try:
            g = _get(f"https://t.me/{group}/{gid}?embed=1")
        except Exception:
            continue
        # the message's own text only: a reply's quote uses "js-message_reply_text" instead
        gt = re.search(r'<div class="tgme_widget_message_text js-message_text[^"]*"[^>]*>([\s\S]*?)</div>', g)
        if gt and _norm(_html.unescape(re.sub(r"<[^>]+>", "", re.sub(r"<br\s*/?>", "\n", gt.group(1))))) == want:
            root = gid
            break
    if root is None:
        raise ValueError(f"could not find this post's copy in {config.TELEGRAM_GROUP}")

    urls = [u for u in links + URL_RE.findall(text) if u.startswith("http")
            and not re.match(r"https?://(t\.me|telegram\.me)/", u)]
    return {
        "id": f"manual-{channel}-{msg_id}",
        "title": text.split("\n")[0].strip()[:200],
        "summary": text[:3000],
        "link": urls[0] if urls else f"https://t.me/{channel}/{msg_id}",
        "post_link": f"https://t.me/{channel}/{msg_id}",
        "source": source_name(urls[0]) if urls else "TechPresso",
        "kind": "post",
        "published": time.time(),
        "chat_id": config.TELEGRAM_GROUP,
        "reply_to": root,
        "queued_at": time.time(),
        "manual": True,     # processed before everything else in the queue
        "tries": 0,
    }
