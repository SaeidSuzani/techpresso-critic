"""One run of the critic: read feeds -> critique queued news -> (at night) summarise storylines."""
import sys
import time
import traceback
from datetime import datetime, timedelta

from . import article, config, feeds, llm, prompts, telegram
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


def validate_critique(text):
    o = llm.parse_json(text)
    c = o.get("critique") or {}
    if not str(c.get("verdict", "")).strip():
        raise ValueError("critique without verdict")
    return o


# ------------------------------------------------------------------ one news item
def critique_item(store, router, item):
    body, full = article.full_text(item["link"], item["summary"] or item["title"], config.ARTICLE_MAX_CHARS)
    material = "\n".join([
        f"TITLE: {item['title']}",
        f"SOURCE: {item['source']} | PUBLISHED: {iso(item['published'])[:10]}",
        f"ARTICLE TEXT ({'full article' if full else 'ONLY the short RSS summary — full text was not available'}):",
        body or "-",
    ])
    related = store.related_threads(item["title"] + " " + body[:1500], config.RELATED_THREADS)
    thread_list = "\n".join(f"{k} | {t}" for k, t in store.recent_thread_list()) or "(no storylines yet)"
    prompt = prompts.CRITIC.format(material=material, related=build_related(store, related), thread_list=thread_list)

    out, model = router.complete(config.CRITIC_CHAIN, prompt, temperature=0.6, validate=validate_critique)
    crit, mem = out.get("critique") or {}, out.get("memory") or {}
    title_fa = str(out.get("title_fa") or "").strip()

    entities = [str(e).lower().strip() for e in (mem.get("entities") or []) if str(e).strip()][:6]
    key = slug(mem.get("thread_key"))
    is_new = key and key not in store.threads
    title_for_new = str(mem.get("new_thread_title") or title_fa or key).strip()
    key = store.attach(key, title_for_new if is_new else "", entities)
    thread_title = store.threads[key]["title"] if key else ""

    telegram.send(telegram.build_message(item, title_fa, crit, thread_title, model, full))

    now = iso()
    store.add_event({"id": item["id"], "date": iso(item["published"]), "logged": now, "thread_key": key, "title": item["title"],
                     "title_fa": title_fa, "source": item["source"], "link": item["link"],
                     "entities": entities, "topic": mem.get("topic") if mem.get("topic") in TOPICS else "other",
                     "fact": str(mem.get("fact") or title_fa or item["title"]).strip()})
    store.add_critique({"id": item["id"], "date": now, "thread_key": key, "title_fa": title_fa,
                        "verdict": str(crit.get("verdict", "")).strip(), "stance": str(crit.get("stance", "")).strip(),
                        "model": model, "full_text": full})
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
    telegram.send("\n".join(report))
    store.state["last_nightly"] = target_day


# ------------------------------------------------------------------ main
def main():
    store = Store()
    router = llm.Router(store)
    print("providers:", router.describe())
    if not router.providers:
        telegram.alert("هیچ کلید API تنظیم نشده است (CRITIC_GEMINI_API_KEY / GROQ_API_KEY / OPENROUTER_API_KEY).")
        sys.exit(1)

    items, feed_errors = feeds.fetch_all()
    added = store.enqueue(items)
    dropped = store.drop_stale()
    print(f"feeds: {len(items)} recent items, {added} new queued, {dropped} stale dropped, "
          f"{len(store.state['queue'])} in queue; feed errors: {len(feed_errors)}")
    for e in feed_errors:
        print("  feed error:", e)
    store.save()

    tg_problem = telegram.check()
    if tg_problem:
        # Do not spend model quota on critiques that cannot be delivered.
        print("TELEGRAM PROBLEM, skipping critiques this run:", tg_problem)
        telegram.alert(tg_problem)
        return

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
            processed += 1
            print(f"critiqued [{model}] {item['title']}")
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

    if len(feed_errors) == len(config.FEEDS):
        telegram.alert("هیچ‌کدام از فیدها خوانده نشد. خطای اول:\n" + feed_errors[0][:300])


if __name__ == "__main__":
    try:
        main()
    except Exception:
        tb = traceback.format_exc()
        print(tb)
        telegram.alert("اجرای منتقد با خطا متوقف شد:\n" + tb[-800:])
        sys.exit(1)
