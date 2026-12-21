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
