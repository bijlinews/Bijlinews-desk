"""Which शब्दकोश (glossary) pages do our readers need? Weekly report, never publishes anything.

1. Reads every post published on the blog in the last DAYS days (public Blogger feed, full text).
2. AI reads the articles in small batches and lists the terms an ordinary Hindi reader may not understand
   (economy, money, markets, law, government schemes, technology) exactly as written in the text.
3. Python counts in how many DIFFERENT articles each term really appears (the AI's opinion is not used
   for counting) and drops terms that already have a glossary page (pipeline/explainers.json).
4. A second AI judges the frequent terms: is an evergreen explainer useful (not a one-off event or a
   name), which Hindi title, which official source.
5. Emails a ranked list with example articles, saved in state/glossary_needs.json so the same term
   isn't suggested again for 30 days unless it shows up much more often.

Run: python -m pipeline.glossary_needs   (workflow "Glossary refresh", weekly, or action "needs")
"""
import datetime as dt
import html
import json
import os
import re
import traceback

import requests

from . import config, explainers, llm, notify

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
NOW = dt.datetime.now(IST)
DAYS = int(os.environ.get("NEEDS_DAYS", "30"))
MIN_ARTICLES = int(os.environ.get("NEEDS_MIN_ARTICLES", "3"))   # a term must appear in this many articles
MAX_POSTS = 150
STATE = "state/glossary_needs.json"
OUT = "out/needs"
E = html.escape


# ---------------------------------------------------------------- 1. our articles
def recent_posts():
    since = (NOW - dt.timedelta(days=DAYS)).strftime("%Y-%m-%dT%H:%M:%S+05:30")
    r = requests.get(f"{config.SITE_URL}/feeds/posts/default", timeout=60,
                     params={"alt": "json", "max-results": MAX_POSTS, "published-min": since})
    r.raise_for_status()
    posts = []
    for e in r.json().get("feed", {}).get("entry", []) or []:
        link = next((l["href"] for l in e.get("link", []) if l.get("rel") == "alternate"), "")
        body = (e.get("content") or e.get("summary") or {}).get("$t", "")
        text = plain(body)
        if len(text) < 300:
            continue
        posts.append({"title": e["title"]["$t"], "url": link, "date": e["published"]["$t"][:10], "text": text})
    return posts


def plain(s):
    s = re.sub(r"<(script|style)\b.*?</\1>", " ", s or "", flags=re.S | re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


# ---------------------------------------------------------------- 2. AI lists hard terms
def find_terms(posts, batch=8):
    found = {}
    for i in range(0, len(posts), batch):
        chunk = posts[i:i + batch]
        docs = "\n\n".join(f"[{n}] {p['title']}\n{p['text'][:1400]}" for n, p in enumerate(chunk, 1))
        prompt = f"""You help the editor of a Hindi news website for ordinary readers (not experts).
Read the articles below and list the TERMS a typical Hindi reader may not understand and would benefit from a
short explainer page: concepts from economy, money and banking, share market, taxes, law and courts, government
schemes and institutions, technology. Examples of good terms: "रेपो रेट", "राजकोषीय घाटा", "FPI", "IPO", "GST",
"लुकआउट सर्कुलर", "न्यूनतम समर्थन मूल्य (MSP)".

NOT terms: names of people, companies, teams, places; one-off events; everyday words; cricket/film jargon
(unless it is a rule readers often ask about); words already plain to everyone.

Copy every term EXACTLY as it is written in the article (same spelling, Hindi or English).

ARTICLES:
{docs}

Return JSON: {{"terms": [{{"term": "exactly as in the text", "en": "the concept in English, 1-4 words",
 "category": "economy|money|market|tax|law|government|technology|other", "articles": [article numbers]}}]}}"""
        try:
            data, _ = llm.ask(prompt, providers=("groq", "groq_alt"), temperature=0.1, max_tokens=2500)
        except llm.TooLarge:
            if batch > 2:
                return _merge(found, find_terms(posts[i:], batch=batch // 2))
            continue
        except llm.AIUnavailable as e:
            print(f"  ! AI unavailable for batch {i // batch + 1}: {e}")
            continue
        for t in data.get("terms") or []:
            term = str(t.get("term") or "").strip()
            en = re.sub(r"\s+", " ", str(t.get("en") or "").lower()).strip()
            if not term or not en or len(term) > 60:
                continue
            item = found.setdefault(en, {"en": en, "forms": set(), "category": t.get("category", "other")})
            item["forms"].add(term)
        print(f"  batch {i // batch + 1}: {len(found)} concepts so far")
    return found


def _merge(a, b):
    for k, v in b.items():
        a.setdefault(k, {"en": k, "forms": set(), "category": v["category"]})["forms"] |= v["forms"]
    return a


# ---------------------------------------------------------------- 3. Python counts real mentions
def count(found, posts):
    covered = {f.lower() for forms in explainers._load().values() for f in forms}
    pages = explainers._load()
    rows = []
    for en, item in found.items():
        forms = sorted(item["forms"], key=len, reverse=True)
        pats = [re.compile(explainers._pattern(f).pattern, re.I) if f.isascii() else explainers._pattern(f) for f in forms]
        hits = []
        for p in posts:
            for f, pat in zip(forms, pats):
                if pat.search(p["text"]):
                    hits.append({"title": p["title"], "url": p["url"], "date": p["date"], "form": f})
                    break
        page = next((url for url, fs in pages.items() if {x.lower() for x in fs} & {f.lower() for f in forms}), None)
        if page or any(f.lower() in covered for f in forms):
            item["covered_by"] = page
        rows.append({"en": en, "forms": forms, "category": item["category"], "articles": len(hits), "hits": hits,
                     "covered_by": item.get("covered_by")})
    rows.sort(key=lambda r: -r["articles"])
    return rows


# ---------------------------------------------------------------- 4. second AI: is a page useful?
def judge(cands, existing_titles):
    if not cands:
        return []
    lines = "\n".join(f'{i}. "{c["forms"][0]}" ({c["en"]}) — in {c["articles"]} articles, e.g. '
                      + "; ".join(h["title"][:70] for h in c["hits"][:3]) for i, c in enumerate(cands, 1))
    prompt = f"""You are the editor of a Hindi news website's glossary (शब्दकोश) of explainer pages for ordinary readers.
Existing pages: {", ".join(existing_titles)}.

These terms appeared in several of our recent news articles:
{lines}

For each term decide if a NEW evergreen explainer page is worth writing:
- YES only if: ordinary readers likely don't understand it, it will keep coming up in news (not a one-off event,
  person, company or match), and a page can be built from official sources (RBI, SEBI, ministries, laws, NSE/BSE).
- NO if it is a name, a one-off event, too narrow, too technical for our readers, or already covered by an
  existing page (say which).
Do not use your knowledge to add facts; only judge usefulness.

Return JSON: {{"terms": [{{"n": <number>, "page": true/false, "reason_hi": "one short Hindi sentence",
 "title_hi": "suggested page title like 'X क्या है? ...' (only if page)", "slug": "english-slug-kya-hai (only if page)",
 "official_source": "which official source to use (only if page)", "priority": 1-3 (1 = most useful)}}]}}"""
    order = ("groq_alt", "groq")
    try:
        data, judge_by = llm.ask(prompt, providers=order, temperature=0.0, max_tokens=3000)
    except llm.AIUnavailable as e:
        print(f"  ! judge unavailable: {e}")
        return [dict(c, page=None, reason_hi="AI जाँच नहीं हो सकी") for c in cands]
    by_n = {t.get("n"): t for t in data.get("terms") or [] if isinstance(t, dict)}
    out = []
    for i, c in enumerate(cands, 1):
        t = by_n.get(i, {})
        out.append(dict(c, page=t.get("page"), reason_hi=t.get("reason_hi", ""), title_hi=t.get("title_hi", ""),
                        slug=t.get("slug", ""), official_source=t.get("official_source", ""),
                        priority=t.get("priority", 3), judge=judge_by))
    return out


# ---------------------------------------------------------------- 5. report
def load_state():
    try:
        with open(STATE, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {"suggested": {}}


def run():
    st = load_state()
    keys = config.GROQ_KEYS
    if keys:
        turn = int(st.get("groq_turn", 0)) % len(keys)
        llm.use_groq_keys(keys[turn:] + keys[:turn])
        st["groq_turn"] = turn + 1
    posts = recent_posts()
    print(f"{len(posts)} posts in the last {DAYS} days")
    found = find_terms(posts)
    rows = count(found, posts)
    frequent = [r for r in rows if r["articles"] >= MIN_ARTICLES]
    new = [r for r in frequent if not r["covered_by"]]
    covered = [r for r in frequent if r["covered_by"]]
    today = NOW.strftime("%Y-%m-%d")
    fresh = []
    for r in new:
        prev = st["suggested"].get(r["en"])
        recent = prev and (NOW.date() - dt.date.fromisoformat(prev["date"])).days < 30
        if recent and r["articles"] < prev["articles"] * 1.5 and not prev.get("rejected_by_ai"):
            continue                       # already suggested this month, not much more frequent
        fresh.append(r)
    judged = judge(fresh[:25], existing_titles=_existing_titles())
    for r in judged:
        st["suggested"][r["en"]] = {"date": today, "articles": r["articles"], "page": r.get("page"),
                                    "rejected_by_ai": r.get("page") is False}
    yes = sorted([r for r in judged if r.get("page")], key=lambda r: (r.get("priority", 3), -r["articles"]))
    no = [r for r in judged if r.get("page") is False]
    st["last_run"] = {"date": today, "posts": len(posts), "concepts": len(rows), "frequent": len(frequent),
                      "suggest": [r["forms"][0] for r in yes]}
    report_html = _report(posts, yes, no, covered)
    os.makedirs(OUT, exist_ok=True)
    with open(f"{OUT}/report.html", "w", encoding="utf-8") as f:
        f.write("<meta charset=utf-8>" + report_html)
    with open(f"{OUT}/all_terms.json", "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=1, default=list)
    print(f"suggest {len(yes)}: {[r['forms'][0] for r in yes]}; not needed {len(no)}; already covered {len(covered)}")
    if yes:
        notify.send(f"[शब्दकोश • सुझाव] {len(yes)} नए शब्दों के पेज हमारे पाठकों के काम आएँगे", report_html)
    else:
        print("no new page needed this week; no email")
    if not config.DRY_RUN:
        os.makedirs(os.path.dirname(STATE), exist_ok=True)
        with open(STATE, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False, indent=1)
        from .run import git_push
        git_push([STATE], f"glossary needs: {today}")


def _existing_titles():
    return [p.split("/p/")[-1].replace("-kya-hai.html", "").replace(".html", "") for p in explainers._load()]


def _report(posts, yes, no, covered):
    def ex(r):
        return "<br>".join(f"<a href='{E(h['url'])}'>{E(h['title'][:80])}</a> <span style='color:#999'>({E(h['date'])}, “{E(h['form'])}”)</span>"
                           for h in r["hits"][:3])
    rows = "".join(f"""<tr><td style="padding:8px;border-bottom:1px solid #eee;vertical-align:top"><b style="color:#B00014;font-size:16px">{E(r['forms'][0])}</b>
<br><span style="color:#666">{E(r['en'])} · {r['articles']} लेखों में</span></td>
<td style="padding:8px;border-bottom:1px solid #eee;vertical-align:top">{E(r.get('reason_hi', ''))}<br>
<b>सुझाया शीर्षक:</b> {E(r.get('title_hi', ''))}<br><b>पता:</b> /p/{E(r.get('slug', ''))}.html<br>
<b>स्रोत:</b> {E(r.get('official_source', ''))}<br><span style="font-size:12px">{ex(r)}</span></td></tr>""" for r in yes)
    no_list = ", ".join(f"{E(r['forms'][0])} ({r['articles']})" for r in no) or "—"
    cov = ", ".join(f"{E(r['forms'][0])} → {E(r['covered_by'] or '')} ({r['articles']})" for r in covered) or "—"
    return f"""<div style="font-family:Arial,sans-serif;max-width:760px">
<p style="font-size:16px;font-weight:700">📚 शब्दकोश: हमारे पाठकों को किन शब्दों का पेज चाहिए</p>
<p>पिछले {DAYS} दिनों के {len(posts)} लेख पढ़े। नीचे वे शब्द हैं जो कम से कम {MIN_ARTICLES} अलग-अलग लेखों में आए,
जिनका अभी शब्दकोश पेज नहीं है, और जिन पर दूसरे AI के हिसाब से स्थायी (evergreen) पेज काम का होगा। गिनती Python ने
लेखों के असली टेक्स्ट में की है।</p>
<table style="border-collapse:collapse;width:100%;font-size:14px">{rows or '<tr><td>इस हफ्ते कोई नया शब्द नहीं।</td></tr>'}</table>
<p style="font-size:13px;color:#666"><b>पेज की ज़रूरत नहीं (AI के हिसाब से):</b> {no_list}</p>
<p style="font-size:13px;color:#666"><b>पहले से पेज है (बार-बार आ रहे):</b> {cov}</p>
<p style="background:#fff8e1;padding:10px;border-radius:8px">कोई पेज बनवाना हो तो Claude से कहें: "शब्दकोश सुझाव से
<b>[शब्द]</b> का पेज बनाओ"। कुछ भी अपने-आप प्रकाशित नहीं होता।</p></div>"""


if __name__ == "__main__":
    try:
        run()
    except Exception:
        notify.send("[शब्दकोश] needs report failed", f"<pre>{E(traceback.format_exc())[:5000]}</pre>")
        raise
