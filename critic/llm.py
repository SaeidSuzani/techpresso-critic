"""Free-tier model router: Gemini -> Groq -> OpenRouter, with daily budgets and pacing."""
import json
import re
import time
import urllib.error
import urllib.request

from . import config

GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
GROQ_BASE = "https://api.groq.com/openai/v1"
OPENROUTER_BASE = "https://openrouter.ai/api/v1"


class QuotaError(Exception):
    """429 / quota exhausted: skip this provider for the rest of the run."""


class ProviderError(Exception):
    """Anything else (bad model, 5xx, timeout, blocked output)."""


class AllProvidersFailed(Exception):
    pass


def _http(url, body=None, headers=None, timeout=120):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **(headers or {})},
                                 method="POST" if data else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:300]
        if e.code == 429:
            raise QuotaError(f"429 {detail}")
        raise ProviderError(f"HTTP {e.code} {detail}")
    except Exception as e:
        raise ProviderError(str(e))


# ------------------------------------------------------------------ model discovery
def _version(name):
    m = re.search(r"gemini-(\d+(?:\.\d+)?)", name)
    return float(m.group(1)) if m else 0.0


def discover_gemini(api_key):
    """Pick the newest stable Flash, the previous Flash (backup when the newest is overloaded)
    and the newest Flash-Lite that this key can use."""
    flash, flash2, lite = config.GEMINI_FLASH_MODEL, config.GEMINI_FLASH2_MODEL, config.GEMINI_LITE_MODEL
    if flash and flash2 and lite:
        return flash, flash2, lite
    try:
        res = _http(f"{GEMINI_BASE}/models?pageSize=1000", headers={"x-goog-api-key": api_key}, timeout=30)
    except Exception:
        return flash or "gemini-flash-latest", flash2, lite or "gemini-flash-lite-latest"
    names = [m["name"].removeprefix("models/") for m in res.get("models", [])
             if "generateContent" in m.get("supportedGenerationMethods", [])]
    flashes = sorted([n for n in names if re.fullmatch(r"gemini-\d+(\.\d+)?-flash", n)], key=_version, reverse=True)
    lites = sorted([n for n in names if re.fullmatch(r"gemini-\d+(\.\d+)?-flash-lite", n)], key=_version, reverse=True)
    flash = flash or (flashes[0] if flashes else "gemini-flash-latest")
    flash2 = flash2 or next((n for n in flashes if n != flash), "")
    return flash, flash2, lite or (lites[0] if lites else "gemini-flash-lite-latest")


# strongest multilingual free models first; Google-hosted ones last (they share Gemini's overload)
PREFERRED_FREE = ["glm", "nemotron-3-ultra", "deepseek", "qwen", "nemotron-3.5-super", "llama-3.3-70b",
                  "gpt-oss", "gemma-4-31b", "gemma", "mistral"]
SKIP_FREE = ("~", "toolcall", "1.7b", "nano", "lightning", "flint")


def discover_openrouter(api_key):
    """Return up to 4 free models to try in order (each one can be rate-limited on its own)."""
    if config.OPENROUTER_MODEL:
        return [m.strip() for m in config.OPENROUTER_MODEL.split(",") if m.strip()]
    try:
        res = _http(f"{OPENROUTER_BASE}/models", headers={"Authorization": f"Bearer {api_key}"}, timeout=30)
    except Exception:
        return []
    free = [m["id"] for m in res.get("data", []) if m.get("id", "").endswith(":free")
            and (m.get("context_length") or 0) >= 32000
            and not any(x in m["id"] for x in SKIP_FREE)]
    picked = []
    for fam in PREFERRED_FREE:
        picked += [i for i in free if fam in i and i not in picked]
    picked += [i for i in free if i not in picked]
    return picked[:4]


# ------------------------------------------------------------------ providers
class Provider:
    def __init__(self, name, kind, model, api_key, base, fallbacks=()):
        self.name, self.kind, self.model, self.api_key, self.base = name, kind, model, api_key, base
        self.fallbacks = [m for m in fallbacks if m != model]
        self.last_call = 0.0

    def call(self, prompt, temperature):
        """Try the main model, then each fallback model on rate-limit / overload."""
        models = [self.model] + self.fallbacks
        for i, model in enumerate(models):
            try:
                text = self._call(model, prompt, temperature)
                if i:  # remember the model that answered
                    self.model, self.fallbacks = model, [m for m in models if m != model]
                return text
            except (QuotaError, ProviderError) as e:
                if i == len(models) - 1:
                    raise
                print(f"  {self.name}: {model} failed ({str(e)[:80]}), trying {models[i + 1]}")

    def _call(self, model, prompt, temperature):
        wait = config.PROVIDERS[self.name]["min_interval"] - (time.time() - self.last_call)
        if wait > 0:
            time.sleep(wait)
        self.last_call = time.time()
        if self.kind == "gemini":
            res = _http(f"{self.base}/models/{model}:generateContent",
                        {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
                         "generationConfig": {"temperature": temperature, "maxOutputTokens": 8192,
                                              "responseMimeType": "application/json"}},
                        {"x-goog-api-key": self.api_key})
            cands = res.get("candidates") or []
            if not cands:
                raise ProviderError(f"no candidates: {str(res.get('promptFeedback'))[:200]}")
            parts = (cands[0].get("content") or {}).get("parts") or []
            text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        else:
            body = {"model": model, "messages": [{"role": "user", "content": prompt}],
                    "temperature": temperature, "max_tokens": 8192}
            if "gpt-oss" in model and self.name == "groq":
                body["reasoning_effort"] = "low"
            headers = {"Authorization": f"Bearer {self.api_key}"}
            if self.name == "openrouter":
                headers["X-Title"] = "TechPresso Critic"
            res = _http(f"{self.base}/chat/completions", body, headers)
            text = ((res.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        if not text.strip():
            raise ProviderError("empty reply")
        return text


class Router:
    def __init__(self, store):
        self.store = store
        self.providers = {}
        self.exhausted = set()
        if config.GEMINI_API_KEY:
            flash, flash2, lite = discover_gemini(config.GEMINI_API_KEY)
            self.providers["gemini-flash"] = Provider("gemini-flash", "gemini", flash, config.GEMINI_API_KEY, GEMINI_BASE)
            if flash2:
                self.providers["gemini-flash-2"] = Provider("gemini-flash-2", "gemini", flash2, config.GEMINI_API_KEY, GEMINI_BASE)
            self.providers["gemini-flash-lite"] = Provider("gemini-flash-lite", "gemini", lite, config.GEMINI_API_KEY, GEMINI_BASE)
        if config.GROQ_API_KEY:
            self.providers["groq"] = Provider("groq", "openai", config.GROQ_MODEL, config.GROQ_API_KEY, GROQ_BASE)
        if config.OPENROUTER_API_KEY:
            models = discover_openrouter(config.OPENROUTER_API_KEY)
            if models:
                self.providers["openrouter"] = Provider("openrouter", "openai", models[0], config.OPENROUTER_API_KEY,
                                                        OPENROUTER_BASE, fallbacks=models[1:])

    def describe(self):
        return ", ".join(f"{k}={'|'.join([p.model] + p.fallbacks)}" for k, p in self.providers.items()) \
            or "no providers configured"

    def available(self, chain):
        return [n for n in chain if n in self.providers and n not in self.exhausted
                and self.store.usage(n) < config.PROVIDERS[n]["daily_cap"]]

    def complete(self, chain, prompt, temperature=0.5, validate=None):
        """Try each provider in order. `validate(text)` returns parsed output or raises ValueError."""
        errors = []
        for name in self.available(chain):
            p = self.providers[name]
            for attempt in range(3):
                try:
                    text = p.call(prompt, temperature)
                    self.store.count_usage(name)
                    return (validate(text) if validate else text), f"{name} ({p.model})"
                except QuotaError as e:
                    self.exhausted.add(name)
                    errors.append(f"{name}: quota ({e})")
                    break
                except (ProviderError, ValueError) as e:
                    msg = str(e)
                    errors.append(f"{name}: {msg[:160]}")
                    # overloaded / server error: one short retry, then move on to the next model
                    busy = any(c in msg for c in ("HTTP 503", "HTTP 500", "HTTP 502", "timed out"))
                    if attempt == 2 or (busy and attempt == 1):
                        break
                    time.sleep(15 if busy else 5)
        raise AllProvidersFailed("; ".join(errors) or "no provider has budget left today")


def parse_json(text):
    """Pull the first JSON object out of a model reply (handles ```json fences and stray prose)."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    s, e = text.find("{"), text.rfind("}")
    if s < 0 or e <= s:
        raise ValueError("no JSON object in reply")
    try:
        return json.loads(text[s:e + 1])
    except json.JSONDecodeError as err:
        raise ValueError(f"bad JSON: {err}")
