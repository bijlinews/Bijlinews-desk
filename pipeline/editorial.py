"""AI steps: pick trends -> build a verified fact sheet -> write ONLY from it -> fact-check.

Why a fact sheet: when the writer was given whole articles (or only headlines) it filled gaps from
its own memory, which is often outdated or wrong. Now the AI first copies facts with an exact quote
from a source; Python throws away any fact whose quote isn't really in that source; the writer sees
only the verified facts; and the final check is done by a different AI plus plain-Python number checks.
"""
import datetime as dt
import json
import re

from . import hindi, config, factcheck, llm, search

SECTIONS = ", ".join(config.ALLOWED_SECTIONS)
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


def today():
    return dt.datetime.now(IST).strftime("%d %B %Y")


# Topics that must never auto-publish. The pipeline saves these as drafts for a human.
SENSITIVE_RULES = """
Mark "sensitive": true ONLY if the story involves any of these:
- death, suicide, murder, or an accident/disaster with victims
- a crime, arrest, FIR or court case, or an allegation/accusation against a named person or company
- communal, caste or religious tension; riots; hate speech
- elections, vote counts, or claims made by/against politicians or parties
- health, medicine, diet or disease advice
- an explicit buy/sell/hold recommendation or target price, crypto tips, betting or gambling
NOT sensitive: ordinary business news - company results, revenue/profit numbers, share price moves,
market updates, product launches, executive appointments or exits, deals and funding.

Mark "blocked": true (cannot be published in India) ONLY if the story would name or identify a victim of
rape or any sexual offence, or identify a child/minor who is accused of a crime, a victim of abuse, or in
sexual content. Otherwise "blocked": false.
"""


def _backup(p):
    return "groq_alt" if p != "groq_alt" else "groq"


# ---------------------------------------------------------------- 1. triage
def triage(trends, known_topics=None):
    """Decide which trends are worth an article for Hindi-speaking Indian readers."""
    known = ", ".join(known_topics or []) or "(none yet)"
    lines = []
    for i, t in enumerate(trends):
        heads = " | ".join(f"{n['title']} ({n['source']})" for n in t["news"][:3])
        how = "Google News top story" if t.get("from") == "news" else f"searches: {t['traffic']}+"
        lines.append(f"{i}. \"{t['title']}\" — {how} — news: {heads}")
    prompt = f"""You are the news editor of बिजली न्यूज़ (bijlinews.com), a Hindi news website for readers in India.
Today is {today()}. Below are topics trending on Google in India right now, with the headlines that explain them.

{chr(10).join(lines)}

For EACH topic decide:
- "relevant": true only if a Hindi-speaking reader in India would care, there is a real news event
  behind it, AND it fits our beats:
  money and markets (शेयर बाजार, बिजनेस, personal finance, taxes, banks, RBI, prices that affect households),
  खेल (Indian cricket first; also big Indian wins in other sports, e.g. Olympic/world events, badminton, chess),
  national India news (भारत: government decisions, schemes, exam/job announcements, weather warnings,
  major events that affect readers), दुनिया (big world events that matter to Indians: trade, visas,
  Indians abroad, wars or disasters with India impact), टेक्नोलॉजी (launches, outages, rules that affect
  Indian users), हेल्थ (public-health advisories, outbreaks, medicine prices/approvals) and मनोरंजन
  (major film/OTT releases and box-office news of big Indian films; NOT gossip or personal lives).
  Mark relevant=false for: celebrity gossip, foreign news with no India angle, club football/tennis/F1
  without an Indian angle, video games, live blogs, live scores, match schedules or previews, lottery or
  result pages, daily price/rate lookups, a generic word, or a brand name with no news.
  Also false when the headlines do not all point to ONE specific event from the last 48 hours (e.g. a trend
  like "odi" or "ind vs eng" whose headlines are about different matches or days).
- "section": exactly one of [{SECTIONS}] or null.
- "sensitive": see rules.
{SENSITIVE_RULES}
- Three scores. We publish only 4 stories a day, so be strict: most topics score low, and that is right.
  "help" 0-4: what the reader gets from it. 4 = it changes the reader's own money, job, exam, studies, travel, health
     or safety (a scheme, rule, price, tax, recruitment, exam date, outage, recall, warning). 3 = many households will feel
     it soon. 2 = important national or world news. 1 = only interesting. 0 = nothing.
     For खेल and मनोरंजन: 4 only for a final, a series win, a squad or auction decision or a rule change; else 0-2.
  "search" 0-3: will many people type a question about it in Google in Hindi in the next days (who is eligible, last
     date, new rate, what does it mean)? 3 = surely, 2 = quite a few, 1 = few, 0 = no.
  "fresh" 0-3: what we can add to what big sites already have. 3 = we can explain clearly what changed, who is
     affected and what to do now; 2 = partly; 1 = we would only repeat the same report; 0 = nothing to add.
  Politicians' statements and replies, candidate lists, party quarrels, actors' remarks, one company's sales or share
  price: "help" at most 1 and "fresh" at most 1.
- "local_crime": true if it is about one shooting, murder, theft, arrest, court case or accident in one place, however
  shocking (readers elsewhere can do nothing with it). false for a storm, outbreak, fraud method or danger that can hit many.
- "question": the ONE question a reader would type in Google about it, in Hindi (e.g. "8वां वेतन आयोग कब से लागू होगा").
- "query": a short English news-search query that finds THIS specific event (include the full name of the
  person/team/company and the event, e.g. "Sunny Deol Suryaa release postponed"), not just the trend word.
- "topic": a short HINDI topic tag (1-4 words) naming the ongoing SUBJECT readers would follow, so that
  several stories can share it — not this story's headline. Good: "8वां वेतन आयोग", "CAT 2026",
  "भारत बनाम श्रीलंका", "IBPS क्लर्क भर्ती", "सोने का भाव", "चक्रवात अकवान", "IPL 2027 ऑक्शन", "RBI मौद्रिक नीति".
  Bad: a full sentence, a date, a section name ({SECTIONS}), a vague word ("खबर", "क्रिकेट", "बाजार"),
  or the name of a private person. If one of these existing tags fits, reuse it EXACTLY: {known}.
  Use null when there is no clear subject.

For a topic with "relevant": false return only {{"index": 0, "relevant": false}}.
Return JSON: {{"topics": [{{"index": 0, "relevant": true, "section": "...", "sensitive": false, "blocked": false,
"help": 3, "search": 2, "fresh": 2, "local_crime": false, "question": "...", "query": "...", "topic": "..."}}]}}"""
    data, _ = llm.ask(prompt, providers=(config.TRIAGE, _backup(config.TRIAGE)), temperature=0.2, max_tokens=3000)
    out = [t for t in (llm.as_dict(data).get("topics") or []) if isinstance(t, dict)]
    for t in out:
        t["priority"] = topic_score(t)
    return out


def topic_score(t):
    """help (0-4) + search (0-3) + fresh (0-3) = 0-10. Added up here, so the AI can't give a 9 for everything."""
    total, crime = 0, t.get("local_crime") is True         # one local crime never reaches the pass mark
    for key, top in (("help", 1 if crime else 4), ("search", 3), ("fresh", 1 if crime else 3)):
        try:
            total += max(0, min(top, int(float(t.get(key) or 0))))
        except (TypeError, ValueError):
            pass
    return total


def big_change(old_title, topic):
    """We wrote about this event in the last 3 days: is the new report a big new development? No answer = no."""
    heads = " | ".join(n.get("title", "") for n in (topic.get("news") or [])[:4])
    try:
        res, _ = llm.ask(f"""We already published this Hindi news story: "{old_title}"
New report: "{topic['title']}" — {heads}

Is it a different event, or the same event with a BIG new development that readers must know (a final decision, a new
official rule, date or price, a clear change in what they should do)? More reactions, details, statements or a slightly
changed number are NOT big. A round-up or a second report about the same wave of events, or the same event told with another
company or person in front, is the SAME event.
Return JSON: {{"different_event": false, "big_change": false}}""",
                         providers=(config.TRIAGE, _backup(config.TRIAGE)), temperature=0.0, max_tokens=800)
    except llm.AIUnavailable:
        return False
    res = llm.as_dict(res)
    return res.get("different_event") is True or res.get("big_change") is True


# ---------------------------------------------------------------- 2. fact sheet
def _sources_block(sources, budget):
    out, used = [], 0
    per = max(600, budget // max(1, len(sources)))
    for i, s in enumerate(sources, 1):
        body = (s.get("text") or s.get("snippet") or "")[:per]
        block = f"[{i}] {s['source']} ({s.get('published', '')[:16]}) — {s['title']}\n{body}"
        if used + len(block) > budget:
            break
        out.append(block)
        used += len(block)
    return "\n\n".join(out)


def extract_facts(topic, sources):
    """The fact sheet, read in two halves: 3 reports at a time, so each one is read at length and not only its first
    lines (ten reports at once left about 1,100 characters each, and articles of 130 words).
    Returns (verified_facts, rejected_facts, event_en, provider)."""
    full = [i for i, s in enumerate(sources) if len(s.get("text") or "") >= 400]
    rest = [i for i in range(len(sources)) if i not in full]
    groups = [full[:3], full[3:6]] if len(full) >= 4 else [full + rest[:4]]
    good, bad, event, used, last = [], [], "", "", None
    for g in [g for g in groups if g]:
        try:
            a, b, ev, used = _extract(topic, [sources[i] for i in g])
        except llm.AIUnavailable as e:
            last = e
            continue
        for f in a + b:                       # source numbers of the whole list, not of this half
            n = f.get("source")
            f["source"] = g[n - 1] + 1 if isinstance(n, int) and 0 < n <= len(g) else None
        good += [f for f in a if not _same_fact(f, good)]
        bad += b
        event = event or ev
    if not used:
        raise llm.AIUnavailable(f"fact sheet failed: {last}")
    if len(groups) > 1:
        print(f"  facts together: {len(good)}")
    return good[:30], bad, event, used


def _same_fact(f, facts):
    words = lambda x: set(re.findall(r"[\w\u0900-\u097F]+", str(x.get("fact_hi") or "").lower()))
    mine = words(f)
    for o in facts:
        other = words(o)
        if mine and other and len(mine & other) / min(len(mine), len(other)) >= 0.8:
            return True
    return False


def _extract(topic, sources):
    """One reading. Returns (verified_facts, rejected_facts, event_en, provider)."""
    last = None
    for p in (config.WRITER, _backup(config.WRITER)):
        for budget in (11000, 7000, 5000, 3500):
            prompt = f"""Today is {today()}. Read the news reports below about "{topic}" and list the facts they state.

RULES
- Copy each fact's evidence as an EXACT quote: a continuous piece of text copied character-for-character from
  ONE report (20–200 characters). Do not translate, shorten or fix the quote.
- Only facts about this specific news event. Skip ads, related-story links, opinions and rumours.
- Never add anything from your own knowledge.
- If reports disagree on a fact, include both versions with their own quotes and say so in "fact_hi".
- Note when it happened if the report says so.
- In "fact_hi", keep names of people, places, teams, companies and all abbreviations exactly as the report
  writes them (Latin letters are fine, e.g. "TRC", "SEBI", "Nvidia"). NEVER expand or translate an
  abbreviation unless the report itself spells it out; do not guess what it stands for.

REPORTS:
{_sources_block(sources, budget)}

Return JSON: {{"event_en": "one English sentence: what happened, who, when",
 "facts": [{{"fact_hi": "the fact in simple Hindi", "quote": "exact text from the report", "source": 1}}]}}
List 12 to 25 facts, most important first. First look for what a reader can USE: who is affected or eligible, amounts, old
and new rate or rule, dates and last dates, documents, how to apply or check, official website or helpline, what is
open or closed. Then the background the reports give (earlier events, who is involved, reasons, what happens next)."""
            try:
                data, used = llm.ask(prompt, providers=(p,), temperature=0.0, max_tokens=4000)
            except llm.TooLarge as e:
                last = e
                continue
            except llm.AIUnavailable as e:
                last = e
                break
            good, bad = factcheck.verify_quotes(data.get("facts", []), sources)
            print(f"  facts: {len(good)} verified, {len(bad)} rejected (quote not found) — by {used}")
            return good, bad, data.get("event_en", ""), used
    raise llm.AIUnavailable(f"fact sheet failed: {last}")


# ---------------------------------------------------------------- 3. write
def _facts_block(facts, with_quotes=False, budget=9000):
    out, used = [], 0
    for i, f in enumerate(facts, 1):
        line = f"F{i}. {f.get('fact_hi', '')} [स्रोत {f.get('source')}]"
        if with_quotes:
            line += f"\n    quote: \"{f.get('quote', '')}\""
        if used + len(line) > budget:
            break
        out.append(line)
        used += len(line)
    return "\n".join(out)


def write(topic, section, facts, event_en, sources=None, question=""):
    """The article; a thin one is written once more with all the facts, and the longer version is kept."""
    article = _write(topic, facts, event_en, sources, question)
    n = body_words(article)
    if n < 380 and len(facts) >= 10:
        print(f"  article has only {n} words for {len(facts)} facts: asking for the full version")
        try:
            more = _write(topic, facts, event_en, sources, question, short=n)
            if body_words(more) > n:
                article = more
        except llm.AIUnavailable as e:
            print(f"  ! full version not available ({str(e)[:80]})")
    print(f"  written: {body_words(article)} words")
    return article


def body_words(article):
    return len(re.sub(r"<[^>]+>", " ", str(article.get("body_html") or "")).split())


def _write(topic, facts, event_en, sources=None, question="", short=0):
    last = None
    for p in (config.WRITER, _backup(config.WRITER)):
        for room in (6000, 4500):          # room for a long article; less if the free plan refuses
            try:
                article, _ = llm.ask(_write_prompt(topic, facts, event_en, sources, question, short), providers=(p,),
                                     temperature=0.3, max_tokens=room)
                article = llm.as_dict(article)    # some models wrap the article in a list
                if not article:
                    raise llm.AIUnavailable(f"{p}: writer reply was not an article")
                article["_writer"] = p
                return article
            except llm.TooLarge as e:
                last = e
                continue
            except llm.AIUnavailable as e:
                last = e
                break
    raise llm.AIUnavailable(f"no writer available: {last}")


def _outlets_block(sources):
    if not sources:
        return "(not given)"
    return "\n".join(f"स्रोत {i} = {s.get('source') or 'report'}" for i, s in enumerate(sources, 1))


FAQ_RULE = """- "faq": exactly 3 {"q": "a question readers ask, in Hindi", "a": "1-2 sentence Hindi answer"}; every answer
   must come only from the facts. If the facts can't answer 3 questions, give fewer."""


def _write_prompt(topic, facts, event_en, sources=None, question="", short=0):
    faq_rule = FAQ_RULE if config.SHOW_FAQ else '- "faq": [] (always an empty list).'
    angle = (f'The reader typed this in Google: "{question}". If the facts answer it, answer it in the first paragraph.\n'
             if question else "")
    if short:
        angle += (f"Your first version had only {short} words and left out many facts. Write the FULL article now: go through "
                  "F1, F2, F3... one by one and use every fact that belongs to the story, with 2-4 complete sentences in "
                  "every paragraph.\n")
    return f"""You write for बिजली न्यूज़, a Hindi news site ("खबर भी, वजह भी"). Today is {today()}.
Write a Hindi news article about: "{topic}" — {event_en}
{angle}
STRICT RULES (the article is checked automatically; any extra fact gets it rejected)
- Use ONLY the verified facts F1, F2... below. Every sentence must come from one or more of these facts.
- Do NOT add background, history, numbers, dates, ages, quotes, reasons or names from your own memory,
  even if you are sure. If the facts don't explain "why", do not guess; just leave it out.
- Copy every number, date and name exactly as in the facts.
- Today is {today()}: anything dated earlier is OVER. Never tell the reader to do something whose last date has passed
  (e.g. "नवंबर तक पंजीकरण करें" in December); write that the date is over ("पंजीकरण नवंबर में बंद हो चुका है") only if the
  facts say so, otherwise leave it out. Never present an old event as new.
- Name the outlet for the key claims as "<outlet> के मुताबिक" (ONLY outlets from the OUTLETS list
  below; each fact shows its स्रोत number) — about 2-3 times in the whole article, not in every sentence.
  For official statements, name who said it. The numbers F1, F2, स्रोत 1, स्रोत 2 are for you only: NEVER write
  them in the article, and never put an outlet in brackets after a sentence.
- If the facts disagree with each other (different scores, dates or numbers), use only what most outlets agree
  on and leave the rest out. Never put two contradicting versions in the article.
- Keep names of people, places, teams, companies and abbreviations exactly as in the facts. NEVER expand an
  abbreviation into words (write "TRC ग्राउंड", not a guess of what TRC stands for).
- Simple, natural Hindi (Devanagari) for a 10th-class student. No clickbait, no opinions.
- Write well-known names the way Hindi newspapers do (प्रियंका गांधी, आसनसोल, कांगड़ा, श्रेयस अय्यर, गौतम गंभीर).
- Use ALL the useful facts, so the reader gets the full story. But never pad: no repeating a point in other
  words, no filler lines. If the facts are few, the article is shorter. Short and correct beats long and wrong.

OUTLETS:
{_outlets_block(sources)}

VERIFIED FACTS:
{_facts_block(facts)}

Return JSON:
- "title_hi": Hindi headline, max 75 characters, factual, says only what the facts say. Lead with the most
   important new fact: what changed, by how much, for whom (e.g. "Nasdaq 6.5% उछला, Nvidia में 31% की तेजी"),
   with the key number if there is one. No filler headlines like "X खुला", "मैच आज होगा", "जानें पूरी खबर".
- "slug_en": short English URL slug, lowercase words joined by hyphens, max 6 words, no dates.
- "summary": exactly 3 short Hindi bullet strings: (1) क्या हुआ, (2) अभी चर्चा क्यों, (3) आगे क्या/असर.
   Only from the facts; if a point isn't in the facts, write a different true point from them.
- "body_html": 500–800 Hindi words when the facts allow (fewer only if the facts run out), HTML using only
   <p>, <h2>, <ul>, <li>, <strong>. An opening paragraph (who, what, when, where), then 3–5 sections in this order:
   (1) what changed or happened, with the old and the new position; (2) who is affected and how; (3) what the reader can
   do now: dates, documents, how to apply or check, official website, helpline (a <ul> list if there are 3 or more);
   (4) background; (5) what happens next. Write <h2> headings that fit THIS story (e.g. "किसे मिलेगा फायदा", "आवेदन कैसे
   करें", "अब तक क्या हुआ"). Skip any section the facts don't support; never fill it with guesses or general advice.
- "search_description": ONE complete Hindi sentence, 100–145 characters (never more than 145), with the single most important fact
   (who/what/how much). It is the Google/WhatsApp description, so it must make sense on its own. Only from the facts. No question, no "जानें", no "पूरी खबर", no emoji.
- "image_alt": Hindi alt text for a generic photo about the topic.
- "image_query_en": 2–4 English words for a GENERIC stock photo search: objects or places only, e.g.
   "gold jewellery", "cricket stadium night", "indian court building", "film camera set".
   Never a person's name, brand, party or team name.
- "claims_en": the 5 most important facts as short English web-search queries (max 12 words each),
   including names, e.g. "Sunny Deol Suryaa release postponed November 2026".
- "key_numbers": 0 to 3 of the most important numbers in the facts, each {{"value": "the number exactly as in
   the facts, e.g. '₹1,429' or '145 किमी/घंटा'", "label": "2-5 Hindi words saying what it is"}}. [] if none.
- "timeline": [] unless the facts give 3 or more dated events; then up to 5 {{"when": "date as in the facts",
   "what": "one short Hindi line"}} in time order.
- "why_it_matters": 1-2 Hindi sentences on what this means for readers (their money, exams, travel, safety,
   the team's chances) — ONLY if the facts state such an effect or consequence. Otherwise "" (empty). No guessing.
{faq_rule}
- "glossary_terms": 0 to 3 terms used in the article that many readers may not understand and that deserve a
   lasting शब्दकोश (explainer) page: a concept, government scheme, law, court, agency or institution, an economic,
   legal, science or tech term, or an abbreviation (e.g. रेपो रेट, CAPF, ज़मानत, UAPA, GST). Each
   {{"hi": "the term as written in the article", "en": "its standard English name"}}. Never a person, company,
   team, film, place, party or one-time event. [] if none.
- "facts_used": list of fact numbers used, e.g. [1, 2, 5]."""


def extras_text(article):
    """Number tiles, timeline and FAQ as plain text, so they are fact-checked like the body."""
    parts = []
    if article.get("search_description"):
        parts.append(f"पहली पंक्ति: {article['search_description']}")
    if article.get("why_it_matters"):
        parts.append(f"इसका मतलब: {article['why_it_matters']}")
    for n in article.get("key_numbers") or []:
        if isinstance(n, dict):
            parts.append(f"{n.get('value', '')} — {n.get('label', '')}")
    for t in article.get("timeline") or []:
        if isinstance(t, dict):
            parts.append(f"{t.get('when', '')}: {t.get('what', '')}")
    for f in article.get("faq") or []:
        if isinstance(f, dict):
            parts.append(f"प्रश्न: {f.get('q', '')} उत्तर: {f.get('a', '')}")
    return "\n".join(parts)


# ---------------------------------------------------------------- 4. check
def _used_first(facts, used):
    """The facts the article says it used come first, so they are never the ones cut off for length."""
    nums = [n for n in (used or []) if isinstance(n, int) and 0 < n <= len(facts)]
    order = list(dict.fromkeys(n - 1 for n in nums))
    return [facts[i] for i in order] + [f for i, f in enumerate(facts) if i not in order]


def fact_check(article, facts, sources):
    """A different AI than the writer compares the article with the verified facts and fresh web
    search results. Python separately checks that every number in the article is in the sources."""
    missing = factcheck.unsupported_numbers(article, sources, facts)
    names_missing = factcheck.unsupported_names(article, sources, facts)
    guessed = factcheck.expanded_abbreviations(article, sources, facts)
    web = []
    for q in [q for q in (article.get("claims_en") or []) if isinstance(q, str)][:5]:
        web.append((q, search.web(q, max_results=3)))
    web_text = "\n".join(f"SEARCH: {q}\n" + "\n".join(f"- {h['source']}: {h['title'][:90]} — {h['snippet'][:220]}"
                                                    for h in hits) for q, hits in web)
    writer = article.get("_writer") or config.WRITER
    order = (_backup(writer), writer)      # a different model checks first
    result, judge = None, None
    facts = _used_first(facts, article.get("facts_used"))
    for fbudget, wbudget in ((6500, 2000), (4500, 1400), (3000, 1000)):
        prompt = f"""You are a strict fact-checker for a Hindi news website. Today is {today()}.
Another AI wrote the article below. Find every mistake BEFORE it is published.

HEADLINE: {article['title_hi']}
SUMMARY: {json.dumps(article.get('summary', []), ensure_ascii=False)}
ARTICLE: {article['body_html']}
NUMBER TILES / TIMELINE / FAQ (also part of the article):
{extras_text(article) or "(none)"}

VERIFIED FACTS (each with an exact quote from a news report):
{_facts_block(facts, with_quotes=True, budget=fbudget)}

WEB SEARCH RESULTS (searched just now):
{web_text[:wbudget] or "(none)"}

Check EVERY sentence of the headline, summary, article, number tiles, timeline and FAQ — names and spellings, numbers, dates, places,
who said what, cause and effect. Compare the Hindi spelling of every name, place and abbreviation with the
quotes: a wrong name, or an abbreviation turned into words the quotes don't contain, is "contradicted".
A statement is "supported" only if the facts or search results above
clearly confirm it. Do NOT use your own memory as evidence (it may be outdated); if nothing above covers
a statement it is "unsupported". Flag a headline that says more than the facts.
"contradicted" is also: a plan, announcement or approval told as if it already works (a portal, scheme or rule that has not
started); a statement about one bank, person or place stretched to all of them.
Compare every date with today's date: advice to apply, register, pay or attend by a date that is already over, or an old
event told as if it were still to come, is "contradicted" (correction: delete it).
{SENSITIVE_RULES}

Return ONLY JSON:
{{"verdict": "PASS" | "FIX" | "FAIL",
  "sensitive": true/false,
  "blocked": true/false,
  "claims": [{{"claim": "short Hindi statement from the article", "status": "unsupported" | "contradicted", "evidence": "F3 or source domain, max 8 words"}}],
  "corrections": [{{"wrong": "exact text from the article", "right": "corrected text, or empty to delete", "why": "..."}}],
  "notes": "one or two lines in English for the editor"}}
In "claims" list ONLY the statements with a problem, at most 6, the worst first ([] if everything is supported): your
answer must stay short. PASS only if every statement is supported. FIX if the corrections fully solve the problems. Otherwise FAIL."""
        try:
            result, judge = llm.ask(prompt, providers=order, temperature=0.0, max_tokens=3000)
            result = llm.as_dict(result) or {"verdict": "UNAVAILABLE", "claims": [], "corrections": [],
                                              "notes": "fact-checker reply was not readable"}
            break
        except llm.TooLarge:
            continue
        except llm.AIUnavailable as e:
            result = {"verdict": "UNAVAILABLE", "claims": [], "corrections": [], "notes": str(e)[:200]}
            break
    if result is None:
        result = {"verdict": "UNAVAILABLE", "claims": [], "corrections": [], "notes": "prompt too large"}
    if result.get("verdict") == "FIX" and not _named_problem(result, article):
        print("  fact-check said FIX but named no wrong statement: counted as PASS")
        result["verdict"] = "PASS"
    result["numbers_not_in_sources"] = missing
    result["names_not_in_sources"] = names_missing
    result["guessed_expansions"] = guessed
    for g in guessed:
        result["claims"] = list(result.get("claims") or []) + [
            {"claim": g, "status": "contradicted", "evidence": "स्रोत में इसका विस्तार नहीं है (Python जाँच)"}]
        result["corrections"] = list(result.get("corrections") or []) + [
            {"wrong": g, "right": g.split("(")[-1].rstrip(")"),
             "why": "abbreviation expanded by guessing; keep only the abbreviation"}]
    for n in names_missing:
        result["claims"] = list(result.get("claims") or []) + [
            {"claim": n, "status": "unsupported", "evidence": "यह नाम किसी स्रोत में नहीं मिला (Python जाँच)"}]
    if (guessed or names_missing) and result.get("verdict") == "PASS":
        result["verdict"] = "FIX"
    if missing:
        result["claims"] = list(result.get("claims") or []) + [
            {"claim": f"संख्या {n}", "status": "unsupported", "evidence": "किसी स्रोत में नहीं मिली (Python जाँच)"}
            for n in missing]
        if result.get("verdict") == "PASS":
            result["verdict"] = "FIX"
    result["by_checker"] = {f"{judge or '—'} + web search + number check": result.get("verdict")}
    result["notes"] = (f"Checked by {judge}; {sum(len(h) for _, h in web)} web results; "
                       f"numbers not in sources: {missing or 'none'}; names not in sources: {names_missing or 'none'}; "
                       f"guessed abbreviations: {guessed or 'none'}. " + str(result.get("notes", "")))
    result["evidence_links"] = [h["url"] for _, hits in web for h in hits][:12]
    return result


# ---------------------------------------------------------------- 5. Hindi editor and quality check (26 Dec 2026)
_EDIT_KEYS = ("title_hi", "summary", "body_html", "search_description", "why_it_matters", "key_numbers", "timeline", "faq")


def _plain(article):
    return factcheck._article_text(article)


def polish(article, notes=()):
    """A Hindi copy editor goes over the article before the fact-check: names, grammar, repetition. Facts must not
    change: a version with a new number, a new English word or much less text is thrown away and the old one kept."""
    task = {k: article.get(k) for k in _EDIT_KEYS}
    todo = "\nTHE CHIEF EDITOR ASKED YOU TO FIX: " + "; ".join(map(str, notes)) + "\n" if notes else ""
    prompt = f"""You are the senior Hindi copy editor of बिजली न्यूज़. Today is {today()}. Edit the article below so that it reads
like a good Hindi newspaper (Dainik Bhaskar, Navbharat Times): correct, natural, easy to read.
{todo}
FIX
1. Names of people, places, parties and teams: the standard Hindi newspaper spelling (प्रियंका गांधी, आसनसोल,
   तरनतारन, कांगड़ा, श्रेयस अय्यर, अक्षर पटेल, रजनीकांत, शिरोमणि अकाली दल). The same name is spelled the same way everywhere.
2. Word-for-word translations from English and wrong grammar: "4 ओडिया पर्यटक मारे" -> "ओडिशा के 4 पर्यटकों की मौत";
   "magnitude 4.8 का भूकंप" -> "4.8 तीव्रता का भूकंप"; "रंट्स" -> "रन"; "ने ... जारी" -> "ने ... जारी की".
   Every headline and sentence needs its verb, the right gender and the right case.
3. The headline (max 75 characters): one clear, complete statement of the most important new fact. It must not be
   possible to misread it (e.g. not "42 मौतें, 61 फँसे" when the 42 are among the 61). No English words except short forms
   such as BJP, IPL, RBI, SBI and brand names.
4. Repetition: say each fact once in the body. Remove filler that says nothing ("यह दर्शाता है कि...", "चर्चा जारी है",
   a closing section that repeats the start).
5. Outlet names (newspapers, channels, agencies, websites): keep at most 3 of the mentions that are already there, always
   as "<outlet> के मुताबिक" inside the sentence, never as "<outlet>: ..." and never in brackets. In the other sentences
   delete the outlet with its "ने बताया कि" or "के मुताबिक"; the fact itself stays. NEVER write an outlet that the
   article does not name. Write "X on MSN" as "X". A rule or order is credited to the body that issued it (RBI, SEBI,
   a ministry), not to a newspaper or blog.
6. Labels in key_numbers must say clearly what the number is.

7. Today's date is above: delete advice to apply, register or pay by a date that is already over.

DO NOT
- add any fact, number, name, date, reason or opinion; change any number or date; change who said or did what.
- change anything inside quotation marks (what a person said).
- write fact or source numbers (F1, स्रोत 2).
- shorten the article: every fact stays, only repetition and filler go. Join short broken sentences into full ones.
- use HTML other than <p>, <h2>, <ul>, <li>, <strong>.

Return the same JSON keys: {", ".join(_EDIT_KEYS)}.

ARTICLE JSON:
{json.dumps(task, ensure_ascii=False)}"""
    w = article.get("_writer") or config.WRITER
    ask = prompt
    for attempt in (1, 2):                     # a rejected version gets one more try, with the reason
        try:
            new, used = llm.ask(ask, providers=(w, _backup(w)), temperature=0.2, max_tokens=4500)
        except llm.AIUnavailable as e:         # TooLarge is one of these too
            print(f"  Hindi editor: not available ({str(e)[:90]}), rules only")
            return article
        new = llm.as_dict(new)
        out = dict(article)
        for k in _EDIT_KEYS:
            if k in new and isinstance(new[k], type(article.get(k))) and (new[k] or not article.get(k)):
                out[k] = new[k]
        why = _changed_facts(article, out)
        if not why:
            print(f"  Hindi editor: done by {used}" + (" (second try)" if attempt == 2 else ""))
            return out
        print(f"  Hindi editor: version {attempt} thrown away ({why})")
        ask = prompt + (f"\n\nYOUR LAST VERSION WAS REJECTED: {why}. Edit the article above again without that; "
                        "use only names, numbers and outlets that the article itself contains.")
    return article


_LETTERS = dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ", ("ए बी सी डी ई एफ जी एच आई जे के एल एम एन ओ पी क्यू आर एस टी यू वी "
                                                  "डब्ल्यू एक्स वाई जेड").split()))


def _in_hindi(word):
    """RSS -> आरएसएस: a short form as Hindi newspapers spell it out."""
    return "".join(_LETTERS.get(c, c) for c in word) if word.isupper() else ""


def _changed_facts(old, new):
    """Why the edited version can't be used, or ''."""
    a, b = _plain(old), _plain(new)
    extra = factcheck._numbers(b) - factcheck._numbers(a)
    if extra:
        return f"new numbers {sorted(extra)[:4]}"
    low = a.lower()
    latin = [w for w in set(re.findall(r"[A-Za-z][A-Za-z0-9&.-]{2,}", b)) if w.strip(".-").lower() not in low
             and not (w.isupper() and (w.lower() in factcheck._COMMON_LATIN           # BJP for बीजेपी is fine,
                                       or (_in_hindi(w.strip(".-")) or "\0") in a))]     # and RSS for आरएसएस
    if latin:
        return f"new English words {sorted(latin)[:4]}"
    if len(b.split()) < 0.6 * len(a.split()):
        return f"too short now ({len(b.split())} of {len(a.split())} words)"
    if body_words(new) < config.MIN_WORDS <= body_words(old):
        return f"too short now ({body_words(new)} words, at least {config.MIN_WORDS} needed)"
    if not str(new.get("title_hi") or "").strip() or "<p" not in str(new.get("body_html") or ""):
        return "headline or text missing"
    if re.search(r"<(?!/?(?:p|h2|ul|li|strong)\b)[a-z/]", str(new.get("body_html"))):
        return "unwanted HTML"
    return ""


def quality(article):
    """The chief editor's last look at a fact-checked article. Returns (ok, score, problems).
    Plain faults (hindi.problems) always count. If the AI can't answer, the rules alone decide."""
    bad = hindi.problems(article)
    if bad:
        return False, 0, bad
    w = article.get("_writer") or config.WRITER
    prompt = f"""You are the chief editor of a Hindi news website. Today is {today()}. Decide if this article is good enough to publish.

HEADLINE: {article.get('title_hi')}
SUMMARY: {json.dumps(article.get('summary') or [], ensure_ascii=False)}
ARTICLE: {re.sub(r'<[^>]+>', ' ', str(article.get('body_html') or ''))[:6000]}

Judge ONLY the language and the usefulness, not the facts:
- Is the headline clear, complete and correct Hindi that cannot be misread?
- Is the Hindi natural, or a word-for-word translation with wrong grammar?
- Are well-known names spelled the way Hindi newspapers spell them?
- Does it tell one clear story, or mix unrelated news? Does it repeat itself or contradict itself?
- Is an outlet named ("X ने बताया", "X के मुताबिक", "X: ...") in almost every sentence? That is at most a 6.
- Does it tell the reader to do something whose last date is before today, or call an old event new? That is at most a 4.
- Does the text say WHEN it happened (a date or day)? If not, at most a 6.
- Does the reader learn what changed, whom it affects and (where it applies) what to do now? If it is only a list of
  loose facts that helps nobody, that is at most a 6.

Score 1-10: 9-10 like a good Hindi newspaper; 7-8 good, small flaws; 5-6 understandable but clumsy or repetitive;
1-4 bad Hindi, confusing or misleading. Be strict but fair: small flaws are not a reason for less than 7.
Return JSON: {{"score": 7, "problems": ["at most 4 short, concrete problems, each quoting the wrong words and the correction"]}}"""
    try:
        res, _ = llm.ask(prompt, providers=(_backup(w), w), temperature=0.0, max_tokens=1500)
        res = llm.as_dict(res)
        score = int(float(res.get("score")))
    except (llm.AIUnavailable, TypeError, ValueError) as e:
        print(f"  quality check: not available ({str(e)[:80]}), rules only")
        return True, 0, []
    return score >= config.MIN_QUALITY, score, [str(x) for x in (res.get("problems") or [])][:4]


def photo_alt(alt_en, title_hi):
    """Hindi alt text that describes what is actually in the chosen photo (Unsplash's own description),
    instead of a guess written before the photo was picked. Returns '' if it can't be made safely."""
    if not alt_en:
        return ""
    prompt = f"""Write Hindi alt text for a news photo.
What the photo shows (from the photo library): "{alt_en}"
The article it illustrates: "{title_hi}"

Rules: one short Hindi phrase, 40 to 125 characters. Describe ONLY what is visible in the photo, using the
photo library's description; you may say it relates to the article's topic (e.g. "...की प्रतीकात्मक तस्वीर").
Never add names of people, companies, teams or places that are not in the photo description, and no
numbers or claims from the article. No "तस्वीर में दिख रहा है" padding, no emoji, no quotes.
Return JSON: {{"alt_hi": "..."}}"""
    try:
        data, _ = llm.ask(prompt, providers=("groq", "groq_alt"), temperature=0.2, max_tokens=300)
    except llm.AIUnavailable as e:
        print(f"  ! photo alt text: AI unavailable ({e})")
        return ""
    alt = re.sub(r"\s+", " ", str(data.get("alt_hi") or "")).strip().strip('"\'“”')
    if not (15 <= len(alt) <= 140) or not re.search(r"[\u0900-\u097F]", alt) or re.search(r"\d", alt):
        return ""
    return alt


def _named_problem(result, article):
    """Does the checker point at something that is really in the article? A statement that is not supported, or a
    correction whose wrong text stands there and differs from the right one."""
    claims = result.get("claims") or []
    if any(not isinstance(c, dict) or c.get("status") != "supported" for c in claims):
        return True
    flat = lambda s: re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", str(s or ""))).strip()
    text = flat(factcheck._article_text(article))
    for c in result.get("corrections") or []:
        if not isinstance(c, dict):
            return True
        wrong, right = flat(c.get("wrong")), flat(c.get("right"))
        if wrong and wrong != right and wrong in text:
            return True
    return False


def revise(article, check, facts):
    bad = [c for c in check.get("claims", []) if c.get("status") != "supported"]
    prompt = f"""Fix this Hindi news article. Apply the corrections, and DELETE every sentence, number tile, timeline
entry or FAQ answer that contains a problem statement or one of these numbers: {check.get('numbers_not_in_sources') or []},
or one of these names that no source contains: {check.get('names_not_in_sources') or []}.
Where an abbreviation was expanded by guessing ({check.get('guessed_expansions') or []}), keep only the
abbreviation and keep the sentence grammatical.
Do not add anything new. Use only the verified facts below. Keep the same JSON keys.

CORRECTIONS: {json.dumps(check.get('corrections', []), ensure_ascii=False)}
PROBLEM STATEMENTS: {json.dumps(bad, ensure_ascii=False)}

VERIFIED FACTS:
{_facts_block(facts, budget=5000)}

ARTICLE JSON:
{json.dumps({k: article.get(k) for k in ('title_hi', 'slug_en', 'summary', 'body_html', 'search_description', 'image_alt', 'image_query_en', 'claims_en', 'key_numbers', 'timeline', 'faq', 'why_it_matters', 'facts_used')}, ensure_ascii=False)}"""
    fixed, _ = llm.ask(prompt, providers=(article.get("_writer") or config.WRITER, _backup(article.get("_writer") or config.WRITER)),
                       temperature=0.0, max_tokens=4000)
    fixed = llm.as_dict(fixed)          # an unreadable reply leaves the article unchanged
    for k, v in article.items():
        fixed.setdefault(k, v)
    return fixed
