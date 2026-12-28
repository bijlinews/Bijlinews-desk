"""शब्दकोश robot: one new Hindi explainer page a day (like iccbiznews' glossary), on a term people really look up.
Terms come from our published stories (remember) and from terms.json; the one with the most Wikipedia readers in the
last 30 days goes first. Each page is added to the hub page /p/shabdkosh.html and linked in the story that used it.

Safety: every number on a page must appear in the sources, English names must appear in the sources, a second
AI model reviews the page against the sources, and a page under MIN_WORDS words is not published.

Every robot page carries <!--bn-gx-robot--> and <!--bn-terms:a|b|c-->; live_map() reads those from the blog,
so new pages are linked from new stories automatically (no list to update by hand)."""
import datetime as dt
import html as H
import json
import os
import re
import time

import requests

from . import blogger, config, descriptions, explainers, factcheck, llm, notify, search

MAX_PER_DAY = 1
TRIES = 3          # terms tried a day before giving up until tomorrow
MIN_VIEWS = 2000   # a story's term needs this many Wikipedia readers in 30 days, or nobody is looking for it
_SEEDS = os.path.join(os.path.dirname(__file__), "terms.json")
MIN_WORDS = 450
FIXES = 3          # fix rounds before a page is given up
HUB = "/p/shabdkosh.html"
SITE = "https://www.bijlinews.com"
RED = "#B00014"
CATEGORIES = ["पैसा और बैंक", "अर्थव्यवस्था और टैक्स", "शेयर बाज़ार", "निवेश", "सरकार और सुरक्षा",
              "कानून और अदालत", "राजनीति और चुनाव", "विज्ञान और तकनीक", "खेल", "दुनिया", "शिक्षा और नौकरी"]
SKIP_DOMAINS = ("youtube.", "facebook.", "instagram.", "twitter.", "x.com", "quora.", "pinterest.", "reddit.",
                "linkedin.", "bijlinews.", "scribd.", "slideshare.", "grokipedia.")
TRUSTED = (".gov.in", ".nic.in", "rbi.org.in", "sebi.gov.in", "wikipedia.org", "britannica.com", "un.org",
           "who.int", "imf.org", "worldbank.org", "icc-cricket.com", "olympics.com")


def _today():
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))).strftime("%Y-%m-%d")


def _hi_date():
    d = dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30)))
    months = ["जनवरी", "फरवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त", "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर"]
    return f"{d.day} {months[d.month - 1]} {d.year}"


def _norm(t):
    return re.sub(r"[\s\-–—_.,:;'\"()]+", " ", str(t or "").lower()).strip()


# ---------------------------------------------------------------- blog pages
class Pages:
    def __init__(self):
        self.h = {"Authorization": f"Bearer {blogger._token()}"}
        self.base = f"https://www.googleapis.com/blogger/v3/blogs/{config.BLOG_ID}/pages"

    def all(self):
        r = requests.get(self.base, headers=self.h, timeout=60,
                         params={"status": "live", "fetchBodies": "true", "maxResults": 200})
        r.raise_for_status()
        return r.json().get("items", [])

    def get(self, page_id):
        r = requests.get(f"{self.base}/{page_id}", headers=self.h, timeout=60, params={"view": "ADMIN"})
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return r.json()

    def draft(self, slug_words, content):
        """A page that waits for approval. It keeps its English words as title, so publishing gives the right URL."""
        r = requests.post(self.base, headers=self.h, params={"isDraft": "true"}, timeout=60,
                          json={"title": slug_words, "content": content})
        r.raise_for_status()
        return r.json()

    def rename(self, page_id, title):
        r = requests.patch(f"{self.base}/{page_id}", headers=self.h, json={"title": title}, timeout=60)
        r.raise_for_status()
        return r.json()

    def publish(self, slug_words, title, content):
        """Same trick as posts: Blogger makes the URL from the title, so publish under English words, then rename."""
        r = requests.post(self.base, headers=self.h, params={"isDraft": "false"}, timeout=60,
                          json={"title": slug_words, "content": content})
        r.raise_for_status()
        page = r.json()
        r = requests.patch(f"{self.base}/{page['id']}", headers=self.h, json={"title": title}, timeout=60)
        r.raise_for_status()
        return r.json()

    def save(self, page_id, content):
        r = requests.patch(f"{self.base}/{page_id}", headers=self.h, json={"content": content}, timeout=60)
        r.raise_for_status()
        return r.json()


def _path(url):
    return re.sub(r"^https?://[^/]+", "", url or "")


def live_map(pages):
    """url -> link terms, for every live robot page (marked <!--bn-terms:...-->)."""
    out = {}
    for p in pages:
        m = re.search(r"<!--bn-terms:(.*?)-->", p.get("content") or "")
        if m:
            terms = [t.strip() for t in H.unescape(m.group(1)).split("|") if len(t.strip()) >= 2]
            if terms:
                out[_path(p.get("url"))] = terms
    return out


def covered(pages):
    """Normalised names of everything that already has a page (hand-made, robot or old topic pages)."""
    have = set()
    for terms in explainers._load().values():
        have |= {_norm(t) for t in terms}
    for p in pages:
        t = re.sub(r"\s*क्या (है|होता है|होती है).*$", "", p.get("title") or "")
        have.add(_norm(t))
        m = re.match(r"^(.*?)\s*\(([^)]+)\)\s*(\S*)\s*$", p.get("title") or "")
        if m:
            have |= {_norm(m.group(1)), _norm(m.group(2))}
            if m.group(3):
                have.add(_norm(m.group(3)))
    have.discard("")
    return have


# ---------------------------------------------------------------- research
WIKI_UA = {"User-Agent": "BijliNewsBot/1.0 (https://www.bijlinews.com; contact via site)"}


def _wiki_get(api, params):
    for wait in (0, 4, 10):          # Wikipedia sometimes says "too many requests" (429): wait and retry
        time.sleep(wait)
        r = requests.get(api, headers=WIKI_UA, timeout=20, params=dict(params, format="json"))
        if r.status_code == 429:
            continue
        r.raise_for_status()
        return r.json()
    raise RuntimeError("Wikipedia rate limit")


def _wiki(query, lang="en"):
    """The best-matching Wikipedia article as a source (keyless and reliable when web search is down)."""
    try:
        api = f"https://{lang}.wikipedia.org/w/api.php"
        hits = _wiki_get(api, {"action": "query", "list": "search", "srsearch": query, "srlimit": 1}
                         ).get("query", {}).get("search", [])
        if not hits:
            return None
        title = hits[0]["title"]
        data = _wiki_get(api, {"action": "query", "prop": "extracts", "explaintext": 1, "titles": title, "redirects": 1})
        page = next(iter(data.get("query", {}).get("pages", {}).values()), {})
        text = re.sub(r"\n{2,}", "\n", page.get("extract") or "").strip()[:6000]
        if len(text) < 500:
            return None
        return {"source": f"Wikipedia ({lang})", "title": title, "snippet": text[:300], "text": text, "kind": "ref",
                "url": f"https://{lang}.wikipedia.org/wiki/" + requests.utils.quote(title.replace(" ", "_"))}
    except Exception as e:  # noqa: BLE001
        print(f"  ! wikipedia failed ({query[:40]}): {e}")
        return None


def _about(text, term):
    """The source must really be about the term: it names it (full English name, abbreviation or Hindi)."""
    t = text.lower()
    full = re.sub(r"\s*\(.*?\)", "", term["en"]).strip()
    keys = [term["hi"].lower()]
    if not (full.isupper() and len(full) <= 6):
        keys.append(full.lower())
    elif "india" in t or "भारत" in t:            # an abbreviation alone (MSP) also means other things abroad
        keys.append(full.lower())
    return any(k and len(k) >= 3 and k in t for k in keys)


def _research(term, story_sources):
    hits, seen = [], set()
    en = re.sub(r"[()\[\]\"]", " ", term["en"])
    en = re.sub(r"\s+", " ", en).strip()
    for q in (f"what is {en} India", f"{en} meaning", f"{term['hi']} क्या है"):
        for h in search.web(q, max_results=6):
            d = search._domain(h["url"])
            if not str(h["url"]).startswith("http") or d in seen or any(x in d for x in SKIP_DOMAINS):
                continue
            seen.add(d)
            hits.append(h)
    hits.sort(key=lambda h: 0 if any(search._domain(h["url"]).endswith(t) or t in search._domain(h["url"]) for t in TRUSTED) else 1)
    refs = []
    w = _wiki(f"{en} India") or _wiki(en)
    if w and _about(w["text"], term):
        refs.append(w)
        seen.add("en.wikipedia.org")
    hits = [h for h in hits if "en.wikipedia.org" not in h["url"]]
    for h in hits[:8]:
        text = search.article_text(h["url"], max_chars=5000)
        if len(text) >= 500 and _about(text, term):
            refs.append({"source": h["source"], "title": h["title"], "url": h["url"], "snippet": h["snippet"],
                         "text": text, "kind": "ref"})
        if len(refs) >= 4:
            break
    news = [dict(s, kind="news") for s in (story_sources or []) if s.get("text")][:2]
    return refs, news


def _sources_block(sources, budget):
    per = max(700, budget // max(1, len(sources)))
    out = []
    for i, s in enumerate(sources, 1):
        out.append(f"[{i}] {s.get('source')} — {s.get('title')}\n{(s.get('text') or s.get('snippet') or '')[:per]}")
    return "\n\n".join(out)


# ---------------------------------------------------------------- writing
PROMPT = """You write the शब्दकोश (glossary) on बिजली न्यूज़ (bijlinews.com), a Hindi news site for ordinary Indian
readers (a 10th-class student must understand it). Write an explainer page for the term:
"{hi}" ({en}). {seen}
People come from Google after typing "{hi} क्या है", "{en} full form" or "{en} kya hota hai": the first two sentences must
answer exactly that (the full form too, if it is an abbreviation).

RULES
- Simple, natural Hindi (Devanagari). English names and abbreviations may stay in Latin letters.
- Explain only standard, well-established facts. When unsure, leave it out.
- Every NUMBER (rates, amounts, limits, years, dates, percentages, counts) must come from the SOURCES below.
  If the sources do not give a number, write without it. If two sources give DIFFERENT numbers for the same thing (an old
  and a new limit), do not choose: leave the number out and write that the current limit is on the official website.
- Names of laws, agencies, people and places must be written as the sources write them. Write a long English
  name either fully in Hindi or fully in English, never half-and-half.
- Say exactly who does what: who recommends, who decides, who pays, who runs it. Never claim a rule, duty or
  effect (e.g. "traders must pay this price", "prices go up") unless the sources say it.
- Use the official Hindi name of an Indian body if you are sure of it (e.g. कृषि लागत एवं मूल्य आयोग), otherwise
  keep the English name in Latin letters. Never invent a Hindi translation of a name.
- Do not mix up a scheme and the body that runs it (EPF = the fund, EPFO = the organisation).
- Money as ₹ (₹2,610), never "Rs". Do not write source numbers like [1] or (स्रोत 2) in the text.
- "latest" bullets come ONLY from the news sources (marked NEWS) and say what happened recently.
- No opinions, no advice to buy or sell, no medical advice.
- If the term is a person, company, team, film, place or a one-time event, or the sources are not enough to
  explain it well, return {{"worth_it": false}}.
- Length: 500-800 Hindi words in total across "easy", "how", "impact", "rules", "latest" and "faq".
- category: one of {categories}.

Return ONLY JSON:
{{"worth_it": true,
 "name_hi": "short Hindi name, e.g. रेपो रेट", "name_en": "English name or abbreviation, e.g. Repo Rate",
 "title_hi": "page title, max 70 characters, starts with the name and 'क्या है?', e.g. 'रेपो रेट क्या है? आसान भाषा में, आपके लोन और EMI पर असर'",
 "slug_en": "2-5 lowercase English words for the URL, e.g. repo rate kya hai",
 "terms": ["every form readers may see in news, Hindi and English, e.g. रेपो रेट, रेपो दर, repo rate"],
 "category": "", "card_line": "one Hindi line for the शब्दकोश list (max 110 characters)",
 "search_description": "one Hindi sentence, 100-145 characters",
 "one_line": "one or two Hindi sentences: what it is",
 "tiles": [{{"value": "short figure, max 12 characters", "label": "what it is (max 8 words)"}}],
 "easy": ["paragraph", "paragraph"], "how": ["paragraph"],
 "impact": ["bullet: <b>lead-in.</b> text on what it means for ordinary people"],
 "rules": "paragraph: who decides or runs it, the law or rule behind it, a little history",
 "latest": ["bullet with a recent development from the NEWS sources"],
 "faq": [{{"q": "", "a": ""}}],
 "related": ["2-4 other terms a reader should also understand"],
 "sources_used": [source numbers you used]}}
Use 0-3 tiles (only figures from the sources), 3-4 impact bullets, 3-4 FAQ.

SOURCES
{sources}
"""

FIX = """Fix this Hindi शब्दकोश page. Remove or correct the problems listed, keep everything else, return the
same JSON (all keys). Numbers and names may only come from the SOURCES. If a problem is about a number on which the
sources disagree, delete that number everywhere on the page instead of swapping it for the other one.
PROBLEMS:
{problems}
JSON:
{page}
SOURCES:
{sources}"""

REVIEW = """You are the fact-checker of a Hindi news site. Below is a शब्दकोश (glossary) page and its SOURCES.
Find every statement on the page that is WRONG, MISLEADING (e.g. says "decides" where the sources say
"recommends", or "always"/"all" where the sources say "some") or neither in the SOURCES nor basic common knowledge.
Do NOT list missing information, vague wording, Hindi style or things the page simply does not mention.
Never use quotation marks inside the values (they break the JSON).
Return ONLY JSON: {{"problems": [{{"where": "the first 5-8 Hindi words of the statement",
 "issue": "what is wrong, in English", "fix": "what it should say instead, in English",
 "severity": "error if a reader would believe something false, otherwise minor"}}]}}
Return {{"problems": []}} if the page is correct.
PAGE:
{page}
SOURCES:
{sources}"""


def _ask(prompt_fn, max_tokens, providers):
    last = None
    for budget in (9000, 6000, 4000):
        try:
            data, _ = llm.ask(prompt_fn(budget), providers=providers, temperature=0.2, max_tokens=max_tokens)
            return llm.as_dict(data)
        except llm.TooLarge as e:
            last = e
    raise llm.AIUnavailable(f"page prompt too large: {last}")


WRITERS = (config.WRITER, "groq_alt" if config.WRITER != "groq_alt" else "groq")
CHECKER = ("groq_alt" if config.WRITER != "groq_alt" else "groq",)


def _text(g):
    parts = [g.get("title_hi"), g.get("one_line"), g.get("rules"), g.get("card_line"), g.get("search_description")]
    parts += list(g.get("easy") or []) + list(g.get("how") or []) + list(g.get("impact") or []) + list(g.get("latest") or [])
    for t in g.get("tiles") or []:
        if isinstance(t, dict):
            parts += [t.get("value"), t.get("label")]
    for f in g.get("faq") or []:
        if isinstance(f, dict):
            parts += [f.get("q"), f.get("a")]
    return re.sub(r"<[^>]+>", " ", " ".join(str(p) for p in parts if p))


def _words(g):
    return len(_text(g).split())


def _problems(g, sources):
    art = {"title_hi": "", "summary": [], "body_html": _text(g)}
    probs = []
    nums = factcheck.unsupported_numbers(art, sources, [])
    if nums:
        probs.append("numbers not in the sources: " + ", ".join(nums))
    names = [n for n in factcheck.unsupported_names(art, sources, [])
             if n.lower() not in {_norm(g.get("name_en"))} | {w.lower() for w in str(g.get("name_en") or "").split()}]
    if names:
        probs.append("English names not in the sources: " + ", ".join(names))
    return probs


LAST = {}


def _plain(x):
    """One text from whatever the AI put there: a string, {"text": ...}, {"title": ..., "text": ...} or a list."""
    if isinstance(x, dict):
        keys = [k for k in ("lead", "title", "heading", "text", "bullet", "value", "content") if x.get(k)]
        return " ".join(_plain(x[k]) for k in keys or list(x)).strip()
    if isinstance(x, (list, tuple)):
        return " ".join(_plain(i) for i in x).strip()
    return str(x or "").strip()


def tidy_page(g):
    """The page in the shape build_html expects. On 27 Dec 2026 bullets came as {"text": ...} and went live as code."""
    g = dict(g or {})
    for k in ("name_hi", "name_en", "title_hi", "slug_en", "category", "card_line", "search_description", "one_line", "rules"):
        if k in g:
            g[k] = _plain(g[k])
    for k in ("easy", "how", "impact", "latest", "terms", "related"):
        v = g.get(k) or []
        g[k] = [t for t in (_plain(i) for i in (v if isinstance(v, (list, tuple)) else [v])) if t]
    for k, fields in (("tiles", ("value", "label")), ("faq", ("q", "a"))):
        v = g.get(k)
        g[k] = [{f: _plain(i.get(f)) for f in fields} for i in (v if isinstance(v, list) else []) if isinstance(i, dict)]
    return g


CODE = re.compile(r"[{\[]\s*(?:'|\"|&#x27;|&#39;|&quot;)\w+(?:'|\"|&#x27;|&#39;|&quot;)\s*:|\bNone\b|\bnull\b|\\u0[0-9a-f]{3}|\*\*")


def write_page(term, story_title, sources):
    """Returns the checked page dict, or (None, reason)."""
    fill = dict(hi=term["hi"], en=term["en"], categories=", ".join(CATEGORIES),
                seen=f'It appeared in our story "{story_title}".' if story_title else "Many readers look it up.")
    labelled = [dict(s, source=("NEWS: " if s.get("kind") == "news" else "") + str(s.get("source")))
                for s in sources]
    g = _ask(lambda b: PROMPT.format(sources=_sources_block(labelled, b), **fill), 5000, WRITERS)
    if not g or not g.get("worth_it", True) or not g.get("name_hi") or not g.get("one_line"):
        return None, "not worth a page"
    g = tidy_page(g)
    for rnd in range(FIXES + 1):
        probs, minor = _problems(g, sources), []
        try:      # an independent second model reads every version before it can be published
            review = _ask(lambda b: REVIEW.format(page=_text(g), sources=_sources_block(sources, b)), 1500, CHECKER)
            for p in (review.get("problems") or [])[:8]:
                if isinstance(p, dict) and (p.get("issue") or p.get("fix")):
                    line = f"At '{p.get('where', '')}': {p.get('issue', '')} -> fix: {p.get('fix', '')}"
                    (minor if str(p.get("severity", "error")).lower().startswith("minor") else probs).append(line)
                elif isinstance(p, str) and p.strip():
                    probs.append(p.strip())
        except llm.AIUnavailable as e:
            return None, f"second-model review unavailable ({str(e)[:80]})"
        LAST.update(page=g, problems=probs, minor=minor)       # for the run log / tests
        if not probs and (not minor or rnd >= 1):
            break                       # only real errors block a page; small points get one fix attempt
        if rnd == FIXES:
            return None, f"problems left after {FIXES} fixes: " + "; ".join(probs)[:300]
        print(f"  shabdkosh fix {rnd + 1}: {'; '.join(probs + minor)[:200]}")
        fixed = _ask(lambda b: FIX.format(problems="\n".join(f"- {p}" for p in probs + minor),
                                          page=json.dumps(g, ensure_ascii=False), sources=_sources_block(sources, b)),
                     5000, WRITERS)
        if fixed and fixed.get("one_line"):
            g = tidy_page(dict(g, **fixed))
    if _words(g) < MIN_WORDS:
        return None, f"too thin ({_words(g)} words)"
    return g, ""


# ---------------------------------------------------------------- HTML
def _e(t):
    return H.escape(str(t or ""), quote=True)


def _rich(t):
    """AI text with only <b> allowed; source markers like [1] or (स्रोत 2) removed."""
    t = re.sub(r"\s*\((?:स्रोत|source)[^)]*\)|\s*\[\d+(?:\s*,\s*\d+)*\]", "", str(t or ""), flags=re.I)
    t = re.sub(r"\bRs\.?\s*(?=\d)", "₹", t)
    t = re.sub(r"\*\*(.+?)\*\*", r"\1", t)
    t = _e(t)
    return re.sub(r"&lt;(/?)b&gt;", r"<\1b>", t)


def _h2(t):
    return f'<h2 style="font-size:21px;margin:26px 0 10px">{_e(t)}</h2>'


def _chip(url, text, solid=False):
    style = (f"background:{RED};color:#fff" if solid else f"border:1px solid {RED};color:{RED}")
    return (f'<a href="{_e(url)}" style="display:inline-block;margin:4px 6px 4px 0;padding:6px 12px;{style};'
            f'border-radius:20px;text-decoration:none;font-size:15px">{_e(text)}</a>')


def build_html(g, sources, story_url, story_title, known, self_url=""):
    used = [s for i, s in enumerate(sources, 1) if i in (g.get("sources_used") or [])] or sources
    body = []
    body.append(f'<div style="border-left:5px solid {RED};background:#fff4f4;padding:14px 16px;border-radius:0 10px 10px 0;'
                f'margin:0 0 8px"><strong style="color:{RED}">एक लाइन में:</strong> {_rich(g.get("one_line"))}</div>')
    body.append(f'<p style="font-size:13px;color:#777;margin:4px 0 0">आखिरी बार जाँचा गया: {_hi_date()} · बिजली न्यूज़ डेस्क</p>')
    tiles = [t for t in (g.get("tiles") or []) if isinstance(t, dict) and t.get("value")][:3]
    if tiles:
        body.append('<div style="display:flex;flex-wrap:wrap;gap:10px;margin:16px 0">' + "".join(
            f'<div style="flex:1 1 150px;background:#fff7f7;border:1px solid #f3d3d6;border-radius:10px;padding:12px">'
            f'<div style="font-size:22px;font-weight:800;color:{RED};line-height:1.2">{_rich(t["value"])}</div>'
            f'<div style="font-size:14px;color:#444;margin-top:4px">{_e(t.get("label"))}</div></div>' for t in tiles) + "</div>")
    text = []
    text.append(_h2("आसान भाषा में समझें") + "".join(f"<p>{_rich(p)}</p>" for p in g.get("easy") or []))
    if g.get("how"):
        text.append(_h2("यह कैसे काम करता है") + "".join(f"<p>{_rich(p)}</p>" for p in g["how"]))
    if g.get("impact"):
        text.append(_h2("आम लोगों पर असर") + "<ul>" + "".join(f"<li>{_rich(b)}</li>" for b in g["impact"]) + "</ul>")
    if g.get("rules"):
        text.append(_h2("नियम और पृष्ठभूमि") + f"<p>{_rich(g['rules'])}</p>")
    if g.get("latest"):
        text.append(_h2("ताज़ा जानकारी") + "<ul>" + "".join(f"<li>{_rich(b)}</li>" for b in g["latest"]) + "</ul>")
    body.append(explainers.link_terms("\n".join(text), skip_url=self_url))   # links to other शब्दकोश pages
    faq = [f for f in (g.get("faq") or []) if isinstance(f, dict) and f.get("q") and f.get("a")]
    if faq:
        body.append(_h2("अक्सर पूछे जाने वाले सवाल") + "".join(
            f'<details style="border-bottom:1px solid #eee;padding:10px 0"><summary style="font-weight:700;cursor:pointer">'
            f'{_e(f["q"])}</summary><p style="margin:8px 0 0">{_rich(f["a"])}</p></details>' for f in faq))
    if story_url:
        body.append(_h2("बिजली न्यूज़ पर इससे जुड़ी खबर") +
                    f'<p><a href="{_e(story_url)}">{_e(story_title)}</a></p>')
    chips = []
    for r in g.get("related") or []:
        u = known.get(_norm(r))
        if u and u != self_url and u not in [c[0] for c in chips]:
            chips.append((u, r))
    body.append(_h2("ये शब्द भी समझें") + "<div>" + "".join(_chip(u, t) for u, t in chips[:4]) +
                _chip(HUB, "पूरा शब्दकोश →", solid=True) + "</div>")
    body.append(_h2("स्रोत") + '<ul style="font-size:15px">' + "".join(
        f'<li><a href="{_e(s["url"])}" rel="nofollow noopener" target="_blank">{_e(s.get("source"))}: {_e(s.get("title"))}</a></li>'
        for s in used if s.get("url")) + "</ul>")
    body.append('<p style="font-size:14px;color:#666;border-top:1px solid #eee;padding-top:10px">यह जानकारी समझाने के लिए है, '
                'कानूनी, निवेश या डॉक्टरी सलाह नहीं।</p>')
    body.append('<p style="font-size:14px;color:#666">कोई गलती दिखे तो <a href="/p/corrections.html">हमें बताएँ</a>, हम तुरंत सुधारेंगे।</p>')
    terms = "|".join(_e(t).replace("--", "—") for t in g["terms"])
    return (f'<!--bn-gx-robot-->\n<!--bn-terms:{terms}-->\n<!--bn-desc:{_e(g.get("search_description"))}-->\n'
            f'<div class="bn-gx" style="font-size:17px;line-height:1.75">\n' + "\n".join(body) + "\n</div>")


def _clean_terms(g, term):
    forms = [g.get("name_hi"), g.get("name_en"), term["hi"], term["en"]] + list(g.get("terms") or [])
    out = []
    for f in forms:
        f = re.sub(r"\s+", " ", str(f or "")).strip(" .,:;'\"")
        if 2 <= len(f) <= 40 and f.lower() not in [x.lower() for x in out] and not re.search(r"[<>|]", f):
            out.append(f)
    return out


def _slug_words(g):
    w = re.sub(r"[^a-z0-9 ]+", " ", str(g.get("slug_en") or g.get("name_en") or "").lower()).split()[:6]
    if w and "kya" not in w:
        w += ["kya", "hai"]
    return " ".join(w)


# ---------------------------------------------------------------- hub + story link
def add_to_hub(pg, pages, g, url):
    hub = next((p for p in pages if _path(p.get("url")) == HUB), None)
    if not hub:
        raise RuntimeError("hub page not found")
    html = hub["content"]
    card = (f'<a href="{_e(_path(url))}" style="display:block;border:1px solid #eee;border-radius:10px;padding:12px 14px;'
            f'margin:8px 0;color:inherit;text-decoration:none"><strong style="color:{RED};font-size:18px">{_e(g["name_hi"])}'
            f'</strong><span style="display:block;font-size:15px;color:#555;margin-top:2px">{_e(g.get("card_line"))}</span></a>')
    cat = g.get("category") if g.get("category") in CATEGORIES else "सरकार और सुरक्षा"
    m = re.search(rf"<h2[^>]*>\s*{re.escape(cat)}\s*</h2>", html)
    if m:
        nxt = re.search(r"<h2|<p style=\"font-size:13px", html[m.end():])
        at = m.end() + (nxt.start() if nxt else len(html) - m.end())
        html = html[:at].rstrip() + card + "\n" + html[at:]
    else:
        foot = html.rfind('<p style="font-size:13px')
        block = f'\n{_h2(cat)}\n{card}\n'
        html = html[:foot] + block + html[foot:] if foot > 0 else html + block
    html = re.sub(r"आखिरी बार अपडेट: [^·<]+", f"आखिरी बार अपडेट: {_hi_date()} ", html, count=1)
    pg.save(hub["id"], html)


def link_story(bl, post_id, url, terms):
    r = requests.get(f"{bl.base}/{post_id}", headers=bl.h, timeout=60)
    r.raise_for_status()
    content = r.json().get("content", "")
    if _path(url) in content:
        return False
    new = explainers.link_terms(content, {_path(url): terms})
    if new == content:
        return False
    r = requests.patch(f"{bl.base}/{post_id}", headers=bl.h, json={"content": new}, timeout=60)
    r.raise_for_status()
    return True


# ---------------------------------------------------------------- main step
def load_links():
    """Called once per run before stories are built: makes every live robot page a link target."""
    try:
        pages = Pages().all()
        explainers.set_live(live_map(pages))
        print(f"  शब्दकोश: {len(explainers._load())} pages to link")
        return pages
    except Exception as e:  # noqa: BLE001
        print(f"  ! शब्दकोश pages not loaded: {e}")
        return None


def remember(st, terms, story_title, story_url, post_id):
    """The hard terms of a published story wait here for the page of the day."""
    q = st.setdefault("term_queue", [])
    for t in terms or []:
        if isinstance(t, dict) and t.get("hi") and t.get("en"):
            q.append({"hi": str(t["hi"]).strip()[:40], "en": str(t["en"]).strip()[:60], "date": _today(),
                      "story": story_title, "url": story_url, "post_id": post_id})
    st["term_queue"] = q[-60:]


def _seeds():
    try:
        with open(_SEEDS, encoding="utf-8") as f:
            return [{"hi": hi, "en": en} for hi, en in json.load(f)]
    except (OSError, ValueError):
        return []


def _views(st, en):
    """Readers of the English Wikipedia article in the last 30 days: a free, official sign of how many people look the
    term up. None = not known right now."""
    known = st.setdefault("term_views", {})
    if en in known:
        return known[en]
    try:
        data = _wiki_get("https://en.wikipedia.org/w/api.php",
                         {"action": "query", "prop": "pageviews", "pvipdays": 30, "redirects": 1,
                          "titles": re.sub(r"\s*\(.*?\)", "", en).strip()})
        page = next(iter(data.get("query", {}).get("pages", {}).values()), {})
        if "missing" in page:
            known[en] = 0
        elif page.get("pageviews"):
            known[en] = sum(v or 0 for v in page["pageviews"].values())
        return known.get(en)
    except Exception as e:  # noqa: BLE001
        print(f"  ! readers of '{en}' not known: {str(e)[:60]}")
        return None


def _pick(st, have, log):
    """Terms to try today, the most looked-up first: up to 5 from our stories and the next 5 from terms.json."""
    ended, count = set(), {}
    for x in log:
        k = _norm(x.get("term"))
        count[k] = count.get(k, 0) + 1
        if "unavailable" not in str(x.get("why") or "") or count[k] >= 3:      # an AI outage is not the term's fault
            ended |= {k, _norm(x.get("hi"))}
    free = lambda t: not {_norm(t["hi"]), _norm(t["en"])} & (have | ended)
    old = (dt.date.fromisoformat(_today()) - dt.timedelta(days=10)).isoformat()
    mine, seen = [], set()
    for t in reversed(st.get("term_queue") or []):
        if t.get("date", "") >= old and free(t) and _norm(t["en"]) not in seen:
            seen.add(_norm(t["en"]))
            mine.append(t)
    out = []
    for i, t in enumerate(mine[:5] + [t for t in _seeds() if free(t) and _norm(t["en"]) not in seen][:5]):
        n = _views(st, t["en"])
        if t.get("story") and (n is None or n < MIN_VIEWS):
            continue
        out.append((-(n or 0), i, t))
    out.sort(key=lambda x: x[:2])
    for n, _, t in out:
        print(f"  शब्दकोश: {t['hi']} ({t['en']}) {-n} readers in 30 days{', from our story' if t.get('story') else ''}")
    return [t for _, _, t in out]


def daily(st):
    """The page of the day. Returns the log entry of the new page, or None."""
    today = _today()
    cutoff = (dt.date.fromisoformat(today) - dt.timedelta(days=30)).isoformat()
    st["shabdkosh"] = log = [x for x in st.get("shabdkosh", []) if x.get("date", "") >= cutoff]
    mine = [x for x in log if x.get("date") == today]
    if not config.DRY_RUN and (sum(1 for x in mine if x.get("status") in ("new", "held")) >= MAX_PER_DAY or len(mine) >= TRIES):
        return None
    week = (dt.date.fromisoformat(today) - dt.timedelta(days=7)).isoformat()
    if any(x.get("status") == "held" and x.get("date", "") >= week for x in log):
        print("  शब्दकोश: a page is waiting for approval, no new one")
        return None
    pg = Pages()
    pages = pg.all()
    explainers.set_live(live_map(pages))
    have = covered(pages)
    for t in _pick(st, have, log)[:1]:         # one term per run keeps the run short; the next run tries the next one
        entry = {"date": today, "term": t["en"], "hi": t["hi"]}
        log.append(entry)
        try:
            _make(entry, t, pg, pages, have)
        except llm.AIUnavailable as e:
            entry.update(status="skip", why=f"AI unavailable: {str(e)[:120]}")
        if entry.get("status") in ("new", "held"):
            return entry
        print(f"  शब्दकोश: no page for {t['hi']} ({entry.get('status')}: {entry.get('why')})")
    return None


def finish(st):
    """Held pages that were approved and published in Blogger: Hindi title, card on the hub page, link in the story."""
    if config.DRY_RUN:
        return
    held = [x for x in st.get("shabdkosh", []) if x.get("status") == "held" and x.get("id")]
    try:
        pg = Pages() if held else None
        for x in held:
            page = pg.get(x["id"])
            if page is None:
                x.update(status="skip", why="draft deleted")
                continue
            if page.get("status") != "LIVE":
                continue
            url, body = page.get("url", ""), page.get("content") or ""
            title = blogger.hindi_title(page)
            if title and page.get("title") != title:
                pg.rename(x["id"], title)
            card = x.get("card") or {}
            pages = pg.all()
            hub = next((p for p in pages if _path(p.get("url")) == HUB), {})
            if card.get("name_hi") and _path(url) not in (hub.get("content") or ""):
                add_to_hub(pg, pages, card, url)
            m = re.search(r"<!--bn-terms:(.*?)-->", body)
            terms = [t for t in H.unescape(m[1]).split("|") if t] if m else card.get("terms") or []
            if x.get("post_id") and terms:
                link_story(blogger.Blogger(), x["post_id"], url, terms)
            x.update(status="new", url=url, title=title)
            print(f"  शब्दकोश page is live: {title} -> {url}")
    except Exception as e:  # noqa: BLE001
        print(f"  ! शब्दकोश finish failed: {e}")


def _make(entry, t, pg, pages, have):
    """Research, write, check and publish the page for one term; the result goes into entry."""
    print(f"  शब्दकोश: writing {t['hi']} ({t['en']})")
    story_title, story_url, post_id = t.get("story") or "", t.get("url") or "", t.get("post_id")
    fresh = [dict(h, text=search.article_text(h["url"])) for h in search.news(f"{t['en']} India", timelimit="m", max_results=3)]
    refs, news = _research(t, [h for h in fresh if h["text"] and _about(h["text"], t)])
    if len(refs) < 2:
        entry.update(status="skip", why=f"only {len(refs)} readable reference sources")
        return
    g, why = write_page(t, story_title, refs + news)
    if not g:
        entry.update(status="skip", why=why)
        return
    if {_norm(g.get("name_hi")), _norm(g.get("name_en"))} & have:
        entry.update(status="skip", why="page already exists under another name")
        return
    g["terms"] = _clean_terms(g, t)
    known = {_norm(x): u for u, ts in explainers._load().items() for x in ts}
    html = build_html(g, refs + news, story_url, story_title, known)
    title = str(g.get("title_hi") or f"{g['name_hi']} क्या है?")[:90]
    if CODE.search(re.sub(r"<!--.*?-->", "", html, flags=re.S)):          # last look before readers see it
        entry.update(status="skip", why="computer code left in the page text")
        return
    if config.DRY_RUN:
        entry.update(status="test", why="test run, not published")
        print(f"[[PAGE]] {title} ({_words(g)} words)")
        text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", re.sub(r"</(?:p|h2|li|summary)>", " ¶ ", html)))
        for i in range(0, len(text), 1500):
            print(f"[[PAGE text]] {text[i:i + 1500]}")
        return
    if config.PUBLISH_MODE != "auto":
        page = pg.draft(_slug_words(g).title(), f"<!--bn-title:{_e(title)}-->\n" + html)
        entry.update(status="held", id=page.get("id"), title=title, post_id=post_id,
                     card={k: g.get(k) for k in ("name_hi", "category", "card_line", "terms", "search_description")})
        edit = f"https://www.blogger.com/blog/page/edit/{config.BLOG_ID}/{page.get('id')}"
        print(f"  शब्दकोश page saved as a draft: {title}")
        notify.send(f"[ड्राफ्ट • शब्दकोश] {g['name_hi']}",
                    f'<p>नया शब्दकोश पेज ड्राफ्ट में है: <a href="{_e(edit)}">{_e(title)}</a></p>'
                    f'<p>Claude चैट में <b>check</b> लिखें। जाँच और आपकी हाँ के बाद ही यह प्रकाशित होगा।</p>')
        return
    page = pg.publish(_slug_words(g).title(), title, html)
    url = page.get("url", "")
    entry.update(status="new", url=url, title=title)
    try:      # the Chrome Description Filler fills the page's Search description on its next run
        descriptions.add_page(dict(page, blog={"id": config.BLOG_ID}), title, g.get("search_description"))
    except Exception as e:  # noqa: BLE001
        print(f"  ! page description not listed: {e}")
    explainers.set_live({**live_map(pages), _path(url): g["terms"]})
    try:
        add_to_hub(pg, pages, g, url)
    except Exception as e:  # noqa: BLE001
        print(f"  ! hub update failed: {e}")
    if post_id:
        try:
            link_story(blogger.Blogger(), post_id, url, g["terms"])
        except Exception as e:  # noqa: BLE001
            print(f"  ! story link failed: {e}")
    print(f"  शब्दकोश page published: {title} -> {url}")
    story = f'<p>खबर: <a href="{_e(story_url)}">{_e(story_title)}</a></p>' if story_url else ""
    notify.send(f"[शब्दकोश] नया पेज: {g['name_hi']}",
                f'<p>नया शब्दकोश पेज प्रकाशित हुआ: <a href="{_e(url)}">{_e(title)}</a></p>{story}'
                f'<p><b>Search description</b> (Description Filler अगली बार अपने आप भर देगा):<br>{_e(g.get("search_description"))}</p>'
                f'<p style="color:#666;font-size:13px">गलत लगे तो Blogger → Pages में इसे Draft कर दें।</p>')
