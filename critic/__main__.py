"""One run of the critic: read new channel posts -> comment a critique under each -> (at night) summarise storylines."""
import os
import re
import sys
import time
import traceback
from datetime import datetime, timedelta

from . import article, config, llm, prompts, source, telegram
from .store import TZ, Store, iso, slug, today

TOPICS = {"models", "products", "policy", "business", "research", "hardware", "security", "other"}


# ------------------------------------------------------------------ prompt building
def build_related(store, keys):
    if not keys:
        return "(none — no related storyline in memory yet)"
    blocks = []
    for k in keys:
        th = store.threads[k]
        evs = "\n".join(f"  - {e['date'][:10]} | {e['fact']} ({e.get('source', '')})"
                        for e in store.thread_events(k, config.RECENT_EVENTS_PER_THREAD)) or "  -"
        sts = "\n".join(f"  - {c['date'][:10]} | {c['stance']}"
                        for c in store.thread_stances(k, config.STANCES_PER_THREAD)) or "  -"
        blocks.append(f"[{k}] {th.get('title', '')}\n"
                      f"Summary: {th.get('summary') or '-'}\n"
                      f"Open questions: {th.get('open_questions') or '-'}\n"
                      f"Recent events (oldest first):\n{evs}\n"
                      f"Your previous stances (oldest first):\n{sts}")
    return "\n\n".join(blocks)


FOREIGN_SCRIPT = re.compile(r"[\u0400-\u04FF\u3040-\u30FF\u3400-\u9FFF\uAC00-\uD7AF]")


def validate_critique(text):
    o = llm.parse_json(text)
    if o.get("skip") is True:
        return o
    comment = str(o.get("comment", "")).strip()
    if len(comment) < 40:
        raise ValueError("reply without a real comment")
    # some free models slip Russian / Chinese / Korean words into Persian text: reject and retry
    if FOREIGN_SCRIPT.search(comment + str(o.get("verdict", ""))):
        raise ValueError("comment contains Cyrillic/CJK words")
    return o


# ------------------------------------------------------------------ one channel post
def critique_item(store, router, item):
    """Critique one post and comment it. Returns the model used, or 'skipped'."""
    body, full = "", False
    if item.get("link") and item["link"] != item.get("post_link"):
        body, full = article.full_text(item["link"], "", config.ARTICLE_MAX_CHARS)
    material = "\n".join([
        "CHANNEL POST (Persian, exactly what our readers saw):",
        item["summary"],
        "",
        f"SOURCE: {item['source']} | LINK: {item['link'] or '-'} | PUBLISHED: {iso(item['published'])[:10]}",
        f"ORIGINAL ARTICLE TEXT ({'full article' if full else 'not available — judge from the post only'}):",
        body or "-",
    ])
    related = store.related_threads(item["summary"] + " " + body[:1500], config.RELATED_THREADS)
    thread_list = "\n".join(f"{k} | {t}" for k, t in store.recent_thread_list()) or "(no storylines yet)"
    prompt = prompts.CRITIC.format(material=material, related=build_related(store, related), thread_list=thread_list)

    out, model = router.complete(config.CRITIC_CHAIN, prompt, temperature=0.6, validate=validate_critique)
    if out.get("skip") is True:
        return "skipped"
    mem = out.get("memory") or {}

    entities = [str(e).lower().strip() for e in (mem.get("entities") or []) if str(e).strip()][:6]
    key = slug(mem.get("thread_key"))
    is_new = key and key not in store.threads
    title_for_new = str(mem.get("new_thread_title") or item["title"] or key).strip()[:80]
    key = store.attach(key, title_for_new if is_new else "", entities)
    thread_title = store.threads[key]["title"] if key else ""

    try:
        comment = telegram.build_comment(out.get("comment"), out.get("mood"), telegram.group_emoji_ids())
        telegram.send(comment, item["chat_id"], reply_to=item["reply_to"])
    except telegram.TelegramError as e:
        if "message to be replied not found" in str(e).lower():   # the post was deleted meanwhile
            print("post was deleted, skipping:", item["title"], "|", e)
            return "skipped"
        raise

    now = iso()
    store.add_event({"id": item["id"], "date": iso(item["published"]), "logged": now, "thread_key": key,
                     "title": item["title"], "title_fa": item["title"], "source": item["source"],
                     "link": item["link"], "post": item.get("post_link", ""), "entities": entities,
                     "topic": mem.get("topic") if mem.get("topic") in TOPICS else "other",
                     "fact": str(mem.get("fact") or item["title"]).strip()})
    store.add_critique({"id": item["id"], "date": now, "thread_key": key, "title_fa": item["title"],
                        "verdict": str(out.get("verdict", "")).strip(), "stance": str(out.get("stance", "")).strip(),
                        "comment": str(out.get("comment", "")).strip(), "mood": out.get("mood", ""),
                        "model": model, "full_text": full, "post": item.get("post_link", "")})
    return model


# ------------------------------------------------------------------ nightly
def nightly_due(store):
    now = datetime.now(TZ)
    if now.hour >= config.NIGHTLY_HOUR:
        target = now.strftime("%Y-%m-%d")
    elif now.hour < 3:   # GitHub cron can be late; catch up after midnight
        target = (now - timedelta(days=1)).strftime("%Y-%m-%d")
    else:
        return None
    return target if store.state.get("last_nightly") != target else None


def nightly(store, router, target_day):
    picked = []
    for key, th in store.threads.items():
        since = th.get("summarized_at") or ""
        fresh = [e for e in store.events if e.get("thread_key") == key and e.get("logged", e["date"]) > since]
        if fresh:
            picked.append((len(fresh), key, fresh))
    picked.sort(reverse=True)
    done = 0
    for _, key, fresh in picked[:config.NIGHTLY_MAX_THREADS]:
        th = store.threads[key]
        prompt = prompts.SUMMARY.format(
            title=th.get("title", key),
            old_summary=th.get("summary") or "(empty — this is the first summary)",
            old_open=th.get("open_questions") or "-",
            new_events="\n".join(f"- {e['date'][:10]} | {e['fact']} ({e.get('source', '')})" for e in fresh[-15:]),
            stances="\n".join(f"- {c['date'][:10]} | {c['stance']}" for c in store.thread_stances(key, 5)) or "-")
        try:
            o, _ = router.complete(config.SUMMARY_CHAIN, prompt, temperature=0.3, validate=llm.parse_json)
        except llm.AllProvidersFailed as e:
            print("nightly summary stopped:", e)
            break
        summary = str(o.get("summary") or "").strip()
        if summary:
            oq = o.get("open_questions") or []
            th["summary"] = summary[:1200]
            th["open_questions"] = "\n".join(f"- {q}" for q in oq[:3]) if isinstance(oq, list) else str(oq)[:500]
            th["summarized_at"] = iso()
            done += 1

    crits = [c for c in store.critiques if c["date"][:10] == target_day]
    usage = store.state["usage"].get(target_day, {})
    report = ["🌙 <b>گزارش شبانهٔ منتقد تک‌پرسو</b>", "",
              f"🧐 نقدهای امروز: {telegram.fa(len(crits))}",
              f"⏳ در صف: {telegram.fa(len(store.state['queue']))}",
              f"🧭 مسیرهای به‌روزشده: {telegram.fa(done)} از {telegram.fa(len(store.threads))}"]
    if usage:
        report.append("🔋 مصرف مدل‌ها: " + "، ".join(f"{k} {telegram.fa(v)}" for k, v in usage.items()))
    if config.TELEGRAM_ALERT_CHAT_ID:
        telegram.send("\n".join(report), config.TELEGRAM_ALERT_CHAT_ID)
    else:
        print("\n".join(report))
    store.state["last_nightly"] = target_day


# ------------------------------------------------------------------ main
def main():
    store = Store()
    router = llm.Router(store)
    print("providers:", router.describe())
    if not router.providers:
        telegram.alert("هیچ کلید API تنظیم نشده است (CRITIC_GEMINI_API_KEY / GROQ_API_KEY / OPENROUTER_API_KEY).")
        sys.exit(1)

    # posts queued by the old RSS version cannot be commented on: drop them once
    store.state["queue"] = [q for q in store.state["queue"] if q.get("reply_to")]

    tg_problem = telegram.check()
    if tg_problem:
        # Do not read updates or spend model quota while the bot cannot comment.
        print("TELEGRAM PROBLEM, skipping this run:", tg_problem)
        telegram.alert(tg_problem)
        store.save()
        return

    # "Run workflow" with one or more post links: critique those posts now
    for manual in os.getenv("MANUAL_POST", "").replace(",", " ").split():
        try:
            item = source.manual_post(manual)
            store.state["queue"] = [q for q in store.state["queue"] if q["id"] != item["id"]]
            store.state["queue"].insert(0, item)
            print(f"manual post queued: {item['post_link']} -> comment under group message {item['reply_to']}")
        except Exception as e:
            print("manual post failed:", e)
            telegram.alert(f"اجرای دستی برای {manual} ممکن نشد: {e}")

    items, err = source.fetch_posts(store)
    if err:
        print("could not read new posts:", err)
        telegram.alert("خواندن پست‌های جدید ممکن نشد: " + err)
    added = store.enqueue(items)
    dropped = store.drop_stale()
    print(f"posts: {len(items)} new channel posts, {added} queued, {dropped} stale dropped, "
          f"{len(store.state['queue'])} in queue")
    store.save()

    processed = 0
    for item in store.next_items():
        if processed >= config.MAX_PER_RUN:
            break
        if not router.available(config.CRITIC_CHAIN):
            print("no model budget left for today; the rest stays in the queue")
            break
        item["tries"] = item.get("tries", 0) + 1
        try:
            model = critique_item(store, router, item)
            store.done(item["id"])
            if model == "skipped":
                print(f"skipped (not a news post) {item['title']}")
            else:
                processed += 1
                print(f"commented [{model}] {item['title']}")
        except llm.AllProvidersFailed as e:
            print("all models failed, will retry next run:", e)
            item["tries"] -= 1   # not the item's fault
            break
        except Exception:
            print(f"failed on {item['title']}:\n{traceback.format_exc()}")
        finally:
            store.save()

    day = nightly_due(store)
    if day:
        try:
            nightly(store, router, day)
        except Exception:
            print("nightly failed:\n" + traceback.format_exc())
        store.save()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        tb = traceback.format_exc()
        print(tb)
        telegram.alert("اجرای منتقد با خطا متوقف شد:\n" + tb[-800:])
        sys.exit(1)
