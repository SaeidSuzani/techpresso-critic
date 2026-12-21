"""The critic's memory: plain JSON files in data/, committed back to the repo after every run.

data/state.json       seen links, queue, daily usage, bookkeeping
data/threads.json     storylines: rolling summary, open questions, entities
data/events.jsonl     one compact record per critiqued news item
data/critiques.jsonl  every critique, including the critic's stance (for consistency)
"""
import json
import os
import re
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from . import config

TZ = ZoneInfo(config.TIMEZONE)


def today():
    return datetime.now(TZ).strftime("%Y-%m-%d")


def iso(ts=None):
    return datetime.fromtimestamp(ts if ts is not None else time.time(), TZ).isoformat(timespec="seconds")


def slug(s):
    s = re.sub(r"[^a-z0-9]+", "-", str(s or "").lower()).strip("-")
    return "-".join(s.split("-")[:5])


class Store:
    def __init__(self, data_dir=None):
        self.dir = data_dir or config.DATA_DIR
        os.makedirs(self.dir, exist_ok=True)
        self.state = self._load_json("state.json", {})
        self.state.setdefault("seen", {})
        self.state.setdefault("queue", [])
        self.state.setdefault("usage", {})
        self.threads = self._load_json("threads.json", {})
        self.events = self._load_jsonl("events.jsonl")
        self.critiques = self._load_jsonl("critiques.jsonl")
        self._new_events, self._new_critiques = [], []

    # ------------------------------------------------------------ io
    def _p(self, name):
        return os.path.join(self.dir, name)

    def _load_json(self, name, default):
        try:
            with open(self._p(name), encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return default

    def _load_jsonl(self, name):
        try:
            with open(self._p(name), encoding="utf-8") as f:
                return [json.loads(l) for l in f if l.strip()]
        except FileNotFoundError:
            return []

    def save(self):
        if config.DRY_RUN:   # preview runs leave the memory untouched
            return
        cutoff = time.time() - 21 * 86400
        self.state["seen"] = {k: v for k, v in self.state["seen"].items() if v > cutoff}
        keep = {(datetime.now(TZ) - timedelta(days=d)).strftime("%Y-%m-%d") for d in range(3)}
        self.state["usage"] = {d: u for d, u in self.state["usage"].items() if d in keep}
        for name, obj in (("state.json", self.state), ("threads.json", self.threads)):
            tmp = self._p(name + ".tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(obj, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self._p(name))
        for name, rows in (("events.jsonl", self._new_events), ("critiques.jsonl", self._new_critiques)):
            if rows:
                with open(self._p(name), "a", encoding="utf-8") as f:
                    for r in rows:
                        f.write(json.dumps(r, ensure_ascii=False) + "\n")
                rows.clear()

    # ------------------------------------------------------------ usage budget
    def usage(self, provider):
        return self.state["usage"].get(today(), {}).get(provider, 0)

    def count_usage(self, provider):
        day = self.state["usage"].setdefault(today(), {})
        day[provider] = day.get(provider, 0) + 1

    # ------------------------------------------------------------ queue
    def enqueue(self, items):
        """Add unseen items to the queue. First run only queues the newest few."""
        first_run = not self.state.get("bootstrapped")
        fresh = [i for i in items if i["id"] not in self.state["seen"]]
        for i in fresh:
            self.state["seen"][i["id"]] = time.time()
        if first_run:
            fresh = sorted(fresh, key=lambda i: i["published"], reverse=True)[:config.BOOTSTRAP_QUEUE]
            self.state["bootstrapped"] = True
        for i in fresh:
            i["queued_at"] = time.time()
            i["tries"] = 0
            self.state["queue"].append(i)
        return len(fresh)

    def drop_stale(self):
        limit = time.time() - config.QUEUE_MAX_AGE_HOURS * 3600
        before = len(self.state["queue"])
        self.state["queue"] = [q for q in self.state["queue"]
                               if q["queued_at"] > limit and q.get("tries", 0) < config.MAX_TRIES]
        return before - len(self.state["queue"])

    def next_items(self):
        return sorted(self.state["queue"], key=lambda q: (not q.get("manual"), q["queued_at"]))

    def done(self, item_id):
        self.state["queue"] = [q for q in self.state["queue"] if q["id"] != item_id]

    # ------------------------------------------------------------ storylines
    def related_threads(self, text, n):
        """Cheap relevance: how many of a storyline's entities appear in the news text."""
        low = text.lower()
        scored = []
        for key, th in self.threads.items():
            ents = [e for e in th.get("entities", []) if len(e) > 1]
            hits = sum(1 for e in ents if re.search(r"(?<![a-z0-9])" + re.escape(e) + r"(?![a-z0-9])", low))
            if hits:
                scored.append((hits, th.get("updated", ""), key))
        scored.sort(reverse=True)
        return [k for _, _, k in scored[:n]]

    def recent_thread_list(self, n=50):
        ths = sorted(self.threads.values(), key=lambda t: t.get("updated", ""), reverse=True)[:n]
        return [(t["key"], t.get("title", "")) for t in ths]

    def thread_events(self, key, n):
        return [e for e in self.events if e.get("thread_key") == key][-n:]

    def thread_stances(self, key, n):
        return [c for c in self.critiques if c.get("thread_key") == key and c.get("stance")][-n:]

    def attach(self, key, title, entities):
        """Create the storyline if new, otherwise bump it. Returns the final key."""
        key = slug(key)
        if not key:
            return ""
        now = iso()
        th = self.threads.get(key)
        if th is None:
            th = self.threads[key] = {"key": key, "title": title or key, "entities": [], "summary": "",
                                      "open_questions": "", "summarized_at": "", "created": now,
                                      "updated": now, "events_count": 0}
        th["entities"] = list(dict.fromkeys(th["entities"] + entities))[:15]
        th["updated"] = now
        th["events_count"] = th.get("events_count", 0) + 1
        return key

    def add_event(self, ev):
        self.events.append(ev)
        self._new_events.append(ev)

    def add_critique(self, c):
        self.critiques.append(c)
        self._new_critiques.append(c)
