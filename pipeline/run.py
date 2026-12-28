"""Hourly job: trends -> pick -> research -> verified fact sheet -> write -> fact-check -> photo -> publish or draft -> email."""
import datetime as dt
import json
import os
import re
import subprocess
import time
import traceback

from . import blogger, brand, compose, cover, imagestore, shabdkosh, social, config, descriptions, editorial, glossary, image, llm, notify, search, sources, stories, topics

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
NOW = dt.datetime.now(IST)
TODAY = NOW.strftime("%Y-%m-%d")


def norm(s):
    return re.sub(r"\s+", " ", (s or "").lower()).strip()


def load_state():
    try:
        with open(config.STATE_FILE, encoding="utf-8") as f:
            st = json.load(f)
    except FileNotFoundError:
        st = {}
    st.setdefault("seen", {})       # normalised trend -> date first handled
    st.setdefault("posts", [])      # {date, trend, title, status, url}
    cutoff = (NOW - dt.timedelta(days=4)).strftime("%Y-%m-%d")
    st["seen"] = {k: v for k, v in st["seen"].items() if v >= cutoff}
    st["posts"] = st["posts"][-300:]
    return st


TOPIC_BAD = {"खबर", "समाचार", "न्यूज़", "ताज़ा", "क्रिकेट", "बाजार", "बाज़ार", "मौसम", "राजनीति", "सरकार", "भारत",
             "featured", "publish", "पब्लिश"}


TOPIC_STOP = {"और", "बनाम", "में", "की", "के", "का", "से", "पर", "लिए", "the", "and", "vs"}


def topic_label(topic, title_hi, trend):
    """The triage AI's topic tag, kept only if it is short, specific and clearly about this story."""
    t = re.sub(r"\s+", " ", str(topic or "")).strip(" .,:;'\"|-")
    if not t or len(t) > 28 or len(t.split()) > 4 or len(t) < 3:
        return None
    if t in TOPIC_BAD or t in config.SECTIONS or t == config.TREND_LABEL or re.fullmatch(r"[\d\s.,/-]+", t):
        return None
    if re.search(r"[<>&#\[\]{}]", t):
        return None
    # must share a real word with the headline or the trend (stops invented or unrelated tags)
    words = [w.lower() for w in re.split(r"[\s,:;'\"()‘’“”/|-]+", t) if len(w) >= 3 and w not in TOPIC_STOP and not w.isdigit()]
    hay = (title_hi + " " + trend).lower()
    if not any(w in hay for w in words):
        return None
    return t


def save_state(st):
    os.makedirs(os.path.dirname(config.STATE_FILE), exist_ok=True)
    with open(config.STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)


def git_push(paths, message):
    """Commit images/state so the image URL works (served from GitHub via jsDelivr)."""
    if config.DRY_RUN or not config.REPO:
        return None
    subprocess.run(["git", "add", *paths], check=True)
    if subprocess.run(["git", "diff", "--cached", "--quiet"]).returncode == 0:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    subprocess.run(["git", "commit", "-m", message], check=True)
    # Someone may have committed while we ran (e.g. a file upload): rebase onto it and retry.
    for attempt in range(4):
        if subprocess.run(["git", "push"]).returncode == 0:
            return subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
        print(f"  ! push rejected, updating from GitHub and retrying ({attempt + 1}/4)")
        subprocess.run(["git", "fetch", "origin", "main"], check=True)
        if subprocess.run(["git", "rebase", "origin/main"]).returncode != 0:
            # both sides changed the same file (usually state.json): keep our newer copy
            subprocess.run(["git", "rebase", "--abort"])
            keep = {f: open(f, "rb").read() for f in paths if os.path.exists(f)}
            subprocess.run(["git", "reset", "--hard", "origin/main"], check=True)
            for f, data in keep.items():
                os.makedirs(os.path.dirname(f) or ".", exist_ok=True)
                with open(f, "wb") as fh:
                    fh.write(data)
            subprocess.run(["git", "add", *paths], check=True)
            if subprocess.run(["git", "diff", "--cached", "--quiet"]).returncode != 0:
                subprocess.run(["git", "commit", "-m", message], check=True)
        time.sleep(3 * (attempt + 1))
    print("  ! could not save to GitHub this run; it will be saved next run")
    return None


def pages_changed():
    """Tell the workflow to redeploy GitHub Pages (Web Stories)."""
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a") as f:
            f.write("docs=1\n")


def make_story(st, data, post_url, post_id):
    """Write a Web Story for a published post and push it. Never breaks the run."""
    try:
        art = data["article"]
        changed, url = stories.save(art, data["section"], post_url, data["card_url"], post_id)
        if not config.DRY_RUN and git_push(changed, f"web story: {art.get('slug_en', '')}"):
            pages_changed()
        return url
    except Exception as e:  # noqa: BLE001
        print(f"  ! web story failed: {e}")
        return None


def research(trend, query):
    """Full-text news reports (no API keys): the articles Google Trends links to, plus DuckDuckGo news
    search. Google News headlines are used only to count outlets if search finds too few."""
    q = query or trend["title"]
    found, seen = [], set()

    def add(item):
        u = item.get("url", "")
        if u and u not in seen and "news.google.com" not in u:
            seen.add(u)
            found.append(item)

    for n in trend["news"][:4]:
        add({**n, "snippet": ""})
    for h in search.news(q, timelimit="w", max_results=10) + search.news(trend["title"], timelimit="d", max_results=6):
        add(h)
    fetched = 0
    for item in found:
        if fetched >= 8 or sum(1 for x in found if x.get("text")) >= 6:
            break
        item["text"] = search.article_text(item["url"])
        fetched += 1
    full = [x for x in found if len(x.get("text") or "") >= 400]
    rest = [x for x in found if x not in full and x.get("snippet")]
    srcs = (full + rest)[:10]
    outlets = {sources.outlet_key(x["source"]) for x in found if x.get("source")}
    if len(outlets) < config.MIN_OUTLETS:
        outlets |= {sources.outlet_key(x["source"]) for x in sources.google_news(q, "en", 10) if x.get("source")}
    full_outlets = {sources.outlet_key(x["source"]) for x in full}
    print(f"  research: {len(full)} full articles from {len(full_outlets)} outlets, {len(outlets)} outlets in all")
    return srcs, len(outlets), len(full_outlets)


STOP = set("के की का को में से पर और है हैं था थी थे ने भी तो यह वह इस उस एक लिए तक बाद साथ गया गई गए कर करें किया होगा होगी अब नहीं क्या क्यों कैसे the a an of in on to for and with by at from is are".split())


# common news words that don't identify a particular story
GENERIC = set("""भारत भारतीय देश सरकार हराया जीता हारा जीत हार विकेट रन मैच टेस्ट वनडे टी20 सीरीज़ सीरीज
शेयर बाजार बाज़ार सेंसेक्स निफ्टी अंक चढ़ा गिरा गिरे तेजी गिरावट रुपया रुपये रुपए करोड़ लाख हजार प्रतिशत बिलियन
खबर नया नई नए बड़ा बड़ी बड़े पहली पहला आज कल साल महीने दिन सप्ताह घंटे लोग मौत हादसा हादसे
कंपनी रिपोर्ट मामला मामले बयान फैसला जारी शुरू खत्म ऐलान घोषणा संभावना news india
जनवरी फरवरी फ़रवरी मार्च अप्रैल मई जून जुलाई अगस्त सितंबर सितम्बर अक्टूबर नवंबर नवम्बर दिसंबर दिसम्बर""".split())


MIN_WORDS = config.MIN_WORDS   # shorter than this is never published (broken AI reply or too thin to be useful)


def article_problem(article):
    """Why this article must not be posted, or '' if it looks complete."""
    title = str(article.get("title_hi") or "").strip()
    body = re.sub(r"<[^>]+>", " ", str(article.get("body_html") or ""))
    words = len(body.split())
    if len(title) < 15:
        return f"headline missing or too short ({len(title)} characters)"
    if words < MIN_WORDS:
        return f"article too short ({words} words, need {MIN_WORDS})"
    if not [b for b in (article.get("summary") or []) if str(b).strip()]:
        return "30-second summary missing"
    return ""


def hold_reasons(p, check):
    """Why this article must not go live as it is; [] = publish. Any problem the fact-check still finds counts."""
    reasons = []
    if p.get("blocked") or check.get("blocked"):
        reasons.append("कानूनी रोक: पीड़ित/नाबालिग की पहचान (भारत में प्रकाशित नहीं कर सकते)")
    if check.get("verdict") != "PASS":
        reasons.append(f"fact-check {check.get('verdict')}")
    if any(c.get("status") != "supported" for c in check.get("claims", [])):
        reasons.append("कुछ दावे पुष्ट नहीं हुए")
    if check.get("numbers_not_in_sources"):
        reasons.append("कुछ संख्याएँ स्रोतों में नहीं मिलीं")
    if check.get("names_not_in_sources") or check.get("guessed_expansions"):
        reasons.append("कुछ नाम/संक्षिप्त रूप स्रोतों से मेल नहीं खाते")
    return reasons


def dropped_lately(st, hours=6):
    """Stories dropped by the fact-check in the last hours: not written again straight away from another headline."""
    cutoff = (NOW - dt.timedelta(hours=hours)).isoformat()
    return [(x["title"], x["at"]) for x in st["posts"] if x.get("status") == "dropped" and x.get("at", "") >= cutoff]


def published_lately(st):
    """Test runs don't ask Blogger: the last days' headlines from our own list."""
    return [(x["title"], x["date"] + "T12:00:00+05:30", []) for x in st["posts"][-60:] if x.get("status") == "published"]


def show_sample(name, article):
    """Test runs only: the article in the log, to compare the versions before and after the Hindi editor."""
    if not config.DRY_RUN:
        return
    body = re.sub(r"</(?:p|h2|li)>", " ¶ ", str(article.get("body_html") or ""))
    body = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", body)).strip()
    print(f"[[{name}]] {article.get('title_hi')}\n[[{name} summary]] {' | '.join(map(str, article.get('summary') or []))}")
    for i in range(0, len(body), 1500):
        print(f"[[{name} text]] {body[i:i + 1500]}")


def _terms(title):
    t = norm(title).replace(",", "")
    words = re.split(r"[\s,।!?:;\"'()\[\]{}–—/|‘’“”]+", t)
    return {w.strip(".-") for w in words if w.strip(".-") and w.strip(".-") not in STOP and w.strip(".-") not in GENERIC
            and (len(w.strip(".-")) >= 3 or w.strip(".-").isdigit())}


def allowed_now(hour):
    """How many stories may be out by this hour, so the 4 of the day are not all used up in the morning."""
    for until, n in config.PACE:
        if hour < until:
            return min(n, config.MAX_PER_DAY)
    return config.MAX_PER_DAY


def similar_exists(title, recent, topic=None):
    return bool(match_story(title, recent, topic))


def match_story(title, recent, topic=None, hours=48, topic_hours=24, loose=False):
    """Same story already covered (published OR draft)? Returns the older headline or ''. recent: [(title, iso_date, labels)].
    - word overlap with a post from the last 48 hours (daily reports like Sensex today vs yesterday don't match);
    - or the same topic label as a post from the last 24 hours plus at least one shared distinctive word
      (catches the same story written with different words, e.g. two previews of one PM tour).
    loose: 2 shared distinctive words are enough. Only for a first look: the AI then decides (editorial.big_change)."""
    mine = _terms(title)
    cutoff, cutoff_topic = NOW - dt.timedelta(hours=hours), NOW - dt.timedelta(hours=topic_hours)
    for item in recent:
        if isinstance(item, str):
            other, when, labels = item, "", []
        else:
            other, when = item[0], item[1]
            labels = item[2] if len(item) > 2 else []
        try:
            t = dt.datetime.fromisoformat(str(when).replace("Z", "+00:00")) if when else None
        except ValueError:
            t = None
        if t and t < cutoff:
            continue
        theirs = _terms(other)
        shared = mine & theirs
        if len(mine) >= 3 and len(shared) >= 3 and len(shared) / max(1, min(len(mine), len(theirs))) >= 0.5:
            print(f"  same story as: {other[:70]}")
            return other
        if loose and len(shared) >= 2 and len(shared) / max(1, min(len(mine), len(theirs))) >= 0.25:
            print(f"  maybe the same event as: {other[:70]}")
            return other
        if topic and topic in labels and (t is None or t >= cutoff_topic) and shared:
            print(f"  same topic '{topic}' and story as: {other[:70]}")
            return other
    return ""


def story_words(post, data):
    """The Web Story and Telegram post use the headline, summary and numbers as they stand in the post now."""
    now = stories.from_post(post)
    art = dict(data["article"])
    art.update({k: v for k, v in now.items() if v})
    if "bn-nums" not in (post.get("content") or ""):
        art["key_numbers"] = []
    return dict(data, article=art)


def went_live(st, post, data):
    """An approved draft is live: Web Story, Telegram, and its hard terms for the शब्दकोश."""
    st.setdefault("desk_done", []).append(post["id"])      # never a second time through desk_posts()
    data = story_words(post, data)
    make_story(st, data, post["url"], post["id"])
    social.share(data["article"], post["url"], data.get("card_url"), data.get("section", ""))
    shabdkosh.remember(st, data.get("terms"), data["article"]["title_hi"], post["url"], post["id"])


def published_by_hand(st):
    """A held draft that somebody published in Blogger after checking it. Never blocks the run."""
    if config.DRY_RUN:
        return
    try:
        pend = {k for k, v in st.get("pending", {}).items() if v.get("held")}
        for post in (blogger.Blogger().live_posts() if pend else []):
            if post["id"] in pend and post.get("url"):
                print(f"Your checked draft is live: {post['url']}")
                went_live(st, post, st["pending"].pop(post["id"]))
    except Exception as e:  # noqa: BLE001
        print(f"  ! looking for published drafts failed: {e}")


def desk_posts(st):
    """Live posts with the label DESK_LABEL, published in Blogger by hand: each gets its Web Story and Telegram post
    once, and its cover joins the pictures waiting for Blogger. Never blocks the run."""
    if config.DRY_RUN:
        return
    try:
        done = st.setdefault("desk_done", [])
        since = (NOW - dt.timedelta(days=3)).isoformat()
        for post in blogger.Blogger().live_posts(15):
            if (config.DESK_LABEL not in (post.get("labels") or []) or post["id"] in done or not post.get("url")
                    or str(post.get("published") or "") < since or post["id"] in st.get("pending", {})):
                continue
            hindi = blogger.hindi_title(post)
            if post.get("title", "").strip() != hindi:
                continue                      # its Hindi headline is not set yet: next run
            m = re.search(r'bn-branded"><img[^>]*?src="([^"]+)"', post.get("content") or "")
            card = m.group(1) if m else ""
            slug = post["url"].rsplit("/", 1)[-1].removesuffix(".html")
            section = next((l for l in post["labels"] if l in config.SECTIONS), "भारत")
            data = {"article": {"title_hi": hindi, "slug_en": slug, "summary": [], "key_numbers": [], "_photo": None},
                    "section": section, "card_url": card, "date": TODAY}
            data["article"].update({k: v for k, v in stories.from_post(post).items() if v})
            print(f"New article from the desk: {post['url']}")
            done.append(post["id"])           # noted first: a later error must never post it twice on Telegram
            st["desk_done"] = done[-100:]
            save_state(st)
            git_push([config.STATE_FILE], f"state: desk {slug}")
            make_story(st, data, post["url"], post["id"])
            social.share(data["article"], post["url"], card, section)
            rel = re.search(r"cdn\.jsdelivr\.net/gh/[^/]+/[^/]+/(images/\S+)$", card)
            if rel:
                imagestore.queue(st, rel.group(1), card, post["id"], hindi)
            st["posts"].append({"date": TODAY, "trend": "(desk)", "title": hindi, "status": "approved",
                                "url": post["url"], "why": []})
    except Exception as e:  # noqa: BLE001
        print(f"  ! desk articles failed: {e}")


def sync_stories():
    """Corrected or withdrawn articles: their Web Stories follow. Never blocks the run."""
    if config.DRY_RUN:
        return
    try:
        changed = stories.sync(blogger.Blogger().get)
        if changed and git_push(changed, "web stories follow their articles"):
            pages_changed()
    except Exception as e:  # noqa: BLE001
        print(f"  ! web story check failed: {e}")


def fix_titles(st):
    """A held draft published with Blogger's own Publish button: put its Hindi title back, and make its
    Web Story and Telegram post as the robot would have. Never blocks the run."""
    if config.DRY_RUN:
        return
    try:
        for live in blogger.Blogger().fix_titles():
            print(f"Hindi title restored: {live.get('url')}")
            data = st.get("pending", {}).pop(live["id"], None)
            if data and live.get("url"):
                went_live(st, live, data)
    except Exception as e:  # noqa: BLE001
        print(f"  ! restoring Hindi titles failed: {e}")


def publish_approved(st):
    """Drafts you approved (label 'publish') are published with their English URL."""
    if config.DRY_RUN:
        return
    try:
        bl = blogger.Blogger()
        for post in bl.approved_drafts():
            m = re.search(r"<!--bn-slug:([a-z0-9-]+)-->", post.get("content", ""))
            slug_ = m.group(1) if m and m.group(1) != "news" else ""
            if not slug_:   # older drafts: ask the AI for an English slug from the Hindi headline
                try:
                    res, _ = llm.ask("Write a short English URL slug (lowercase words joined by hyphens, max 6 words, "
                                     "no dates) for this Hindi news headline. Return JSON {\"slug\": \"...\"}.\n"
                                     + post.get("title", ""), temperature=0.0, max_tokens=1500)
                    slug_ = compose.slug(res.get("slug", ""))
                except llm.AIUnavailable:
                    slug_ = ""
            if not slug_ or slug_ == "news":
                slug_ = f"news-{post['id'][-6:]}"
            live = bl.publish_with_slug(post, slug_.replace("-", " "))
            print(f"Published your approved draft: {live.get('url')}")
            data = st.get("pending", {}).pop(post["id"], None)
            if data and live.get("url"):
                went_live(st, live, data)
            st["posts"].append({"date": TODAY, "trend": "(approved draft)", "title": live.get("title", ""),
                                "status": "approved", "url": live.get("url", ""), "why": []})
            notify.send("[प्रकाशित] " + live.get("title", "")[:80],
                        f"<p>आपका मंज़ूर किया हुआ ड्राफ्ट प्रकाशित हो गया:</p><p><a href='{live.get('url', '')}'>{live.get('url', '')}</a></p>")
    except Exception as e:  # noqa: BLE001  — never block the hourly run
        print(f"  ! approved-draft publishing failed: {e}")


def minutes_used():
    return (dt.datetime.now(IST) - NOW).total_seconds() / 60


def state_files():
    return [config.STATE_FILE] + [x for x in (descriptions.PATH, descriptions.PAGES_PATH) if os.path.exists(x)]


def explainer_of_the_day(st):
    """One शब्दकोश page a day, on a term people look up. Never breaks the run."""
    if minutes_used() > (16 if config.DRY_RUN else config.RUN_MINUTES):
        return
    try:
        shabdkosh.daily(st)
    except Exception as e:  # noqa: BLE001
        print(f"  ! शब्दकोश step failed: {e}")


def main():
    st = load_state()
    cutoff = (NOW - dt.timedelta(days=21)).strftime("%Y-%m-%d")
    st["pending"] = {k: v for k, v in st.get("pending", {}).items() if v.get("date", "") >= cutoff}
    publish_approved(st)
    fix_titles(st)
    published_by_hand(st)
    desk_posts(st)
    sync_stories()
    shabdkosh.finish(st)
    if not config.DRY_RUN:
        imagestore.swap(st, save=lambda: (save_state(st), git_push([config.STATE_FILE], "state: images moved to Blogger")))
    if not config.NEWS and not config.DRY_RUN:
        print("General news is off: the articles come from the desk.")
        save_state(st)
        git_push(state_files(), f"state: {NOW:%Y-%m-%d %H:%M} IST")
        return
    made_today = sum(1 for p in st["posts"] if p["date"] == TODAY and p.get("status") not in ("approved", "dropped"))
    if config.DRY_RUN:
        made_today = 0          # a test run publishes nothing, so the daily limit doesn't apply
    limit = config.MAX_PER_DAY if config.DRY_RUN else allowed_now(NOW.hour)
    full = made_today >= limit
    lately = (NOW - dt.timedelta(days=2)).strftime("%Y-%m-%d")
    waiting = sum(1 for v in st["pending"].values() if v.get("held") and v.get("date", "") >= lately)
    if waiting >= config.MAX_WAITING and not config.DRY_RUN:
        print(f"{waiting} drafts are waiting to be checked: no new article until some are done.")
        full = True

    # Groq keys take turns: this run starts with the next key in line (the others are backups)
    keys = config.GROQ_KEYS
    if keys:
        turn = int(st.get("groq_turn", 0)) % len(keys)
        llm.use_groq_keys(keys[turn:] + keys[:turn])
        st["groq_turn"] = turn + 1

    if full:
        print(f"{made_today} stories today, {limit} allowed until now (at most {config.MAX_PER_DAY} a day): no new article in this run.")
        explainer_of_the_day(st)
        save_state(st)
        git_push(state_files(), f"state: {NOW:%Y-%m-%d %H:%M} IST")
        return

    trends = [t for t in sources.fetch_trends()
              if t["traffic"] >= config.MIN_TRAFFIC and norm(t["title"]) not in st["seen"]]
    kept = []
    for t in trends:   # cheap Python filter first: trends a new Hindi site can't win (see topics.py)
        why = topics.skip_reason(t["title"])
        if why:
            print(f"  skip trend '{t['title']}': {why}")
            st["seen"][norm(t["title"])] = TODAY
        else:
            kept.append(t)
    trends = kept
    print(f"{len(trends)} fresh trends above {config.MIN_TRAFFIC}+ searches after filtering")
    trends = sorted(trends, key=lambda t: -t["traffic"])[:15]
    # Google Trends gives only ~10 topics an hour; top up with the big stories in Google News
    if len(trends) < 15 and config.TOP_STORIES:
        bl_recent = []
        try:
            if not config.DRY_RUN:
                bl_recent = blogger.Blogger().recent_titles()
        except Exception as e:  # noqa: BLE001
            print(f"  ! could not read recent posts: {e}")
        added = 0
        for t in sources.top_stories():
            if len(trends) >= 15:
                break
            k = norm(t["title"])
            if k in st["seen"] or topics.skip_reason(t["title"]):
                continue
            if similar_exists(t["title"], bl_recent):
                st["seen"][k] = TODAY
                continue
            trends.append(t)
            added += 1
        print(f"+ {added} Google News top stories added as topics")
    if not trends:
        explainer_of_the_day(st)
        save_state(st)
        git_push(state_files(), f"state: {NOW:%Y-%m-%d %H:%M} IST")
        return

    try:
        picks = editorial.triage(trends, st.get("topics", [])[-60:])
    except llm.AIUnavailable as e:
        print(f"AI services unavailable right now, trying again next hour: {e}")
        save_state(st)
        return
    for p in picks:  # remember every trend we looked at, so we don't re-check it every hour
        i = p.get("index")
        if isinstance(i, int) and 0 <= i < len(trends):
            st["seen"][norm(trends[i]["title"])] = TODAY
    picks = [p for p in picks if isinstance(p.get("index"), int) and 0 <= p["index"] < len(trends)]
    picks.sort(key=lambda p: -int(p.get("priority", 0)))
    for p in picks:
        print(f"  {p.get('priority', 0):>2}/10 (help {p.get('help')}, search {p.get('search')}, fresh {p.get('fresh')})"
              f"{'' if p.get('relevant') else ' not for us'}  {trends[p['index']]['title'][:90]}")
    picks = [p for p in picks if p.get("relevant") and p.get("section") in config.ALLOWED_SECTIONS
             and int(p.get("priority", 0)) >= config.MIN_TOPIC]
    print(f"{len(picks)} topics with {config.MIN_TOPIC}/10 or more")

    bl = None if config.DRY_RUN else blogger.Blogger()
    recent = (bl.recent_titles() if bl else published_lately(st)) + dropped_lately(st)
    sport = 0 if config.DRY_RUN else sum(1 for x in st["posts"] if x["date"] == TODAY and x.get("status") in ("published", "draft")
                                         and x.get("section") == "खेल")
    if bl:
        shabdkosh.load_links()      # every live शब्दकोश page becomes a link target for today's stories
    done = 0
    for k, p in enumerate(picks):
        stop = done >= config.MAX_PER_RUN or made_today + done >= limit
        if not stop and minutes_used() > config.RUN_MINUTES:
            print(f"  {config.RUN_MINUTES} minutes used: no new story is started, so the run can finish and save")
            stop = True
        if stop:
            for q in picks[k:]:               # good topics we had no room for: a later run may still take them
                st["seen"].pop(norm(trends[q["index"]]["title"]), None)
            break
        trend = trends[p["index"]]
        if p["section"] == "खेल" and sport >= config.SPORT_CAP:
            print(f"\n=== {trend['title']}\n  skip: already {sport} sports story today")
            continue
        print(f"\n=== {trend['title']} ({trend['traffic']}+) -> {p['section']}")
        try:
            topic0 = topic_label(p.get("topic"), trend["title"], trend["title"])
            if similar_exists(trend["title"], recent, topic0):
                print("  skip: we already have this story (published or draft)")
                continue
            older = match_story(trend["title"], recent, topic0, config.REPEAT_HOURS, config.REPEAT_HOURS, loose=True)
            if older and not editorial.big_change(older, trend):
                print("  skip: we wrote about it in the last 3 days and nothing big has changed")
                continue
            srcs, n_outlets, n_full = research(trend, p.get("query"))
            if n_outlets < config.MIN_OUTLETS or n_full < config.MIN_FULLTEXT:
                print(f"  skip: {n_outlets} outlets, {n_full} readable in full (need {config.MIN_OUTLETS}/{config.MIN_FULLTEXT})")
                continue

            facts, rejected, event_en, _ = editorial.extract_facts(trend["title"], srcs)
            if len(facts) < config.MIN_FACTS:
                print(f"  skip: only {len(facts)} verified facts")
                continue

            article = glossary.apply(editorial.write(trend["title"], p["section"], facts, event_en, srcs,
                                                     str(p.get("question") or "")))
            show_sample("BEFORE", article)
            article = glossary.apply(editorial.polish(article))      # Hindi editor, before the fact-check
            show_sample("AFTER", article)
            hard_terms = article.get("glossary_terms") or []     # kept here: a fix round may drop the key
            bad = article_problem(article)
            if bad:
                print(f"  skip: the written article is broken ({bad})")
                continue
            if similar_exists(article["title_hi"], recent,
                              topic_label(p.get("topic"), article["title_hi"], trend["title"])):
                print("  skip: we already have a similar post")
                continue
            if not older:
                older = match_story(article["title_hi"], recent, topic_label(p.get("topic"), article["title_hi"], trend["title"]),
                                    config.REPEAT_HOURS, config.REPEAT_HOURS, loose=True)
                if older and not editorial.big_change(older, trend):
                    print("  skip: we wrote about it in the last 3 days and nothing big has changed")
                    continue

            check = editorial.fact_check(article, facts, srcs)
            for rnd in range(config.FIX_ROUNDS):     # fix and re-check (up to FIX_ROUNDS times)
                if check.get("verdict") not in ("FIX", "FAIL") or check.get("blocked"):
                    break
                fixed = glossary.apply(editorial.revise(article, check, facts))
                bad = article_problem(fixed)
                if bad:                  # a broken fix never replaces a complete article
                    print(f"  fix round {rnd + 1}: fixed version is broken ({bad}), keeping the earlier one")
                    break
                article = fixed
                check = editorial.fact_check(article, facts, srcs)
                print(f"  fix round {rnd + 1}: {check.get('verdict')}")
            print(f"  fact-check: {check.get('verdict')} | {check.get('notes','')[:160]}")
            check["facts_rejected"] = len(rejected)

            bad = article_problem(article)
            if bad:                      # last safety net: never post an empty or half-written article
                print(f"  skip: article not complete ({bad})")
                continue

            # ---- decide: publish, or drop the story (since 26 Dec 2026 a story with a fact-check problem is never
            #      sent to Blogger, not even as a draft; the next topic is tried instead)
            reasons = hold_reasons(p, check)
            if not reasons:              # facts are right: is it good Hindi? One more edit + fact-check, else drop it
                ok, score, faults = editorial.quality(article)
                print(f"  quality: {score}/10 {'ok' if ok else 'not good enough'} {faults or ''}")
                if not ok or faults:         # also when it passed: the mistakes the chief editor named get fixed
                    better = glossary.apply(editorial.polish(article, faults))
                    show_sample("SECOND EDIT", better)
                    if better != article and not article_problem(better):
                        again = editorial.fact_check(better, facts, srcs)
                        ok2, score2, faults2 = editorial.quality(better)
                        print(f"  after the second edit: fact-check {again.get('verdict')}, quality {score2}/10 {faults2 or ''}")
                        if ok2 and score2 >= score and not hold_reasons(p, again):
                            article, check, ok = better, again, True
                        elif not ok:
                            score, faults = score2, faults2 or faults
                    if not ok:
                        reasons = [f"भाषा/गुणवत्ता {score}/10: " + "; ".join(faults)[:200]]
            if reasons:                  # also when stories are only saved as drafts: a faulty one is no use there
                print(f"  dropped, not sent to Blogger: {', '.join(reasons)}")
                for c in [c for c in check.get("claims", []) if isinstance(c, dict) and c.get("status") != "supported"][:4]:
                    print(f"    problem: {str(c.get('claim'))[:120]} ({c.get('status')}: {str(c.get('evidence'))[:80]})")
                st["posts"].append({"date": TODAY, "trend": trend["title"], "title": article["title_hi"],
                                    "status": "dropped", "url": "", "why": reasons, "at": NOW.isoformat()})
                recent.append((article["title_hi"], NOW.isoformat()))
                if check.get("verdict") == "UNAVAILABLE":       # the checker was down, not the story wrong
                    st["seen"].pop(norm(trend["title"]), None)
                continue
            if config.PUBLISH_MODE != "auto":
                reasons.append("मंज़ूरी का इंतज़ार")
            sensitive = bool(p.get("sensitive") or check.get("sensitive"))
            article["_sensitive"] = sensitive          # published with a "contact us" note
            publish = not reasons

            # ---- images: our branded card (thumbnail + social preview, committed to the repo)
            #      + an Unsplash photo inside the article (shown from Unsplash's own URL)
            slug = compose.slug(article.get("slug_en") or trend["title"])
            article["slug_en"] = slug
            nums = [n for n in (article.get("key_numbers") or []) if isinstance(n, dict) and n.get("value")]
            card_rel = f"{config.IMAGE_DIR}/{NOW:%Y/%m}/{slug}-{NOW:%H%M}.jpg"
            # cover: AI image made for the story -> checked Unsplash photo -> our text card
            photo = cover.pick(article, p["section"], card_rel, used=st.setdefault("photos", [])[-200:])
            if photo:
                article["_photo"] = photo
                if photo.get("id"):
                    st["photos"].append(photo["id"])
                alt = editorial.photo_alt(photo.get("alt_en"), article["title_hi"])
                if alt:                      # alt text that matches the real image (image search + screen readers)
                    if photo["kind"] == "ai" and "AI" not in alt:
                        alt = (alt + " (AI से बनी तस्वीर)")[:140]
                    article["image_alt"] = glossary.apply({"image_alt": alt})["image_alt"]
                    print(f"  alt text: {article['image_alt']}")
                print(f"  cover: {photo['kind']}")
            branded = bool(photo)
            if not branded:   # no photo, or download failed: our text card instead
                brand.share_card(article["title_hi"], p["section"], card_rel, nums[0] if nums else None)
            sha = git_push([card_rel], f"image: {slug}") or "main"
            card_url = f"https://cdn.jsdelivr.net/gh/{config.REPO}@{sha}/{card_rel}"
            if branded:
                article["_branded_url"] = card_url

            html = compose.build_post(article, card_url, srcs, p["section"])
            labels = [p["section"], config.TREND_LABEL]
            topic = topic_label(p.get("topic"), article["title_hi"], trend["title"])
            if topic and not sensitive:      # no topic hub for crime/death/health-allegation stories
                labels.append(topic)
                print(f"  topic label: {topic}")
                tl = [x for x in st.setdefault("topics", []) if x != topic]
                st["topics"] = (tl + [topic])[-200:]
            story_data = {"held": not publish, "terms": hard_terms if not sensitive else [], "article": {k: article.get(k) for k in ("title_hi", "slug_en", "summary", "key_numbers", "_photo")},
                          "section": p["section"], "card_url": card_url, "date": TODAY}
            if config.DRY_RUN:
                os.makedirs("out", exist_ok=True)
                with open(f"out/{slug}.html", "w", encoding="utf-8") as f:
                    f.write(f"<h1>{article['title_hi']}</h1>\n<!-- publish={publish} reasons={reasons} -->\n{html}")
                with open(f"out/{slug}.check.json", "w", encoding="utf-8") as f:
                    json.dump({"check": check, "facts": facts, "rejected_facts": rejected,
                               "sources": [{k: x.get(k) for k in ("source", "title", "url")} for x in srcs]},
                              f, ensure_ascii=False, indent=1)
                try:
                    name, _, doc = stories.build(story_data["article"], p["section"], "https://www.bijlinews.com/", card_url)
                    with open(f"out/story-{name}", "w", encoding="utf-8") as f:
                        f.write(doc)
                except Exception as e:  # noqa: BLE001
                    print(f"  ! web story preview failed: {e}")
                post = {"url": "", "edit_url": f"out/{slug}.html"}
            else:
                post = bl.create(slug.replace("-", " "), article["title_hi"], html, labels, publish)
                imagestore.queue(st, card_rel, card_url, post.get("id", ""), article["title_hi"])
                recent.append((article["title_hi"], NOW.isoformat(), labels))   # later picks in this run see it
                descs = descriptions.add(descriptions.load(), post.get("id"), article["title_hi"],
                                         post.get("url", ""), post.get("edit_url", ""), article.get("search_description"))
                descriptions.save(descs)
                if publish and post.get("url"):
                    make_story(st, story_data, post["url"], post.get("id", ""))
                    social.share(article, post["url"], card_url, p["section"])
                    if not sensitive:
                        shabdkosh.remember(st, hard_terms, article["title_hi"], post["url"], post.get("id"))
                elif post.get("id"):
                    st.setdefault("pending", {})[post["id"]] = story_data   # story is made when you approve it

            status = "published" if publish else "draft"
            notify.post_report(status, ", ".join(reasons), article, post, check, trend)
            st["posts"].append({"date": TODAY, "trend": trend["title"], "title": article["title_hi"],
                                "status": status, "url": post.get("url", ""), "why": reasons,
                                "section": p["section"], "score": p.get("priority")})
            recent.append((article["title_hi"], NOW.isoformat()))
            done += 1
            sport += p["section"] == "खेल"
            print(f"  -> {status} {post.get('url') or post.get('edit_url')}")
        except llm.AIUnavailable as e:
            print(f"  skip (AI unavailable): {e}")
        except Exception:  # one bad topic must not stop the run
            err = traceback.format_exc()
            print(err)
            notify.run_failed(f"Topic: {trend['title']}\n\n{err}")

    explainer_of_the_day(st)
    save_state(st)
    git_push(state_files(), f"state: {NOW:%Y-%m-%d %H:%M} IST")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        notify.run_failed(traceback.format_exc())
        raise
