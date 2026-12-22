"""All tunable settings live here. Secrets come from environment variables (GitHub Secrets)."""
import os

# ---------------------------------------------------------------- telegram
# The critic comments under every post of the main channel. Telegram copies each channel post
# into the linked discussion group; the bot replies to that copy, which shows up as a comment.
TELEGRAM_CHANNEL = os.getenv("TELEGRAM_CHANNEL") or "@Techpressoo"   # main channel
TELEGRAM_GROUP = os.getenv("TELEGRAM_GROUP") or "@TechPreso"         # its discussion group
MIN_POST_CHARS = 60          # shorter posts (stickers, one-liners) are not critiqued
SKIP_MARKERS = ["#تبلیغ", "#تبلیغات", "#ad", "#sponsored", "#اطلاعیه"]   # never critique these posts

# ---------------------------------------------------------------- feeds (not used any more)
# Kept only for source names; the critic now reads the channel posts instead of RSS.
FEEDS = [
    ("https://the-decoder.com/feed/", "news"),
    ("https://www.engadget.com/category/ai/feed/", "news"),
    ("https://www.technologyreview.com/topic/artificial-intelligence/feed/", "news"),
    ("https://www.testingcatalog.com/rss/", "news"),
    ("https://openai.com/news/rss.xml", "lab"),
    ("https://deepmind.google/blog/rss.xml", "lab"),
    ("https://blog.google/innovation-and-ai/technology/ai/rss/", "lab"),
    ("https://raw.githubusercontent.com/alan-turing-institute/ai-rss-feeds/refs/heads/main/feeds/anthropic-news.xml", "lab"),
    ("https://raw.githubusercontent.com/alan-turing-institute/ai-rss-feeds/refs/heads/main/feeds/claude-blog.xml", "lab"),
    ("https://qwenlm.github.io/blog/index.xml", "lab"),
    ("https://cursor.com/changelog/rss.xml", "lab"),
]

MAX_AGE_HOURS = 168          # ignore feed items older than 7 days (mirror re-emits)
BOOTSTRAP_QUEUE = 3          # on the very first run, critique only the newest N items
QUEUE_MAX_AGE_HOURS = 24     # posts waiting longer than this are dropped as stale
MAX_TRIES = 3                # per item, before it is dropped

# ---------------------------------------------------------------- pacing
MAX_PER_RUN = 3              # critiques per run (the workflow runs every 20 minutes)
NIGHTLY_MAX_THREADS = 8      # storyline summaries rewritten per night
TIMEZONE = "Asia/Tehran"
NIGHTLY_HOUR = 23            # nightly summary + report after this local hour

# ---------------------------------------------------------------- free-tier budgets
# Daily caps are kept BELOW the published free limits on purpose.
# min_interval = seconds between two calls to the same provider (per-minute limits).
PROVIDERS = {
    "gemini-flash":      {"daily_cap": 18,  "min_interval": 13},
    "gemini-flash-2":    {"daily_cap": 18,  "min_interval": 13},   # previous Flash, used when the newest is overloaded
    "gemini-flash-lite": {"daily_cap": 300, "min_interval": 13},
    "groq":              {"daily_cap": 150, "min_interval": 35},
    "openrouter":        {"daily_cap": 45,  "min_interval": 5},
}
CRITIC_CHAIN = ["gemini-flash", "gemini-flash-2", "groq", "openrouter"]   # no Flash-Lite: if every Flash is busy, the post waits
SUMMARY_CHAIN = ["gemini-flash-lite", "groq", "openrouter"]

# Optional model overrides. Empty = pick automatically from the provider's model list.
GEMINI_FLASH_MODEL = os.getenv("GEMINI_FLASH_MODEL", "")
GEMINI_FLASH2_MODEL = os.getenv("GEMINI_FLASH2_MODEL", "")
GEMINI_LITE_MODEL = os.getenv("GEMINI_LITE_MODEL", "")
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
OPENROUTER_MODEL = os.getenv("OPENROUTER_MODEL", "")

# ---------------------------------------------------------------- prompt budget
ARTICLE_MAX_CHARS = 6000     # keeps each critique well under free per-minute token limits
RELATED_THREADS = 3
RECENT_EVENTS_PER_THREAD = 6
STANCES_PER_THREAD = 4

# ---------------------------------------------------------------- secrets
GEMINI_API_KEY = os.getenv("CRITIC_GEMINI_API_KEY", "")
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_ALERT_CHAT_ID = os.getenv("TELEGRAM_ALERT_CHAT_ID", "")   # optional: errors + nightly report
CUSTOM_EMOJI_IDS = os.getenv("CUSTOM_EMOJI_IDS", "")   # optional: "🙄=id,🔥=id" premium emoji ids

DRY_RUN = os.getenv("DRY_RUN", "") == "1"   # print messages instead of sending them
DATA_DIR = os.getenv("CRITIC_DATA_DIR", os.path.join(os.path.dirname(os.path.dirname(__file__)), "data"))
