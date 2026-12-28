"""All settings in one place. Values come from GitHub Secrets / Variables (environment)."""
import os

def env(name, default=None, required=False):
    v = os.environ.get(name, default)
    if required and not v:
        raise SystemExit(f"Missing required setting: {name}")
    return v

# --- Blogger ---
BLOG_ID = env("BLOG_ID", "547752296303974213")
SITE_URL = env("SITE_URL", "https://www.bijlinews.com")
GOOGLE_CLIENT_ID = env("GOOGLE_CLIENT_ID")
GOOGLE_CLIENT_SECRET = env("GOOGLE_CLIENT_SECRET")
GOOGLE_REFRESH_TOKEN = env("GOOGLE_REFRESH_TOKEN")

# --- AI ---
# Groq (free): "groq" writes, "groq_alt" (a different model, same key) is the backup writer and the
# independent fact-checker, so the article is never checked by the model that wrote it.
GROQ_API_KEY = env("GROQ_API_KEY")          # your key (the active key is switched at run time)
# Groq keys used in turn, one run each: Friend 1 -> Friend 2 -> yours -> Friend 1 ...
GROQ_KEYS = [(label, key) for label, key in (
    ("Friend 1", env("GROQ_API_KEY_FRIEND1")),
    ("Friend 2", env("GROQ_API_KEY_FRIEND2")),
    ("Mine", env("GROQ_API_KEY")),
) if key]
OPENROUTER_API_KEY = env("OPENROUTER_API_KEY")
MISTRAL_API_KEY = env("MISTRAL_API_KEY")   # optional (Mistral's API is paid-only now)
GROQ_MODEL = env("GROQ_MODEL", "openai/gpt-oss-120b")
GROQ_ALT_MODEL = env("GROQ_ALT_MODEL", "llama-3.3-70b-versatile")
OPENROUTER_MODEL = env("OPENROUTER_MODEL", "nvidia/nemotron-3-ultra-550b-a55b:free")
MISTRAL_MODEL = env("MISTRAL_MODEL", "mistral-medium-latest")
WRITER = env("WRITER", "groq")            # who writes; the other Groq model is the backup
TRIAGE = env("TRIAGE", "groq")            # who picks topics every hour (Groq has the bigger daily limit)

# --- Cover photos (Unsplash, free) ---
UNSPLASH_ACCESS_KEY = env("UNSPLASH_ACCESS_KEY")

# --- AI cover images (Cloudflare Workers AI, free daily allowance) — tried before Unsplash ---
CF_ACCOUNT_ID = env("CF_ACCOUNT_ID")
CF_API_TOKEN = env("CF_API_TOKEN")
AI_IMAGES = env("AI_IMAGES", "1") == "1"
CF_IMAGE_MODEL = env("CF_IMAGE_MODEL", "@cf/black-forest-labs/flux-2-klein-4b")
CF_CHECK_MODEL = env("CF_CHECK_MODEL", "@cf/meta/llama-4-scout-17b-16e-instruct")   # the AI photo editor
MIN_IMAGE_SCORE = int(env("MIN_IMAGE_SCORE", "6"))   # 0-10: how well the image must fit the story

# --- Sharing on our own channels ---
TELEGRAM_BOT_TOKEN = env("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHANNEL = env("TELEGRAM_CHANNEL")       # e.g. @bijlinews (the bot must be an admin of it)

# --- Email (Gmail SMTP with an App Password) ---
SMTP_HOST = env("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = int(env("SMTP_PORT", "465"))
SMTP_USER = env("SMTP_USER")
SMTP_PASS = env("SMTP_PASS")
NOTIFY_TO = env("NOTIFY_TO")

# --- Behaviour ---
# "auto": publish when every check passes, otherwise drop the story (nothing is sent to Blogger).
# "draft": never publish; always save drafts (safe mode / testing).
PUBLISH_MODE = env("PUBLISH_MODE", "auto")
# Since 28 Dec 2026 nothing goes live by itself: a story that passes every check waits as a draft until it has been
# read and approved. HOLD=0 (environment) goes back to automatic publishing.
HOLD = env("HOLD", "1") == "1"
if HOLD:
    PUBLISH_MODE = "draft"
# Since 28 Dec 2026 the site is about electricity (बिजली): the articles are written and checked outside this robot and
# published in Blogger. The robot writes no general news and no शब्दकोश pages of its own any more (NEWS=1 turns that
# back on); it still makes the Web Story and the Telegram post of every live post with the label DESK_LABEL.
NEWS = env("NEWS", "0") == "1"
DESK_LABEL = env("DESK_LABEL", "बिजली")
MAX_WAITING = int(env("MAX_WAITING", "6"))    # so many drafts of the last days still waiting: write no more
DRY_RUN = env("DRY_RUN", "0") == "1"          # do everything except touch Blogger / send email
MAX_PER_RUN = int(env("MAX_PER_RUN", "1"))
# Few but very good stories (27 Dec 2026): never more than DAY_CAP a day, whatever MAX_PER_DAY in GitHub says
DAY_CAP = int(env("DAY_CAP", "4"))
MAX_PER_DAY = min(int(env("MAX_PER_DAY", "4")), DAY_CAP)
PACE = ((10, 1), (13, 2), (17, 3))            # before 10:00 at most 1 story, before 13:00 2, before 17:00 3, then all
MIN_TOPIC = int(env("MIN_TOPIC", "8"))        # 0-10: a topic below this is not written at all (editorial.triage)
SPORT_CAP = int(env("SPORT_CAP", "1"))        # sports stories a day
REPEAT_HOURS = int(env("REPEAT_HOURS", "72")) # the same event again only if something big changed
MIN_WORDS = int(env("MIN_WORDS", "200" if HOLD else "250"))      # shorter articles are never published (too thin to be useful)
MIN_TRAFFIC = int(env("MIN_TRAFFIC", "500"))   # Google Trends "approx traffic" threshold
TOP_STORIES = env("TOP_STORIES", "1") == "1"   # also use Google News top stories as topics
MIN_OUTLETS = int(env("MIN_OUTLETS", "3"))    # independent news outlets needed before writing
MIN_FULLTEXT = int(env("MIN_FULLTEXT", "2"))  # articles we could actually read in full
FIX_ROUNDS = int(env("FIX_ROUNDS", "2"))   # fact-check -> fix -> re-check rounds before the story is dropped
MIN_QUALITY = int(env("MIN_QUALITY", "7"))    # 1-10: language score a story needs to go live (editorial.quality)
RUN_MINUTES = int(env("RUN_MINUTES", "10"))   # no new story is started after this (GitHub stops the run at 25 minutes)
MIN_FACTS = int(env("MIN_FACTS", "6"))        # verified facts needed before writing
REPO = env("GITHUB_REPOSITORY", "")           # owner/repo, set automatically by GitHub Actions
STORIES_URL = env("STORIES_URL", "https://stories.bijlinews.com")  # Web Stories address (GitHub Pages custom domain)

# Labels the live theme reads. The writer must pick exactly one of these.
SECTIONS = ["भारत", "दुनिया", "बिजनेस", "शेयर बाजार", "टेक्नोलॉजी", "खेल", "मनोरंजन", "हेल्थ"]
TREND_LABEL = "ट्रेंडिंग"

# Focus: the bot writes only in these sections (a site that covers a few beats well earns Google's
# trust faster than one that covers everything). Comma-separated; must be names from SECTIONS.
ALLOWED_SECTIONS = [s.strip() for s in env("ALLOWED_SECTIONS", "भारत,बिजनेस,शेयर बाजार,खेल").split(",")
                    if s.strip() in SECTIONS] or SECTIONS

# FAQ box + FAQPage schema under each post. Google no longer shows FAQ rich results, and the identical
# box on every post makes the site look templated, so it is off unless SHOW_FAQ=1.
SHOW_FAQ = env("SHOW_FAQ", "0") == "1"

STATE_FILE = "state/state.json"
IMAGE_DIR = "images"
FONT_BOLD = env("FONT_BOLD", "fonts/Mukta-ExtraBold.ttf")
FONT_REGULAR = env("FONT_REGULAR", "fonts/Mukta-Medium.ttf")
