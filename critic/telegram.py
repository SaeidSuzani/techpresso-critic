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


def build_message(item, title_fa, crit, thread_title, model, full_text):
    parts = ["🧐 <b>نقد منتقد تک‌پرسو</b>",
             f"<b>{esc(title_fa or item['title'])}</b>",
             f"⚖️ <b>جمع‌بندی:</b> {esc(crit.get('verdict'))}"]
    if crit.get("new"):
        parts.append(f"🆕 <b>چه چیزی واقعاً تازه است:</b> {esc(crit['new'])}")
    for key, label in (("strengths", "✅ <b>نقاط قوت</b>"), ("weaknesses", "⚠️ <b>ایرادها</b>"),
                       ("missing", "🕳 <b>آنچه گفته نشده</b>")):
        body = _items(crit.get(key))
        if body:
            parts.append(f"{label}\n{body}")
    if crit.get("context"):
        where = f" «{esc(thread_title)}»" if thread_title else ""
        parts.append(f"🧭 <b>در مسیر{where}:</b> {esc(crit['context'])}")
    if crit.get("stance"):
        parts.append(f"📌 <b>موضع منتقد:</b> {esc(crit['stance'])}")
    parts.append(f"📰 {esc(item.get('source'))}\n🔗 {esc(item['link'])}")
    parts.append(f"<i>مدل: {esc(model)} · {'متن کامل خبر' if full_text else 'فقط خلاصهٔ RSS'}</i>")
    msg = "\n\n".join(parts)
    return msg if len(msg) <= 4000 else msg[:3990] + "…"


def send(text, chat_id=None, html_mode=True):
    chat_id = chat_id or config.TELEGRAM_CHAT_ID
    if config.DRY_RUN or not config.TELEGRAM_BOT_TOKEN:
        print(f"\n----- [telegram -> {chat_id}] -----\n{text}\n")
        return
    body = {"chat_id": chat_id, "text": text, "disable_web_page_preview": True}
    if html_mode:
        body["parse_mode"] = "HTML"
    req = urllib.request.Request(f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage",
                                 data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=30).read()
    except urllib.error.HTTPError as e:
        if html_mode and e.code == 400:   # broken HTML entity: resend as plain text
            plain = re.sub(r"<[^>]+>", "", text)
            return send(html.unescape(plain), chat_id, html_mode=False)
        raise


def alert(text):
    if config.TELEGRAM_ALERT_CHAT_ID:
        try:
            send("🚨 منتقد تک‌پرسو\n\n" + text, config.TELEGRAM_ALERT_CHAT_ID, html_mode=False)
        except Exception as e:
            print("alert failed:", e)
