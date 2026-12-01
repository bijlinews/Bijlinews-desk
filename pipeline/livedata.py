"""Keeps the figures on the शब्दकोश (glossary) pages up to date.

Daily job. For each page in livepages.PAGES:
  1. research: news search + official documents (MoSPI, PIB, RBI, NSE factsheet)
  2. extract: the AI copies each figure with an EXACT quote; Python throws away any figure whose quote
     isn't really in the source or doesn't contain the figure (same rules as the article fact sheet)
  3. only if the figures are for a NEWER period than the page shows:
     - Python checks: key figures confirmed by 2+ outlets (or 1 official source), sanity limits,
       every number in the new text is in the sources
     - a different AI fact-checks the new text against the sources + a fresh web search
  4. every check passes (and GLOSSARY_MODE=auto) -> only the marked parts of the page are replaced
     (elements with id="live-..."), plus the "आखिरी बार जाँचा गया" date; an email reports the change.
     Any check fails -> the page is NOT touched; the proposal is saved and emailed for review.
     Apply it later with: python -m pipeline.livedata apply <page>   (or the workflow's "apply" action)

Rule pages (FD, क्रेडिट स्कोर, GST rates) are never edited automatically: the job only emails an alert
when the news says a rule has changed.
"""
import datetime as dt
import hashlib
import html
import io
import json
import os
import re
import sys
import traceback

import requests

from . import config, factcheck, livepages, llm, notify, search

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
NOW = dt.datetime.now(IST)
TODAY = NOW.date()
STATE_FILE = "state/live_data.json"
OUT_DIR = "out/live"
MODE = os.environ.get("GLOSSARY_MODE", "auto")      # auto | review
OFFICIAL = ("gov.in", "nic.in", "rbi.org.in", "nseindia.com", "niftyindices.com", "sebi.gov.in")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"}
E = html.escape


# ---------------------------------------------------------------- state
def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            st = json.load(f)
    except FileNotFoundError:
        st = {}
    for k in ("pages", "pending", "alerts", "fails"):
        st.setdefault(k, {})
    return st


def save_state(st):
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)


def push_state(msg):
    if config.DRY_RUN:
        return
    from .run import git_push            # same safe push (rebase + retry) the hourly bot uses
    git_push([STATE_FILE], msg)


# ---------------------------------------------------------------- Blogger pages
def _token():
    r = requests.post("https://oauth2.googleapis.com/token", data={
        "client_id": config.GOOGLE_CLIENT_ID, "client_secret": config.GOOGLE_CLIENT_SECRET,
        "refresh_token": config.GOOGLE_REFRESH_TOKEN, "grant_type": "refresh_token"}, timeout=30)
    r.raise_for_status()
    return r.json()["access_token"]


class Pages:
    def __init__(self):
        self.h = {"Authorization": f"Bearer {_token()}"}
        self.base = f"https://www.googleapis.com/blogger/v3/blogs/{config.BLOG_ID}/pages"
        self._ids = None

    def find(self, path):
        if self._ids is None:
            r = requests.get(self.base, headers=self.h, params={"fetchBodies": "false", "status": "live"}, timeout=60)
            r.raise_for_status()
            self._ids = {re.sub(r"^https?://[^/]+", "", p.get("url", "")): p["id"] for p in r.json().get("items", [])}
        if path not in self._ids:
            raise RuntimeError(f"page {path} not found on the blog")
        return self._ids[path]

    def get(self, path):
        r = requests.get(f"{self.base}/{self.find(path)}", headers=self.h, timeout=60)
        r.raise_for_status()
        return r.json()

    def save(self, path, content):
        r = requests.patch(f"{self.base}/{self.find(path)}", headers=self.h, json={"content": content}, timeout=60)
        r.raise_for_status()
        return r.json()


# ---------------------------------------------------------------- HTML blocks
class MissingBlock(RuntimeError):
    pass


def replace_block(page_html, block_id, inner):
    """Replace the inside of the element with id="block_id" (any tag; nested same-name tags are counted)."""
    m = re.search(r'<(\w+)\b[^>]*\bid=["\']%s["\'][^>]*>' % re.escape(block_id), page_html)
    if not m:
        raise MissingBlock(block_id)
    tag, start, depth = m.group(1).lower(), m.end(), 1
    for t in re.finditer(r"<(/?)%s\b[^>]*?(/?)>" % tag, page_html[start:], re.I):
        if t.group(1):
            depth -= 1
        elif not t.group(2):
            depth += 1
        if depth == 0:
            return page_html[:start] + inner + page_html[start + t.start():]
    raise MissingBlock(f"{block_id} (no closing tag)")


def set_checked_date(page_html, when):
    return re.sub(r"(आखिरी बार जाँचा गया:\s*)[^<·]+?(\s*·)", lambda m: m.group(1) + livepages.hi_date(when) + m.group(2),
                  page_html, count=1)


def plain(s):
    s = re.sub(r"<[^>]+>", " ", s or "")
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


# ---------------------------------------------------------------- research
def _domain(url):
    m = re.match(r"https?://(?:www\.)?([^/]+)", url or "")
    return m.group(1).lower() if m else ""


def is_official(url):
    d = _domain(url)
    return any(d == o or d.endswith("." + o) for o in OFFICIAL)


def fetch_text(url, max_chars=12000):
    """Text of an official page or PDF ('' if it can't be read)."""
    try:
        r = requests.get(url, headers=UA, timeout=30)
        r.raise_for_status()
    except Exception as e:  # noqa: BLE001
        print(f"  ! could not fetch {url[:90]}: {str(e)[:120]}")
        return ""
    if r.content[:4] == b"%PDF" or url.lower().endswith(".pdf"):
        try:
            from pypdf import PdfReader
            text = "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(r.content)).pages[:12])
        except Exception as e:  # noqa: BLE001
            print(f"  ! could not read PDF {url[:90]}: {e}")
            return ""
    else:
        try:
            import trafilatura
            text = trafilatura.extract(r.text, include_tables=True, favor_precision=False) or ""
        except Exception:  # noqa: BLE001
            text = re.sub(r"<[^>]+>", " ", r.text)
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n{2,}", "\n", text).strip()[:max_chars]


def gather(spec):
    """Sources for one page: official documents first, then news reports with full text."""
    out, seen = [], set()

    def add(item):
        if item["url"] in seen or not (item.get("text") or item.get("snippet")):
            return
        seen.add(item["url"])
        item["official"] = is_official(item["url"])
        out.append(item)

    for url in spec.get("official_urls", []):
        add({"title": spec["topic_en"], "url": url, "source": _domain(url), "snippet": "", "text": fetch_text(url)})
    for q in spec.get("official_queries", []):
        for h in search.web(q, max_results=4):
            if is_official(h["url"]) and len([s for s in out if s["official"]]) < 3:
                add({**h, "text": fetch_text(h["url"])})
    outlets = set()
    for q in spec.get("queries", []):
        for h in search.news(q, timelimit=spec.get("timelimit", "w"), max_results=8):
            key = _domain(h["url"])
            if key in outlets or len(outlets) >= spec.get("max_news", 6):
                continue
            outlets.add(key)
            add({**h, "text": search.article_text(h["url"], max_chars=5000)})
    return out


def sources_block(sources, budget=14000):
    per = max(900, budget // max(1, len(sources)))
    parts = []
    for i, s in enumerate(sources, 1):
        tag = "OFFICIAL" if s.get("official") else "NEWS"
        parts.append(f"[{i}] {tag} {s['source']} ({str(s.get('published', ''))[:16]}) — {s.get('title', '')}\n"
                     f"{(s.get('text') or s.get('snippet') or '')[:per]}")
    return "\n\n".join(parts)


# ---------------------------------------------------------------- extraction + Python checks
def _num_variants(value):
    v = str(value).replace(",", "").replace("₹", "").replace("%", "").strip()
    out = {v}
    if re.fullmatch(r"-?\d+\.\d+", v):
        out.add(v.rstrip("0").rstrip("."))
    return {x.lstrip("-") for x in out if x}


def _nums_in(text):
    t = factcheck.norm(text).replace(",", "")
    return set(re.findall(r"\d+(?:\.\d+)?", t))


def value_in_quote(field, value, quote):
    kind = field["type"]
    q = re.sub(r"\s*[-–—]\s*", "-", factcheck.norm(quote))
    if kind in ("num", "pct"):
        return bool(_num_variants(value) & _nums_in(quote))
    if kind == "month":
        _, m = map(int, str(value).split("-"))
        return any(n in q for n in livepages.month_names(m))   # the year is checked by the period rules + AI check
    if kind == "date":
        d = dt.date.fromisoformat(str(value))
        return str(d.day) in _nums_in(quote) and any(n in q for n in livepages.month_names(d.month))
    if kind == "quarter":
        return any(w in q for w in livepages.quarter_words(str(value)))
    if kind == "text":
        return factcheck.norm(str(value)) in q
    return False


def normalize(field, value):
    """Accept common ways the AI writes months/dates/quarters: 'October 2026', 'Oct 2026', '4 December 2026',
    'December 4, 2026', '2026-10-01' (for a month), 'Q3 2026-27', 'Q3 FY27'."""
    kind, v = field["type"], value.strip()
    low = v.lower().replace(",", " ")
    month = next((i + 1 for i, m in enumerate(livepages.MONTHS_EN) if re.search(rf"\b{m[:3]}", low)), None)
    year = re.search(r"\b(20\d\d)\b", low)
    if kind == "month":
        m = re.fullmatch(r"(20\d\d)-(\d\d)(?:-\d\d)?", v)
        if m:
            return f"{m.group(1)}-{m.group(2)}"
        if month and year:
            return f"{year.group(1)}-{month:02d}"
    if kind == "date" and not re.fullmatch(r"20\d\d-\d\d-\d\d", v) and month and year:
        day = re.search(r"\b([0-3]?\d)\b", re.sub(r"\b20\d\d\b", "", low))
        if day:
            return f"{year.group(1)}-{month:02d}-{int(day.group(1)):02d}"
    if kind == "quarter" and not re.fullmatch(r"20\d\d-\d\d Q[1-4]", v):
        q = re.search(r"q([1-4])", low)
        fy = re.search(r"(20\d\d)\s*-\s*(\d\d)", low) or re.search(r"fy\s*'?(\d\d)\b", low)
        if q and fy:
            if len(fy.groups()) == 2:
                return f"{fy.group(1)}-{fy.group(2)} Q{q.group(1)}"
            end = 2000 + int(fy.group(1))
            return f"{end - 1}-{str(end)[2:]} Q{q.group(1)}"
    return v


def _valid_value(field, value):
    try:
        if field["type"] in ("num", "pct"):
            float(str(value).replace(",", "").replace("₹", "").replace("%", ""))
        elif field["type"] == "month":
            y, m = map(int, str(value).split("-"))
            assert 2020 <= y <= 2040 and 1 <= m <= 12
        elif field["type"] == "date":
            dt.date.fromisoformat(str(value))
        elif field["type"] == "quarter":
            assert re.fullmatch(r"20\d\d-\d\d Q[1-4]", str(value))
        return True
    except (ValueError, AssertionError, TypeError):
        return False


def extract(spec, sources, current):
    """AI copies each field with an exact quote. Returns (values, quotes, problems, provider)."""
    lines = "\n".join(f'- "{f["name"]}": {f["desc"]} ({livepages.TYPE_HELP[f["type"]]})'
                      f'{" REQUIRED" if f.get("required") else ""}' for f in spec["fields"])
    last = None
    for p in (config.WRITER, "groq_alt" if config.WRITER != "groq_alt" else "groq"):
        for budget in (14000, 9000, 6000):
            prompt = f"""Today is {livepages.en_date(TODAY)}. You help keep an explainer page about {spec['topic_en']} up to date.
Our page currently shows the figures for: {current or "unknown"}.

From the documents below, find the LATEST {spec['what_en']} that has actually been RELEASED or ANNOUNCED.
Ignore forecasts, polls, expectations ("likely to", "expected") and older periods mentioned for comparison.

For every field copy an EXACT quote: continuous text copied character-for-character from ONE document
(20 to 300 characters) that contains the value. Do not translate, shorten or fix the quote.
Never use your own knowledge. If a field is not stated in the documents, set it to null.

FIELDS:
{lines}

DOCUMENTS:
{sources_block(sources, budget)}

Return JSON: {{"fields": {{"<field name>": {{"value": "...", "quote": "exact text", "source": <document number>}} or null}},
 "notes": "one line in English"}}"""
            try:
                data, used = llm.ask(prompt, providers=(p,), temperature=0.0, max_tokens=3500)
            except llm.TooLarge as e:
                last = e
                continue
            except llm.AIUnavailable as e:
                last = e
                break
            return _check_fields(spec, sources, data.get("fields") or {}) + (used,)
    raise llm.AIUnavailable(f"extraction failed: {last}")


def _check_fields(spec, sources, raw):
    values, quotes, problems = {}, {}, []
    for f in spec["fields"]:
        item = raw.get(f["name"])
        if not isinstance(item, dict) or item.get("value") in (None, "", "null"):
            if f.get("required"):
                problems.append(f"{f['name']}: स्रोतों में नहीं मिला")
            continue
        value = normalize(f, str(item["value"]).strip())
        if f["type"] in ("num", "pct"):
            value = value.replace("₹", "").replace("%", "").replace(",", "").strip()
        if not _valid_value(f, value):
            problems.append(f"{f['name']}: '{value}' सही रूप में नहीं है")
            continue
        good, _ = factcheck.verify_quotes([{"quote": item.get("quote", ""), "source": item.get("source")}], sources)
        if not good:
            problems.append(f"{f['name']} = {value}: उद्धरण स्रोत में नहीं मिला")
            continue
        if not value_in_quote(f, value, item.get("quote", "")):
            problems.append(f"{f['name']} = {value}: यह आंकड़ा उद्धरण में नहीं है")
            continue
        values[f["name"]] = value
        quotes[f["name"]] = {"quote": item["quote"], "source": item.get("source")}
    return values, quotes, problems


def agreement_problems(spec, sources, values):
    """Key figures must appear in 2+ different outlets, or in 1 official document."""
    problems = []
    for f in spec["fields"]:
        if not f.get("key") or f["name"] not in values:
            continue
        variants, tol = _num_variants(values[f["name"]]), f.get("tol")

        def has(s):
            nums = _nums_in(" ".join([s.get("title", ""), s.get("snippet", ""), s.get("text", "")]))
            if variants & nums:
                return True
            return bool(tol) and any(abs(float(n) - float(values[f["name"]])) <= tol for n in nums)
        found = [s for s in sources if has(s)]
        official = [s for s in found if s.get("official")]
        outlets = {_domain(s["url"]) for s in found}
        if not official and len(outlets) < 2:
            problems.append(f"{f['name']} = {values[f['name']]}: सिर्फ {len(outlets)} स्रोत में मिला (2 चाहिए या 1 सरकारी)")
    return problems


def number_problems(rendered_text, sources, quotes, allowed):
    """Every number (2+ digits) in the new text must be in the sources, the quotes, the page's old figures,
    or a value the template computed itself (listed in `allowed`)."""
    pool = _nums_in(" ".join([" ".join([s.get("title", ""), s.get("snippet", ""), s.get("text", "")]) for s in sources] +
                             [q["quote"] for q in quotes.values()]))
    allowed = [str(a) for a in allowed if a]
    ok = pool | _nums_in(" ".join(allowed)) | set().union(set(), *[_num_variants(a) for a in allowed])
    missing = []
    for n in sorted(_nums_in(rendered_text)):
        if len(n) == 1 or n in ok or ("." in n and n.rstrip("0").rstrip(".") in ok):
            continue
        missing.append(n)
    return missing


# ---------------------------------------------------------------- independent AI check
def ai_check(spec, text_hi, quotes, sources, values):
    confirm = spec["confirm_query"](values) if spec.get("confirm_query") else ""
    web = search.web(confirm, max_results=4) if confirm else []
    web_text = "\n".join(f"- {h['source']}: {h['title'][:100]} — {h['snippet'][:240]}" for h in web)
    qtext = "\n".join(f"{k}: {v['quote']}  [doc {v.get('source')}]" for k, v in quotes.items())
    order = ("groq_alt", "groq") if config.WRITER != "groq_alt" else ("groq", "groq_alt")
    for budget in (9000, 5000):
        prompt = f"""You are a strict fact-checker for a Hindi website. Today is {livepages.en_date(TODAY)}.
Another AI prepared the NEW TEXT below to update the "latest figures" part of an explainer page about {spec['topic_en']}.
Check EVERY statement in it before it goes live.

NEW TEXT (Hindi):
{text_hi}

VERIFIED QUOTES (each found word-for-word in a document):
{qtext}

DOCUMENTS:
{sources_block(sources, budget)}

WEB SEARCH (just now, query "{confirm}"):
{web_text or "(none)"}

A statement is "supported" only if the quotes, documents or search results clearly confirm it, for the SAME
period (month/quarter/date). Wrong period, wrong number, a forecast presented as released data, or a
comparison with the wrong earlier figure is "contradicted". Do NOT use your own memory.

Return ONLY JSON:
{{"verdict": "PASS" | "FAIL",
  "claims": [{{"claim": "short statement from the new text", "status": "supported" | "unsupported" | "contradicted", "evidence": "doc number or site"}}],
  "notes": "one or two lines in English"}}
PASS only if every statement is supported."""
        try:
            result, judge = llm.ask(prompt, providers=order, temperature=0.0, max_tokens=2500)
            result["judge"] = judge
            result["web"] = [h["url"] for h in web][:5]
            return result
        except llm.TooLarge:
            continue
        except llm.AIUnavailable as e:
            return {"verdict": "UNAVAILABLE", "claims": [], "notes": str(e)[:200]}
    return {"verdict": "UNAVAILABLE", "claims": [], "notes": "prompt too large"}


# ---------------------------------------------------------------- one numeric page
def check_page(key, spec, st, pages):
    cur = st["pages"].get(key, {})
    cur_period = cur.get("period")
    print(f"\n== {key}: page shows {cur_period}")
    sources = gather(spec)
    print(f"  {len(sources)} sources ({sum(1 for s in sources if s['official'])} official)")
    if not sources:
        return _fail(key, st, "कोई स्रोत नहीं मिला (साइट ने GitHub को रोका हो सकता है)")
    values, quotes, problems, used = extract(spec, sources, cur_period)
    period = values.get(spec["period_field"])
    print(f"  extracted by {used}: period={period} values={values}")
    if problems:
        print(f"  checks: {problems}")
    st["fails"].pop(key, None)
    if not period:
        return _unclear_period(key, spec, st, cur, values, quotes, problems, sources)
    if cur_period and period <= cur_period:
        print("  nothing newer than the page")
        if st["pending"].get(key, {}).get("period", "") <= cur_period:
            st["pending"].pop(key, None)          # an old proposal the editor already handled by hand
        return None
    if period_in_future(spec, period):
        problems.append(f"अवधि {period} अभी आई ही नहीं है")
    if st["pending"].get(key, {}).get("period") == period and st["pending"][key].get("emailed"):
        print("  already proposed for review; waiting for the editor")
        return None

    problems += agreement_problems(spec, sources, values)
    try:
        problems += spec["sanity"](values, cur.get("values", {}))
    except (KeyError, ValueError) as e:            # a required figure failed its checks above
        problems.append(f"जाँच पूरी नहीं हो सकी, ज़रूरी आंकड़ा नहीं: {e}")
    try:
        blocks, allowed = spec["render"](values, cur.get("values", {}), sources, quotes)
    except (KeyError, ValueError) as e:
        blocks, allowed = {}, []
        problems.append(f"नया हिस्सा नहीं बन सका, ज़रूरी आंकड़ा नहीं: {e}")
    text_hi = "\n".join(plain(v) for k, v in blocks.items() if not k.endswith("-src"))
    missing = number_problems(text_hi, sources, quotes, allowed + list(cur.get("values", {}).values())) if blocks else []
    if missing:
        problems.append(f"ये संख्याएँ किसी स्रोत में नहीं मिलीं: {', '.join(missing)}")
    check = ai_check(spec, text_hi, quotes, sources, values) if blocks else {"verdict": "SKIPPED", "claims": []}
    if check.get("verdict") == "UNAVAILABLE" and not problems:
        print(f"  ! fact-check AI unavailable ({check.get('notes')}); will try again next run")
        return "ai-unavailable"
    if check.get("verdict") != "PASS":
        problems.append(f"AI फैक्ट-चेक: {check.get('verdict')} ({check.get('notes', '')[:160]})")

    proposal = {"period": period, "values": values, "quotes": quotes, "blocks": blocks, "problems": problems,
                "check": check, "date": TODAY.isoformat(),
                "sources": [{"title": s.get("title", ""), "url": s["url"], "source": s["source"], "official": s["official"]}
                            for s in sources]}
    _write_preview(key, spec, proposal)
    if not problems and MODE == "auto":
        try:
            apply(key, spec, proposal, st, pages)
            return "updated"
        except MissingBlock as e:
            proposal["problems"].append(f"पेज पर निशान (id) नहीं मिला: {e}")
        except Exception as e:  # noqa: BLE001
            proposal["problems"].append(f"Blogger में सेव नहीं हुआ: {str(e)[:200]}")
    if not proposal["problems"]:
        proposal["problems"] = ["GLOSSARY_MODE=review: सभी जाँच पास, पर अपने-आप अपडेट बंद है"]
    proposal["emailed"] = True
    st["pending"][key] = proposal
    email_review(key, spec, proposal, cur)
    return "review"


def _unclear_period(key, spec, st, cur, values, quotes, problems, sources):
    """Figures were found but their month/date could not be confirmed. If a key figure differs from the
    page, a new release may be out: tell the editor once (never silently miss an update)."""
    old = cur.get("values", {})
    changed = []
    for f in spec["fields"]:
        if f.get("key") and f["name"] in values and f["name"] in old:
            try:
                differs = abs(float(values[f["name"]]) - float(old[f["name"]])) > float(f.get("tol") or 0.001)
            except ValueError:
                differs = values[f["name"]] != old[f["name"]]
            if differs:
                changed.append(f"{f['name']}: पेज पर {old[f['name']]}, स्रोत में {values[f['name']]}")
    if not changed:
        print("  no released figure found (normal before a release)")
        return None
    sig = "unclear:" + hashlib.sha1(json.dumps(sorted(changed), ensure_ascii=False).encode()).hexdigest()[:12]
    if sig in st["alerts"].get(key, []):
        print("  unclear period, already reported")
        return None
    st["alerts"].setdefault(key, []).append(sig)
    print(f"  ! figures differ from the page but the period is unclear: {changed}")
    rows = "".join(f"<li>{E(c)}<br><span style='font-size:12px;color:#666'>{E(quotes.get(c.split(':')[0], {}).get('quote', ''))}</span></li>"
                   for c in changed)
    notify.send(f"[शब्दकोश • जाँच ज़रूरी] {spec['title_hi']}: नए आंकड़े हो सकते हैं",
                f"""<div style="font-family:Arial,sans-serif;max-width:680px">
<p style="font-size:16px;font-weight:700">✋ {E(spec['title_hi'])}: स्रोतों में पेज से अलग आंकड़े मिले, पर उनकी अवधि (महीना/तारीख) पक्की नहीं हुई</p>
<p>पेज नहीं बदला गया। कृपया सरकारी स्रोत देखकर तय करें कि नया आंकड़ा आया है या नहीं:
<a href="{E(config.SITE_URL + spec['path'])}">{E(config.SITE_URL + spec['path'])}</a></p>
<ul>{rows}</ul><p style="color:#b26a00">जाँच में आई दिक्कतें: {E('; '.join(problems)[:600])}</p>
<p>स्रोत: {' · '.join(f"<a href='{E(s['url'])}'>{E(s['source'])}</a>" for s in sources[:6])}</p></div>""")
    return "unclear"


def period_in_future(spec, period):
    if spec["period_field_type"] == "date":
        return dt.date.fromisoformat(period) > TODAY
    if spec["period_field_type"] == "month":
        return period > TODAY.strftime("%Y-%m")
    return False


def apply(key, spec, proposal, st, pages):
    if not proposal.get("blocks"):
        raise SystemExit("इस प्रस्ताव में लागू करने लायक नया हिस्सा नहीं बना — पेज हाथ से अपडेट करें या dismiss करें।")
    if config.DRY_RUN:
        print(f"  (dry run) would update {spec['path']}")
        return
    page = pages.get(spec["path"])
    content = page["content"]
    for block_id, inner in proposal["blocks"].items():
        content = replace_block(content, block_id, inner)
    content = set_checked_date(content, TODAY)
    pages.save(spec["path"], content)
    again = pages.get(spec["path"])["content"]
    for block_id, inner in proposal["blocks"].items():     # read back: every block must be there
        if plain(inner)[:60] not in plain(again):
            raise RuntimeError(f"after saving, block {block_id} is not on the page")
    st["pages"][key] = {"period": proposal["period"], "values": proposal["values"], "updated": TODAY.isoformat(),
                        "sources": [s["url"] for s in proposal["sources"]][:6]}
    st["pending"].pop(key, None)
    print(f"  ✅ {spec['path']} updated to {proposal['period']}")
    email_updated(key, spec, proposal)


def _fail(key, st, why):
    n = st["fails"].get(key, {}).get("count", 0) + 1
    st["fails"][key] = {"count": n, "why": why, "date": TODAY.isoformat()}
    print(f"  ! {why} (failure {n} in a row)")
    if n in (3, 10) or (n > 10 and n % 7 == 0):      # don't email every day
        notify.send(f"[शब्दकोश] {key}: आंकड़े जाँच नहीं पाए ({n} दिन से)",
                    f"<p>{E(livepages.PAGES[key]['path'])}</p><p>{E(why)}</p>"
                    "<p>पेज बदला नहीं गया है। कृपया आंकड़े एक बार खुद देख लें।</p>")
    return "failed"


# ---------------------------------------------------------------- rule pages: alerts only
def check_alert(key, spec, st):
    print(f"\n== alert: {key}")
    sources = []
    seen = set()
    for q in spec["queries"]:
        for h in search.news(q, timelimit="w", max_results=6):
            if h["url"] not in seen:
                seen.add(h["url"])
                sources.append({**h, "text": search.article_text(h["url"], max_chars=3000), "official": is_official(h["url"])})
    if not sources:
        print("  no news this week")
        return None
    rules = "\n".join(f"- {r}" for r in spec["rules_en"])
    prompt = f"""Today is {livepages.en_date(TODAY)}. Our Hindi explainer page about {spec['topic_en']} states these rules:
{rules}

Do the news reports below say that any of these rules has been CHANGED (announced, notified, or taking effect)
in the last 14 days? Proposals, demands, rumours and old news do not count.
Copy an EXACT quote (20-300 characters, character-for-character from one report) as evidence.

REPORTS:
{sources_block(sources, 9000)}

Return JSON: {{"changed": true/false, "rule": "which rule", "what_en": "what changed, one sentence", "quote": "exact text", "source": <report number>}}"""
    try:
        data, _ = llm.ask(prompt, providers=("groq", "groq_alt"), temperature=0.0, max_tokens=800)
    except llm.AIUnavailable as e:
        print(f"  ! AI unavailable: {e}")
        return None
    if not data.get("changed"):
        print("  no rule change")
        return None
    good, _ = factcheck.verify_quotes([{"quote": data.get("quote", ""), "source": data.get("source")}], sources)
    if not good:
        print("  claimed change but the quote is not in the report; ignored")
        return None
    sig = hashlib.sha1(factcheck.norm(data["quote"]).encode()).hexdigest()[:12]
    if sig in st["alerts"].get(key, []):
        return None
    st["alerts"].setdefault(key, []).append(sig)
    st["alerts"][key] = st["alerts"][key][-30:]
    n = data.get("source")
    src = sources[n - 1] if isinstance(n, int) and 0 < n <= len(sources) else {}
    notify.send(f"[शब्दकोश • नियम बदला?] {spec['title_hi']}",
                f"""<div style="font-family:Arial,sans-serif;max-width:680px">
<p style="font-size:16px;font-weight:700">⚠️ खबरों के मुताबिक {E(spec['title_hi'])} पेज का कोई नियम बदल सकता है</p>
<p><b>नियम:</b> {E(str(data.get('rule', '')))}<br><b>क्या बदला:</b> {E(str(data.get('what_en', '')))}</p>
<p style="background:#f6f6f6;padding:10px;border-radius:8px">"{E(data['quote'])}"<br>
<a href="{E(src.get('url', ''))}">{E(src.get('source', ''))}</a></p>
<p>पेज अपने-आप नहीं बदला गया है। सरकारी स्रोत से पुष्टि करके पेज अपडेट करें:
<a href="{E(config.SITE_URL + spec['path'])}">{E(config.SITE_URL + spec['path'])}</a></p></div>""")
    return "alert"


# ---------------------------------------------------------------- emails + previews
def _blocks_html(blocks):
    return "".join(f"<div style='border:1px dashed #ccc;padding:8px;margin:8px 0'><div style='font-size:11px;color:#999'>{E(k)}</div>"
                   f"{v if not k.endswith('-src') else '<ul>' + v + '</ul>'}</div>" for k, v in blocks.items())


def email_updated(key, spec, p):
    rows = "".join(f"<li>{E(k)}: <b>{E(str(v))}</b></li>" for k, v in p["values"].items())
    notify.send(f"[शब्दकोश • अपडेट हुआ] {spec['title_hi']}: {spec['describe'](p['period'])}",
                f"""<div style="font-family:Arial,sans-serif;max-width:680px">
<p style="font-size:16px;font-weight:700">✅ {E(spec['title_hi'])} पेज के आंकड़े अपडेट हुए — कृपया एक बार देख लें</p>
<p><a href="{E(config.SITE_URL + spec['path'])}" style="background:#111;color:#fff;padding:10px 16px;border-radius:8px;text-decoration:none">पेज खोलें</a></p>
<p>सभी जाँच पास: उद्धरण स्रोत में मिले, मुख्य आंकड़े 2+ स्रोतों या सरकारी दस्तावेज़ में, संख्याओं की जाँच, और दूसरे AI ({E(str(p['check'].get('judge', '')))}) का फैक्ट-चेक।</p>
<ul>{rows}</ul>{_blocks_html(p['blocks'])}</div>""")


def email_review(key, spec, p, cur):
    probs = "".join(f"<li>{E(x)}</li>" for x in p["problems"])
    rows = "".join(f"<tr><td style='padding:4px 8px'>{E(k)}</td><td style='padding:4px 8px'>{E(str(cur.get('values', {}).get(k, '—')))}</td>"
                   f"<td style='padding:4px 8px'><b>{E(str(v))}</b></td><td style='padding:4px 8px;font-size:12px;color:#666'>{E(p['quotes'].get(k, {}).get('quote', '')[:140])}</td></tr>"
                   for k, v in p["values"].items())
    claims = "".join(f"<li>{E(c.get('claim', ''))} — <b>{E(c.get('status', ''))}</b></li>" for c in p["check"].get("claims", []))
    srcs = "".join(f"<li><a href='{E(s['url'])}'>{E(s['source'])}</a>{' (सरकारी)' if s['official'] else ''}</li>" for s in p["sources"])
    run = f"https://github.com/{config.REPO}/actions/workflows/glossary.yml" if config.REPO else "GitHub > Actions > Glossary refresh"
    notify.send(f"[शब्दकोश • जाँच ज़रूरी] {spec['title_hi']}: {spec['describe'](p['period'])}",
                f"""<div style="font-family:Arial,sans-serif;max-width:720px">
<p style="font-size:16px;font-weight:700">✋ नए आंकड़े मिले, पर पेज अपने-आप नहीं बदला गया — आपकी जाँच ज़रूरी है</p>
<p>पेज: <a href="{E(config.SITE_URL + spec['path'])}">{E(spec['title_hi'])}</a> · अभी पेज पर: {E(spec['describe'](cur.get('period')) if cur.get('period') else '—')} · नया: <b>{E(spec['describe'](p['period']))}</b></p>
<p><b>क्यों रुका:</b></p><ul style="color:#b26a00">{probs}</ul>
<table style="border-collapse:collapse;font-size:14px"><tr><th align=left>आंकड़ा</th><th align=left>अभी</th><th align=left>नया</th><th align=left>उद्धरण</th></tr>{rows}</table>
<h3>प्रस्तावित नया हिस्सा</h3>{_blocks_html(p['blocks'])}
<h3>AI फैक्ट-चेक: {E(str(p['check'].get('verdict')))}</h3><ul>{claims}</ul>
<h3>स्रोत</h3><ul>{srcs}</ul>
{_how_to(run, key, bool(p['blocks']))}</div>""")


def _how_to(run, key, can_apply):
    if not can_apply:
        return ("<p style='background:#fff8e1;padding:10px;border-radius:8px'>इस बार लागू करने लायक हिस्सा नहीं बना "
                f"(ज़रूरी आंकड़े जाँच में फेल)। पेज हाथ से अपडेट करें, फिर <a href='{E(run)}'>{E(run)}</a> → Run workflow → "
                f"action <b>dismiss</b>, page <b>{E(key)}</b>।</p>")
    return (f"<p style='background:#fff8e1;padding:10px;border-radius:8px'><b>सब सही हो तो लागू करें:</b> <a href='{E(run)}'>{E(run)}</a>"
            f" → \"Run workflow\" → action <b>apply</b>, page <b>{E(key)}</b>.<br>गलत हो तो action <b>dismiss</b>, page "
            f"<b>{E(key)}</b> (यह अवधि फिर नहीं पूछी जाएगी)।</p>")


def _write_preview(key, spec, p):
    os.makedirs(OUT_DIR, exist_ok=True)
    with open(f"{OUT_DIR}/{key}.json", "w", encoding="utf-8") as f:
        json.dump(p, f, ensure_ascii=False, indent=1)
    with open(f"{OUT_DIR}/{key}.html", "w", encoding="utf-8") as f:
        f.write(f"<meta charset=utf-8><h1>{E(key)} → {E(p['period'])}</h1><ul>" +
                "".join(f"<li>{E(x)}</li>" for x in p["problems"]) + "</ul>" + _blocks_html(p["blocks"]))


# ---------------------------------------------------------------- entry points
def check_all(only=None):
    st = load_state()
    keys = config.GROQ_KEYS
    if keys:
        turn = int(st.get("groq_turn", 0)) % len(keys)
        llm.use_groq_keys(keys[turn:] + keys[:turn])
        st["groq_turn"] = turn + 1
    pages = None if config.DRY_RUN else Pages()
    results = {}
    for key, spec in livepages.PAGES.items():
        if only and key != only:
            continue
        try:
            if spec["kind"] == "data":
                results[key] = check_page(key, spec, st, pages)
            else:
                results[key] = check_alert(key, spec, st)
        except llm.AIUnavailable as e:
            print(f"  ! AI unavailable, will try tomorrow: {e}")
            results[key] = "ai-unavailable"
        except Exception:  # noqa: BLE001
            err = traceback.format_exc()
            print(err)
            results[key] = _fail(key, st, err.strip().splitlines()[-1][:300])
    print("\nRESULTS:", json.dumps(results, ensure_ascii=False))
    save_state(st)
    push_state(f"live data: {NOW:%Y-%m-%d %H:%M} IST")


def apply_pending(key):
    st = load_state()
    p = st["pending"].get(key)
    if not p:
        raise SystemExit(f"No pending update for '{key}'. Pending: {list(st['pending'])}")
    apply(key, livepages.PAGES[key], p, st, Pages())
    save_state(st)
    push_state(f"live data: applied {key} {p['period']}")


def dismiss_pending(key):
    st = load_state()
    p = st["pending"].get(key)
    if not p:
        raise SystemExit(f"No pending update for '{key}'.")
    p["dismissed"] = True        # stays pending with emailed=True, so the same period is not proposed again
    save_state(st)
    push_state(f"live data: dismissed {key} {p['period']}")
    print(f"dismissed {key} {p['period']}")


def render_current(key):
    """Preview what the templates make from the figures already on record (no AI, no network)."""
    st = load_state()
    cur = st["pages"][key]
    spec = livepages.PAGES[key]
    blocks, _ = spec["render"](cur["values"], cur.get("prev_values", {}), [], {})
    _write_preview(key, spec, {"period": cur["period"], "values": cur["values"], "blocks": blocks, "problems": []})
    for k, v in blocks.items():
        print(f"--- {k}\n{v}\n")


def main(argv):
    action = argv[1] if len(argv) > 1 else "check"
    key = argv[2] if len(argv) > 2 and argv[2] not in ("", "all") else None
    if action == "check":
        check_all(key)
    elif action == "apply":
        apply_pending(key)
    elif action == "dismiss":
        dismiss_pending(key)
    elif action == "render":
        render_current(key)
    else:
        raise SystemExit(f"unknown action {action}")


if __name__ == "__main__":
    try:
        main(sys.argv)
    except SystemExit:
        raise
    except Exception:
        notify.send("[शब्दकोश] refresh run failed", f"<pre>{E(traceback.format_exc())[:5000]}</pre>")
        raise
