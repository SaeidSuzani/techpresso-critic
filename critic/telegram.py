"""Telegram output: build the critique message and send it."""
import html
import json
import re
import urllib.error
import urllib.request

from . import config

FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def fa(n):
    return str(n).translate(FA_DIGITS)


def esc(s):
    return html.escape(str(s or ""), quote=False)


def _items(v):
    if isinstance(v, str):
        v = [x for x in re.split(r"\n+", v) if x.strip()]
    out = []
    for x in (v or [])[:3]:
        x = re.sub(r"^[-•*–]\s*", "", str(x)).strip()
        if x:
            out.append("• " + esc(x))
    return "\n".join(out)


MOODS = ["🙄", "😒", "🤨", "😤", "🧐", "👏", "🔥", "💀", "🤡", "☕"]


def _bare(e):
    return (e or "").replace("\ufe0f", "").strip()


RLM = "\u200f"


def build_comment(comment, mood="", emoji_ids=None):
    """The critic's comment: his mood emoji (animated when the group's emoji pack has it), then his words."""
    mood = mood if _bare(mood) in {_bare(m) for m in MOODS} else "🧐"
    eid = (emoji_ids or {}).get(_bare(mood))
    head = f'<tg-emoji emoji-id="{eid}">{mood}</tg-emoji>' if eid else mood
    paras = [p.strip() for p in re.split(r"\n\s*\n", str(comment or "").strip()) if p.strip()]
    # RLM (U+200F) at the start of the message and of every paragraph keeps the text right-to-left
    # even when a paragraph starts with a Latin name like "Moonshot" or "OpenAI"
    body = "\n\n".join(RLM + esc(re.sub(r"\s*\n\s*", " ", p)) for p in paras)
    msg = f"{RLM}{head} {body}"
    return msg if len(msg) <= 4000 else msg[:3990] + "…"


_emoji_cache = None


def group_emoji_ids():
    """Map plain emoji -> custom (premium, often animated) emoji id from the group's emoji pack.

    Telegram lets bots use custom emoji in a group only from the pack that group has chosen
    (a boosted group's "Group Emoji Pack"), so this returns {} until the group sets one.
    CUSTOM_EMOJI_IDS (e.g. "🙄=5368...,🔥=5367...") can add ids for bots allowed to use any pack.
    """
    global _emoji_cache
    if _emoji_cache is not None:
        return _emoji_cache
    ids = {}
    for pair in config.CUSTOM_EMOJI_IDS.split(","):
        if "=" in pair:
            k, v = pair.split("=", 1)
            if v.strip().isdigit():
                ids[_bare(k)] = v.strip()
    if config.TELEGRAM_BOT_TOKEN and not config.DRY_RUN:
        try:
            chat = _api("getChat", {"chat_id": config.TELEGRAM_GROUP})
            name = (chat or {}).get("custom_emoji_sticker_set_name")
            if name:
                pack = _api("getStickerSet", {"name": name})
                for st in (pack or {}).get("stickers", []):
                    e, cid = _bare(st.get("emoji")), st.get("custom_emoji_id")
                    if e and cid and e not in ids:
                        ids[e] = cid
                print(f"group emoji pack: {name} ({len(ids)} emoji)")
        except Exception as e:
            print("note: could not read the group's emoji pack:", e)
    _emoji_cache = ids
    return ids


class TelegramError(Exception):
    pass


def _api(method, body):
    req = urllib.request.Request(f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/{method}",
                                 data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode()).get("result")
    except urllib.error.HTTPError as e:
        try:
            desc = json.loads(e.read().decode()).get("description", "")
        except Exception:
            desc = ""
        raise TelegramError(f"{method} -> HTTP {e.code}: {desc}")


def check():
    """Return None if the bot can read channel posts in the group and reply there, else a reason."""
    if config.DRY_RUN or not config.TELEGRAM_BOT_TOKEN:
        return None
    group = config.TELEGRAM_GROUP
    try:
        me = _api("getMe", {})
        chat = _api("getChat", {"chat_id": group})
        member = _api("getChatMember", {"chat_id": group, "user_id": me["id"]})
    except TelegramError as e:
        return f"ربات به گروه {group} دسترسی ندارد؛ ربات را به گروه اضافه و ادمین کنید ({e})"
    status = (member or {}).get("status")
    if status in ("left", "kicked") or status is None:
        return f"ربات @{me.get('username')} عضو گروه {group} نیست (وضعیت: {status})"
    if status == "restricted" and member.get("can_send_messages") is False:
        return f"ربات @{me.get('username')} در گروه {group} اجازهٔ ارسال پیام ندارد"
    if status not in ("administrator", "creator") and not me.get("can_read_all_group_messages"):
        return (f"ربات @{me.get('username')} در گروه {group} ادمین نیست و پست‌های کانال را نمی‌بیند؛ "
                f"آن را ادمین گروه کنید")
    try:   # informational: is this group really the channel's comment group?
        ch = _api("getChat", {"chat_id": config.TELEGRAM_CHANNEL})
        if ch.get("linked_chat_id") and ch["linked_chat_id"] != chat.get("id"):
            print(f"warning: {config.TELEGRAM_CHANNEL} is linked to chat {ch['linked_chat_id']}, not {group}")
    except TelegramError as e:
        print("note: could not read the channel:", e)
    return None


def get_updates(offset):
    body = {"timeout": 0, "allowed_updates": ["message"], "limit": 100}
    if offset:
        body["offset"] = offset
    return _api("getUpdates", body)


def send(text, chat_id, html_mode=True, reply_to=None):
    if config.DRY_RUN or not config.TELEGRAM_BOT_TOKEN:
        print(f"\n----- [telegram -> {chat_id} reply_to={reply_to}] -----\n{text}\n")
        return
    body = {"chat_id": chat_id, "text": text, "disable_web_page_preview": True}
    if reply_to:
        body["reply_parameters"] = {"message_id": reply_to}
    if html_mode:
        body["parse_mode"] = "HTML"
    try:
        _api("sendMessage", body)
    except TelegramError as e:
        if html_mode and "<tg-emoji" in text and "emoji" in str(e).lower():   # custom emoji refused
            return send(re.sub(r'<tg-emoji emoji-id="\d+">(.*?)</tg-emoji>', r"\1", text), chat_id,
                        html_mode=True, reply_to=reply_to)
        if html_mode and "parse entities" in str(e):   # broken HTML: resend as plain text
            plain = re.sub(r"<[^>]+>", "", text)
            return send(html.unescape(plain), chat_id, html_mode=False, reply_to=reply_to)
        raise


def alert(text):
    if config.TELEGRAM_ALERT_CHAT_ID:
        try:
            send("🚨 منتقد تک‌پرسو\n\n" + text, config.TELEGRAM_ALERT_CHAT_ID, html_mode=False)
        except Exception as e:
            print("alert failed:", e)
