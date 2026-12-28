"""Blogger API v3: create a post, keep an English permalink, show a Hindi title.

Blogger makes a post's URL from its title at the moment it is first published and keeps only English
letters and digits, so a Hindi title gives URLs like "5-8.html" or "blog-post.html". Therefore:
- published by the robot: published under the English slug as title, then renamed to Hindi;
- held as a draft: the draft KEEPS the English slug as its title (the Hindi headline is stored in the post as
  <!--bn-title:...-->), so even Blogger's own Publish button gives the right URL; fix_titles() then puts the
  Hindi title back on the next run."""
import html as _html
import re

import requests

from . import config

BASE = "https://www.googleapis.com/blogger/v3/blogs/{blog}/posts"


def _token():
    r = requests.post("https://oauth2.googleapis.com/token", data={
        "client_id": config.GOOGLE_CLIENT_ID,
        "client_secret": config.GOOGLE_CLIENT_SECRET,
        "refresh_token": config.GOOGLE_REFRESH_TOKEN,
        "grant_type": "refresh_token",
    }, timeout=30)
    r.raise_for_status()
    return r.json()["access_token"]


class Blogger:
    def __init__(self):
        self.h = {"Authorization": f"Bearer {_token()}"}
        self.base = BASE.format(blog=config.BLOG_ID)

    def create(self, slug_title, hindi_title, html, labels, publish):
        """Blogger builds the URL from the title at publish time, so we publish with the
        English slug as the title and then rename the post to its Hindi title (URL stays)."""
        r = requests.post(self.base, headers=self.h, params={"isDraft": "true"},
                          json={"title": slug_title, "content": html, "labels": labels}, timeout=60)
        r.raise_for_status()
        post = r.json()
        if publish:
            r = requests.post(f"{self.base}/{post['id']}/publish", headers=self.h, timeout=60)
            r.raise_for_status()
            r = requests.patch(f"{self.base}/{post['id']}", headers=self.h,
                               json={"title": hindi_title}, timeout=60)
            r.raise_for_status()
            post = r.json()
        # a draft keeps the English slug as its title until it is published (see the module note)
        post["edit_url"] = f"https://www.blogger.com/blog/post/edit/{config.BLOG_ID}/{post['id']}"
        return post

    def approved_drafts(self):
        """Drafts the editor approved by adding the label 'publish' (or 'पब्लिश')."""
        out = []
        for lab in ("publish", "पब्लिश"):
            r = requests.get(self.base, headers=self.h, timeout=60,
                             params={"status": "draft", "labels": lab, "fetchBodies": "true", "maxResults": 20})
            r.raise_for_status()
            out += [p for p in r.json().get("items", []) if p["id"] not in {x["id"] for x in out}]
        return out

    def publish_with_slug(self, post, slug_title):
        """Publish an approved draft so its URL comes from the English slug, then restore the Hindi title."""
        hindi = hindi_title(post)
        labels = [l for l in post.get("labels", []) if l.strip().lower() not in ("publish", "पब्लिश")]
        r = requests.patch(f"{self.base}/{post['id']}", headers=self.h, timeout=60,
                           json={"title": slug_title, "labels": labels})
        r.raise_for_status()
        r = requests.post(f"{self.base}/{post['id']}/publish", headers=self.h, timeout=60)
        r.raise_for_status()
        r = requests.patch(f"{self.base}/{post['id']}", headers=self.h, timeout=60, json={"title": hindi})
        r.raise_for_status()
        return r.json()

    def recent_titles(self, n=40):
        r = requests.get(self.base, headers=self.h,
                         params={"maxResults": n, "fetchBodies": "true", "status": ["live", "draft"]}, timeout=60)
        r.raise_for_status()
        return [(hindi_title(p), p.get("published") or p.get("updated") or "", p.get("labels") or [])
                for p in r.json().get("items", [])]

    def get(self, post_id):
        """One post, live or draft; None if it was deleted."""
        r = requests.get(f"{self.base}/{post_id}", headers=self.h, timeout=60, params={"view": "ADMIN", "fetchBody": "true"})
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return r.json()

    def live_posts(self, n=40):
        r = requests.get(self.base, headers=self.h, timeout=60,
                         params={"maxResults": n, "fetchBodies": "true", "status": "live"})
        r.raise_for_status()
        return r.json().get("items", [])

    def fix_titles(self, n=25):
        """Live posts that still carry their English slug as title (a held draft published with Blogger's own
        Publish button) get their Hindi title back. Returns the posts fixed."""
        r = requests.get(self.base, headers=self.h, timeout=60,
                         params={"maxResults": n, "fetchBodies": "true", "status": "live"})
        r.raise_for_status()
        fixed = []
        for p in r.json().get("items", []):
            hindi = hindi_title(p)
            if hindi and p.get("title", "").strip() != hindi:
                rr = requests.patch(f"{self.base}/{p['id']}", headers=self.h, timeout=60, json={"title": hindi})
                rr.raise_for_status()
                fixed.append(rr.json())
        return fixed


def hindi_title(post):
    """The Hindi headline stored in the post (<!--bn-title:...-->), else the post's title."""
    m = re.search(r"<!--bn-title:(.*?)-->", post.get("content") or "", re.S)
    t = _html.unescape(m.group(1)).strip() if m else ""
    return t or post.get("title", "")
