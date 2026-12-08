"""Move cover images from GitHub (jsDelivr) to Blogger's own image hosting.

The Blogger API cannot upload images, so it works with one manual step:
1) every new post's cover is added to a queue (state["img_queue"]);
2) once a day (images.yml) the editor gets an email with the waiting images attached;
3) the editor uploads them, all at once, into the draft "📷 Image store" in Blogger (Insert image);
4) on its next run the robot finds each uploaded image in that draft by comparing the pictures themselves
   (so Blogger renaming files doesn't matter) and switches the post to the Blogger address.
Posts keep working with the GitHub address until then.

Run by hand: python -m pipeline.imagestore email | swap"""
import datetime as dt
import html
import io
import os
import re
import smtplib
import sys
from email.mime.application import MIMEApplication
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import requests
from PIL import Image

from . import blogger, config

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
STORE_LABEL = "image-store"
STORE_TITLE = "📷 Image store (do not publish)"
BLOGGER_IMG = re.compile(r'(?:src|href)="(https://(?:blogger\.googleusercontent\.com|\d\.bp\.blogspot\.com)/[^"]+)"')


def queue(st, file, url, post_id, title):
    if not (post_id and file and os.path.exists(file)):
        return
    st.setdefault("img_queue", []).append({"file": file, "url": url, "post_id": post_id, "title": title,
                                           "date": dt.datetime.now(IST).strftime("%Y-%m-%d"), "done": ""})


def pending(st):
    return [q for q in st.get("img_queue", []) if not q.get("done") and os.path.exists(q["file"])]


def _dhash(im):
    g = im.convert("L").resize((9, 8), Image.LANCZOS)
    px = list(g.getdata())
    return sum(1 << i for i in range(64) if px[(i // 8) * 9 + i % 8] > px[(i // 8) * 9 + i % 8 + 1])


def _sized(url, size):
    """Blogger image address at a given size (both address styles)."""
    if re.search(r"/s\d+(-[a-z0-9-]+)?/[^/]+$", url) or re.search(r"/w\d+-h\d+[^/]*/[^/]+$", url):
        return re.sub(r"/(s\d+|w\d+-h\d+)[^/]*/([^/]+)$", rf"/{size}/\2", url)
    if "=" in url.rsplit("/", 1)[-1]:
        return url.rsplit("=", 1)[0] + "=" + size
    return url


def _store(bl, create=True):
    r = requests.get(bl.base, headers=bl.h, timeout=60,
                     params={"status": "draft", "labels": STORE_LABEL, "fetchBodies": "true", "maxResults": 5})
    r.raise_for_status()
    items = r.json().get("items", [])
    if items:
        return items[0]
    if not create:
        return None
    body = ("<p>यह ड्राफ्ट सिर्फ तस्वीरें रखने के लिए है — इसे कभी Publish न करें। "
            "रोज़ के ईमेल में आई तस्वीरें यहाँ Insert image से एक साथ अपलोड करें और Update/Save दबाएँ।</p>")
    r = requests.post(bl.base, headers=bl.h, params={"isDraft": "true"}, timeout=60,
                      json={"title": STORE_TITLE, "content": body, "labels": [STORE_LABEL]})
    r.raise_for_status()
    return r.json()


def _edit_url(post):
    return f"https://www.blogger.com/blog/post/edit/{config.BLOG_ID}/{post['id']}"


def swap(st, save=None):
    """Switch posts to Blogger-hosted images found in the Image store draft. Never breaks the run."""
    todo = pending(st)
    if not todo:
        return 0
    try:
        bl = blogger.Blogger()
        store = _store(bl, create=False)
        if not store:
            return 0
        urls = list(dict.fromkeys(BLOGGER_IMG.findall(store.get("content", ""))))
        if not urls:
            return 0
        ours = {}
        for q in todo:
            try:
                ours[q["file"]] = _dhash(Image.open(q["file"]))
            except Exception:  # noqa: BLE001
                pass
        found, moved = {}, 0
        for u in urls:
            try:
                im = Image.open(io.BytesIO(requests.get(_sized(u, "s400"), timeout=30).content))
            except Exception:  # noqa: BLE001
                continue
            h = _dhash(im)
            for f, hv in ours.items():
                if f not in found and bin(h ^ hv).count("1") <= 6:
                    found[f] = _sized(u, "s1600")
                    break
        for q in todo:
            new = found.get(q["file"])
            if not new:
                continue
            r = requests.get(f"{bl.base}/{q['post_id']}", headers=bl.h, timeout=60)
            if r.status_code == 404:
                q["done"] = "post deleted"
                continue
            r.raise_for_status()
            content = r.json().get("content", "")
            if q["url"] in content:
                r = requests.patch(f"{bl.base}/{q['post_id']}", headers=bl.h, timeout=60,
                                   json={"content": content.replace(q["url"], new)})
                r.raise_for_status()
            q["done"] = dt.datetime.now(IST).strftime("%Y-%m-%d")
            q["blogger_url"] = new
            moved += 1
            print(f"  image moved to Blogger: {q['title'][:60]}")
        cutoff = (dt.datetime.now(IST) - dt.timedelta(days=30)).strftime("%Y-%m-%d")
        st["img_queue"] = [q for q in st.get("img_queue", []) if not q.get("done") or q["done"] >= cutoff
                           or not q["done"][:1].isdigit()]
        if moved and save:
            save()
        return moved
    except Exception as e:  # noqa: BLE001
        print(f"  ! moving images to Blogger failed: {e}")
        return 0


def email(st):
    """Daily email with the images still waiting to be uploaded."""
    todo = pending(st)
    if not todo:
        print("No images waiting.")
        return
    if config.DRY_RUN or not (config.SMTP_USER and config.SMTP_PASS and config.NOTIFY_TO):
        print(f"(email not sent) {len(todo)} images waiting")
        return
    store = _store(blogger.Blogger())
    msg = MIMEMultipart()
    msg["Subject"] = f"📷 Blogger पर तस्वीरें डालें ({len(todo)})"
    msg["From"] = f"Bijli News Bot <{config.SMTP_USER}>"
    msg["To"] = config.NOTIFY_TO
    size, attached, rows = 0, 0, []
    for q in todo:
        data = open(q["file"], "rb").read()
        if attached >= 40 or size + len(data) > 18_000_000:
            break
        part = MIMEApplication(data, _subtype="jpeg")
        part.add_header("Content-Disposition", "attachment", filename=os.path.basename(q["file"]))
        msg.attach(part)
        size += len(data)
        attached += 1
        rows.append(f"<li>{html.escape(q['title'])} <span style='color:#888'>({q['date']})</span></li>")
    more = len(todo) - attached
    body = f"""<div style="font-family:Arial,sans-serif;max-width:640px">
<p style="font-size:16px;font-weight:700">आज {attached} तस्वीरें Blogger पर डालनी हैं (लगभग 2 मिनट)</p>
<ol><li>इस ईमेल की सभी तस्वीरें डाउनलोड करें।</li>
<li><a href="{_edit_url(store)}" style="background:#FFD000;color:#111;padding:6px 12px;border-radius:6px;text-decoration:none">📷 Image store ड्राफ्ट खोलें</a></li>
<li>Insert image → Upload from computer → सारी तस्वीरें एक साथ चुनें → Select/Insert, फिर <b>Update/Save</b> दबाएँ।
<b>Publish न दबाएँ।</b></li></ol>
<p>बाकी काम रोबोट अगले रन में खुद करेगा: हर खबर की तस्वीर Blogger वाले पते पर बदल जाएगी।</p>
<ul>{''.join(rows)}</ul>
{f'<p>{more} और तस्वीरें अगले ईमेल में आएँगी।</p>' if more > 0 else ''}</div>"""
    msg.attach(MIMEText(body, "html", "utf-8"))
    with smtplib.SMTP_SSL(config.SMTP_HOST, config.SMTP_PORT, timeout=60) as s:
        s.login(config.SMTP_USER, config.SMTP_PASS)
        s.send_message(msg)
    print(f"Email sent: {attached} images")


if __name__ == "__main__":
    import json
    with open(config.STATE_FILE, encoding="utf-8") as f:
        state = json.load(f)
    if sys.argv[1:] == ["email"]:
        email(state)
    elif sys.argv[1:] == ["swap"]:
        print(swap(state), "moved")
        with open(config.STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=1)
