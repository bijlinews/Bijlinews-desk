"""Share each published story on our own channels. Never breaks the run.

Telegram channel: a bot (made with @BotFather) that is an admin of the channel posts the cover image,
the headline, the 30-second summary and the link.
Settings: secret TELEGRAM_BOT_TOKEN, variable TELEGRAM_CHANNEL (e.g. @bijlinews).

Test by hand: python -m pipeline.social test   (shares the newest post on the site)"""
import html
import sys

import requests

from . import config


def _telegram(title, summary, url, image_url, section=""):
    token, chat = config.TELEGRAM_BOT_TOKEN, config.TELEGRAM_CHANNEL
    if config.DRY_RUN or not (token and chat):
        print("  (telegram not set up)" if not (token and chat) else "  (dry run: telegram not sent)")
        return False
    e = html.escape
    bullets = "\n".join(f"• {e(str(b))}" for b in (summary or [])[:3] if str(b).strip())
    tag = f"#{section.replace(' ', '_')} " if section else ""
    caption = f"⚡ <b>{e(title)}</b>\n\n{bullets}\n\n👉 पूरी खबर: {e(url)}\n{tag}#बिजली_न्यूज़"
    if len(caption) > 1024:                      # Telegram's limit for a photo caption
        caption = f"⚡ <b>{e(title)}</b>\n\n👉 पूरी खबर: {e(url)}"
    base = f"https://api.telegram.org/bot{token}"
    try:
        r = None
        if image_url:
            r = requests.post(f"{base}/sendPhoto", timeout=30,
                              data={"chat_id": chat, "photo": image_url, "caption": caption, "parse_mode": "HTML"})
        if r is None or not r.ok:              # no image, or Telegram could not fetch it: text post with preview
            r = requests.post(f"{base}/sendMessage", timeout=30,
                              data={"chat_id": chat, "text": caption, "parse_mode": "HTML"})
        if r.ok:
            print("  shared on Telegram")
            return True
        print(f"  ! Telegram failed: HTTP {r.status_code} {r.text[:150]}")
    except Exception as ex:  # noqa: BLE001
        print(f"  ! Telegram failed: {ex}")
    return False


def share(article, url, image_url, section=""):
    """Called after a story goes live (published by the robot, or your approved draft)."""
    try:
        _telegram(article.get("title_hi", ""), article.get("summary") or [], url, image_url, section)
    except Exception as ex:  # noqa: BLE001
        print(f"  ! sharing failed: {ex}")


if __name__ == "__main__" and sys.argv[1:] == ["test"]:
    import re
    feed = requests.get(f"{config.SITE_URL}/feeds/posts/default?alt=json&max-results=1", timeout=30).json()
    e0 = feed["feed"]["entry"][0]
    link = next(l["href"] for l in e0["link"] if l["rel"] == "alternate")
    content = e0["content"]["$t"]
    img = re.search(r'bn-branded"><img src="([^"]+)"', content) or re.search(r'<img src="([^"]+)"', content)
    summ = re.findall(r"<li>(.*?)</li>", content.split("<!--more-->")[0])[:3]
    ok = _telegram(e0["title"]["$t"], [re.sub(r"<[^>]+>", "", s) for s in summ], link, img.group(1) if img else "")
    sys.exit(0 if ok else 1)
