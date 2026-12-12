"""Links the first mention of a glossary term in an article to its explainer page (शब्दकोश).

At most MAX_LINKS links per article, one per page, never inside an existing link, a heading or a script.
Link targets = the hand-made pages in explainers.json + every live page the robot made (shabdkosh.py reads
them from the blog each run and passes them in with set_live)."""
import json
import os
import re

MAX_LINKS = 4
SITE = "https://www.bijlinews.com"
_PATH = os.path.join(os.path.dirname(__file__), "explainers.json")
_DEV = "ऀ-ॿ"   # Devanagari block (letters and vowel signs)


_LIVE = {}   # url -> [terms] of the robot's live शब्दकोश pages, filled by shabdkosh.live_map()


def set_live(pages):
    _LIVE.clear()
    _LIVE.update(pages or {})


def _load():
    try:
        with open(_PATH, encoding="utf-8") as f:
            data = json.load(f)
    except (FileNotFoundError, ValueError):
        data = {}
    for url, terms in _LIVE.items():
        if url not in data:
            data[url] = terms
    return data


def _pattern(term):
    # whole words only: no letter/vowel sign glued on either side (so "IPO" won't match inside "IPOs")
    return re.compile(rf"(?<![A-Za-z0-9{_DEV}])({re.escape(term)})(?![A-Za-z0-9{_DEV}])")


def link_terms(body_html, pages=None, skip_url=None):
    pages = _load() if pages is None else pages
    pages = {u: t for u, t in pages.items() if u != skip_url}
    terms = sorted(((t, url) for url, ts in pages.items() for t in ts), key=lambda x: -len(x[0]))
    parts = re.split(r"(<[^>]+>)", body_html or "")
    used, skip_depth, n = set(), 0, 0
    for i, part in enumerate(parts):
        if part.startswith("<"):
            tag = re.match(r"</?\s*([a-zA-Z0-9]+)", part)
            name = tag.group(1).lower() if tag else ""
            if name in ("a", "h1", "h2", "h3", "h4", "strong", "script", "style", "summary"):
                skip_depth += -1 if part.startswith("</") else 1
                skip_depth = max(skip_depth, 0)
            continue
        if skip_depth or n >= MAX_LINKS or not part.strip():
            continue
        for term, url in terms:
            if url in used or n >= MAX_LINKS:
                continue
            m = _pattern(term).search(part)
            if not m:
                continue
            href = url if url.startswith("http") else SITE + url
            part = part[:m.start()] + f'<a href="{href}">{m.group(1)}</a>' + part[m.end():]
            used.add(url)
            n += 1
            break   # one link per text piece keeps the HTML simple; later pieces can take the next term
        parts[i] = part
    return "".join(parts)
