"""Google Web Stories (AMP) for published articles, served from GitHub Pages (folder docs/).

Each story: cover (photo + headline) -> the 3 summary points -> key numbers -> "read the full article".
Photos: Unsplash photos are shown from Unsplash's own URL (their rules), cropped to portrait by URL. Our AI covers are
wide, so an upright copy is cut from their middle (docs/stories/img/). Google wants an upright poster (3:4, at least
640x853) and warns "Image size smaller than recommended size" otherwise (Search Console, 25 Dec 2026).
"""
import glob
import datetime as dt
import html
import json
import os
import re

from . import brand, config, glossary

DOCS = "docs"
DIR = os.path.join(DOCS, "stories")
INDEX = os.path.join(DIR, "index.json")
LOGO = os.path.join(DOCS, "assets", "logo.png")
EXTRA_CSS = """amp-img.bg img{object-fit:cover}
.ai{display:block;font-size:12px;opacity:.8;margin-top:10px}
"""
ACCENT = {k: "#%02x%02x%02x" % v for k, v in brand.ACCENT.items()}


def base_url():
    if config.STORIES_URL:
        return config.STORIES_URL.rstrip("/")
    owner, _, repo = (config.REPO or "bijlinews/Bijlinews-desk").partition("/")
    return f"https://{owner.lower()}.github.io/{repo}"


def _photo(photo, w, h):
    if not photo or not photo.get("raw"):
        return ""
    return f"{photo['raw']}&w={w}&h={h}&fit=crop&crop=entropy&q=80&fm=jpg"


PW, PH = 1200, 1600                                    # the upright poster, 3:4
AI_MARK = b"compositeWithTrainedAlgorithmicMedia"      # written into every AI cover by brand.add_credit
AI_NOTE = "AI से बनी प्रतीकात्मक तस्वीर"


def _upright(card_url, section, name):
    """(poster URL, is it a photo?, files made) for a story whose picture is our own wide cover.
    AI cover: its middle, upright; the logo, section and address at the sides fall outside. Text card: a plain
    Bijli News poster for the section, because words must not be burned into a poster."""
    from PIL import Image
    m = re.search(r"@[^/]+/(images/.+\.jpg)$", card_url or "")
    src = m.group(1) if m else ""
    if src and os.path.exists(src):
        with open(src, "rb") as f:
            ai = AI_MARK in f.read()
        if ai:
            out = os.path.join(DIR, "img", name.replace(".html", ".jpg"))
            if not os.path.exists(out):
                img = Image.open(src).convert("RGB")
                h = img.height - 7                      # without the coloured line at the bottom
                w = round(h * PW / PH)
                x = (img.width - w) // 2
                os.makedirs(os.path.dirname(out), exist_ok=True)
                img.crop((x, 0, x + w, h)).resize((PW, PH), Image.LANCZOS).save(
                    out, "JPEG", quality=80, optimize=True, progressive=True)
                brand.add_credit(out, {"ai": True})
            return f"{base_url()}/stories/img/{os.path.basename(out)}", True, [out]
    keys = list(brand.ACCENT)
    out = os.path.join(DOCS, "assets", f"poster-{keys.index(section) + 1 if section in keys else 0}.jpg")
    if not os.path.exists(out):
        brand.poster(section, out, PW, PH)
    return f"{base_url()}/assets/{os.path.basename(out)}", False, [out]


def _sizes(photo, poster, card_url):
    """The pictures named in the data for Google: upright, 16:9, and for Unsplash photos also 4:3 and square."""
    if photo and photo.get("raw"):
        return [poster] + [_photo(photo, 1200, h) for h in (675, 900, 1200)]
    return [x for x in (poster, card_url) if x]


def _clip(s, n):
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def _layer(img, zoom="zoom-in"):
    return (f'<amp-story-grid-layer template="fill"><amp-img class="bg" src="{html.escape(img)}" width="720" height="1280" '
            f'layout="responsive" alt="" animate-in="{zoom}" animate-in-duration="9s"></amp-img></amp-story-grid-layer>')


def build(article, section, post_url, card_url, when=None, made=None, keep=None):
    """Return (file_name, url, html). Never raises for missing optional data. made: list that gets the new picture files.
    keep: {name, poster, bg, note, images} of an existing story whose words change but whose address and pictures stay."""
    when = when or dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30)))
    e = html.escape
    slug = re.sub(r"[^a-z0-9-]", "", (article.get("slug_en") or "news").lower())[:60] or "news"
    name = keep["name"] if keep else f"{when:%Y%m%d}-{slug}.html"
    url = f"{base_url()}/stories/{name}"
    title = _clip(article["title_hi"], 90)
    photo = article.get("_photo")
    bg = _photo(photo, 720, 1280)
    poster, note = _photo(photo, PW, PH), ""
    if keep:
        poster, bg, note = keep["poster"], keep["bg"], keep["note"]
    if not poster:
        try:
            poster, is_photo, files = _upright(card_url, section, name)
            if made is not None:
                made += files
            if is_photo:
                bg, note = poster, f'<small class="ai">{AI_NOTE}</small>'
        except Exception as x:  # noqa: BLE001
            print(f"  ! story poster: {x}")
            poster = card_url
    acc = ACCENT.get(section, "#e1001a")
    logo = f"{base_url()}/assets/logo.png"

    def page(pid, inner, img=None, zoom="zoom-in"):
        layer = (_layer(img, zoom) if img else '<amp-story-grid-layer template="fill"><div class="plain"></div></amp-story-grid-layer>')
        return (f'<amp-story-page id="{pid}" auto-advance-after="7s">{layer}'
                f'<amp-story-grid-layer template="fill"><div class="shade"></div></amp-story-grid-layer>'
                f'<amp-story-grid-layer template="vertical" class="bottom">{inner}</amp-story-grid-layer></amp-story-page>')

    pages = [page("cover",
                  f'<div class="brand" animate-in="fade-in"><span class="mark">⚡</span>बिजली न्यूज़</div>'
                  f'<span class="chip" animate-in="fade-in">{e(section or "ट्रेंडिंग")}</span>'
                  f'<h1 animate-in="fly-in-bottom">{e(title)}</h1>{note}', bg)]
    for i, b in enumerate((article.get("summary") or [])[:3], 1):
        pages.append(page(f"p{i}", f'<span class="num" animate-in="fade-in">{i}/3</span>'
                                   f'<p class="big" animate-in="fly-in-bottom">{e(_clip(b, 160))}</p>', bg,
                          "pan-left" if i % 2 else "pan-right"))
    nums = [n for n in (article.get("key_numbers") or []) if isinstance(n, dict) and n.get("value")][:3]
    if nums:
        tiles = "".join(f'<div class="tile" animate-in="whoosh-in-right" animate-in-delay="{0.2 * k:.1f}s">'
                        f'<b>{e(_clip(n["value"], 18))}</b><span>{e(_clip(n.get("label", ""), 40))}</span></div>'
                        for k, n in enumerate(nums))
        pages.append(page("nums", f'<h2 animate-in="fade-in">अहम आँकड़े</h2>{tiles}', None))
    pages.append(f'<amp-story-page id="end">'
                 f'<amp-story-grid-layer template="fill"><div class="plain"></div></amp-story-grid-layer>'
                 f'<amp-story-grid-layer template="vertical" class="center">'
                 f'<div class="brand big2"><span class="mark">⚡</span>बिजली न्यूज़</div>'
                 f'<p class="tag">खबर भी, वजह भी</p><p class="big">{e(title)}</p></amp-story-grid-layer>'
                 f'<amp-story-page-outlink layout="nodisplay" cta-image="{e(logo)}">'
                 f'<a href="{e(post_url)}">पूरी खबर पढ़ें</a></amp-story-page-outlink></amp-story-page>')

    css = """
amp-story{font-family:'Mukta',sans-serif;color:#fff}
.shade{background:linear-gradient(180deg,rgba(0,0,0,.15) 0%,rgba(0,0,0,.25) 45%,rgba(0,0,0,.88) 100%)}
.plain{background:linear-gradient(160deg,ACC 0%,#140306 75%)}
.bottom{align-content:end;padding:28px 22px 56px}
.center{align-content:center;justify-items:center;text-align:center;padding:30px}
.brand{display:flex;align-items:center;gap:8px;font-weight:800;font-size:20px}
.brand.big2{font-size:34px}
.mark{display:inline-flex;width:34px;height:34px;border-radius:50%;background:#e1001a;align-items:center;justify-content:center;font-size:18px}
.chip{justify-self:start;background:#ffc107;color:#111;font-weight:800;font-size:15px;padding:3px 10px;border-radius:6px;margin-top:10px}
h1{font-size:31px;line-height:1.3;font-weight:800;margin:10px 0 0}
h2{font-size:28px;font-weight:800;margin:0 0 12px}
.big{font-size:25px;line-height:1.45;font-weight:700;margin:6px 0 0}
.num{font-weight:800;color:#ffc107;font-size:18px}
.tag{color:#ffc107;font-weight:700;margin:6px 0 18px}
.tile{background:#fff;color:#111;border-left:8px solid ACC;border-radius:12px;padding:14px 16px;margin:0 0 12px}
.tile b{display:block;font-size:30px;color:ACC;line-height:1.2}
.tile span{font-size:17px}
""".replace("ACC", acc) + EXTRA_CSS
    ld = {"@context": "https://schema.org", "@type": "NewsArticle", "headline": title, "inLanguage": "hi-IN",
          "datePublished": when.isoformat(), "image": (keep or {}).get("images") or _sizes(photo, poster, card_url), "mainEntityOfPage": url,
          "publisher": {"@type": "NewsMediaOrganization", "name": "बिजली न्यूज़", "logo": {"@type": "ImageObject", "url": logo}}}
    doc = f"""<!doctype html>
<html ⚡ lang="hi">
<head>
<meta charset="utf-8">
<title>{e(title)} | बिजली न्यूज़</title>
<link rel="canonical" href="{e(url)}">
<meta name="viewport" content="width=device-width">
<meta name="description" content="{e(_clip(' '.join(article.get('summary') or []), 155))}">
<script async src="https://cdn.ampproject.org/v0.js"></script>
<script async custom-element="amp-story" src="https://cdn.ampproject.org/v0/amp-story-1.0.js"></script>
<link rel="preconnect" href="https://fonts.gstatic.com">
<link href="https://fonts.googleapis.com/css2?family=Mukta:wght@400;700;800&display=swap" rel="stylesheet">
<script type="application/ld+json">{json.dumps(ld, ensure_ascii=False).replace("</", "<\\/")}</script>
<style amp-boilerplate>body{{-webkit-animation:-amp-start 8s steps(1,end) 0s 1 normal both;-moz-animation:-amp-start 8s steps(1,end) 0s 1 normal both;-ms-animation:-amp-start 8s steps(1,end) 0s 1 normal both;animation:-amp-start 8s steps(1,end) 0s 1 normal both}}@-webkit-keyframes -amp-start{{from{{visibility:hidden}}to{{visibility:visible}}}}@-moz-keyframes -amp-start{{from{{visibility:hidden}}to{{visibility:visible}}}}@-ms-keyframes -amp-start{{from{{visibility:hidden}}to{{visibility:visible}}}}@-o-keyframes -amp-start{{from{{visibility:hidden}}to{{visibility:visible}}}}@keyframes -amp-start{{from{{visibility:hidden}}to{{visibility:visible}}}}</style><noscript><style amp-boilerplate>body{{-webkit-animation:none;-moz-animation:none;-ms-animation:none;animation:none}}</style></noscript>
<style amp-custom>{css}</style>
</head>
<body>
<amp-story standalone title="{e(title)}" publisher="बिजली न्यूज़" publisher-logo-src="{e(logo)}" poster-portrait-src="{e(poster)}">
{''.join(pages)}
</amp-story>
</body>
</html>
"""
    return name, url, doc


def upgrade_old():
    """Older stories get the upright poster, the bigger pictures for Google and, where the cover is an AI picture, that
    picture behind the text. A story is done once; the words, address and date never change. Returns changed paths."""
    changed = []
    for path in sorted(glob.glob(os.path.join(DIR, "2*.html"))):
        try:
            with open(path, encoding="utf-8") as f:
                old = f.read()
            if 'class="bg"' in old or EXTRA_CSS.strip() in old:
                continue
            esc = re.search(r'poster-portrait-src="([^"]+)"', old).group(1)
            pic = html.unescape(esc)
            ld = re.search(r'"image": (\["[^"]+"\])', old)
            if not ld or json.loads(ld.group(1)) != [pic]:
                continue
            new, files = old, []
            if "images.unsplash.com" in pic:
                raw = pic.split("&w=640&h=853")[0]
                if raw == pic:
                    continue
                photo = {"raw": raw}
                poster = _photo(photo, PW, PH)
                pics = _sizes(photo, poster, "")
                new = new.replace('<amp-img src="', '<amp-img class="bg" src="')
            else:
                section = html.unescape(re.search(r'<span class="chip"[^>]*>([^<]*)</span>', old).group(1))
                poster, is_photo, files = _upright(pic, section, os.path.basename(path))
                pics = _sizes(None, poster, pic)
                if is_photo:
                    plain = '<amp-story-grid-layer template="fill"><div class="plain"></div></amp-story-grid-layer>'
                    for pid, zoom in (("cover", "zoom-in"), ("p1", "pan-left"), ("p2", "pan-right"), ("p3", "pan-left")):
                        head = f'<amp-story-page id="{pid}" auto-advance-after="7s">'
                        new = new.replace(head + plain, head + _layer(poster, zoom))
                    new = new.replace("</h1>", f'</h1><small class="ai">{AI_NOTE}</small>', 1)
            new = new.replace(f'poster-portrait-src="{esc}"', f'poster-portrait-src="{html.escape(poster)}"')
            new = new.replace(ld.group(0), '"image": ' + json.dumps(pics, ensure_ascii=False).replace("</", "<\\/"))
            new = new.replace("</style>\n</head>", EXTRA_CSS + "</style>\n</head>", 1)
            if EXTRA_CSS not in new:
                continue
            with open(path, "w", encoding="utf-8") as f:
                f.write(new)
            changed += [path, *files]
        except Exception as x:  # noqa: BLE001
            print(f"  ! older story {os.path.basename(path)}: {x}")
    if changed:
        print(f"  older web stories updated: {sum(1 for c in changed if c.endswith('.html'))}")
    return list(dict.fromkeys(changed))


def rewrite(path, article):
    """An article was corrected in Blogger: its Web Story gets the same words. True if the file changed."""
    with open(path, encoding="utf-8") as f:
        old = f.read()
    data = glossary._data()
    art = {"title_hi": _right(article["title_hi"], data), "summary": [_right(b, data) for b in article.get("summary") or []],
           "key_numbers": article.get("key_numbers") or []}
    esc = html.escape
    if esc(_clip(art["title_hi"], 90)) in old and all(esc(_clip(b, 160)) in old for b in art["summary"][:3]):
        return False
    one = lambda pat: (re.search(pat, old) or [None, ""])[1]
    ld = json.loads(one(r'<script type="application/ld\+json">(.*?)</script>').replace("<\\/", "</"))
    keep = {"name": os.path.basename(path), "poster": html.unescape(one(r'poster-portrait-src="([^"]+)"')),
            "bg": html.unescape(one(r'<amp-img class="bg" src="([^"]+)"')), "images": ld.get("image"),
            "note": one(r'(<small class="ai">[^<]*</small>)')}
    _, _, doc = build(art, html.unescape(one(r'<span class="chip"[^>]*>([^<]*)</span>')),
                      html.unescape(one(r'<amp-story-page-outlink[^>]*>\s*<a href="([^"]+)"')), "",
                      when=dt.datetime.fromisoformat(ld["datePublished"]), keep=keep)
    with open(path, "w", encoding="utf-8") as f:
        f.write(doc)
    return True


def sync(get_post, days=4):
    """The stories of the last days follow their articles: corrected words are taken over, and the story of an article
    that is no longer live is removed. get_post(id) -> post dict or None if deleted. Returns changed paths."""
    try:
        with open(INDEX, encoding="utf-8") as f:
            idx = json.load(f)
    except (FileNotFoundError, ValueError):
        return []
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    changed, out = [], []
    for it in idx:
        path = os.path.join(DIR, os.path.basename(it.get("story") or ""))
        if it.get("date", "") < since or not it.get("id") or not os.path.isfile(path):
            out.append(it)
            continue
        try:
            post = get_post(it["id"])
            if post is None or post.get("status") not in ("LIVE", None):
                os.remove(path)
                changed.append(path)
                print(f"  web story removed (its article is not live): {it.get('title', '')[:60]}")
                continue
            art = from_post(post)
            if art["title_hi"] and art["summary"] and rewrite(path, art):
                it["title"] = art["title_hi"]
                changed.append(path)
                print(f"  web story corrected: {art['title_hi'][:60]}")
        except Exception as x:  # noqa: BLE001
            print(f"  ! web story check {it.get('id')}: {x}")
        out.append(it)
    if changed:
        with open(INDEX, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=0)
        _write_listing(out)
        changed += [INDEX, os.path.join(DIR, "index.html")]
    return changed


def from_post(post):
    """Headline, summary and number tiles as they stand in the Blogger post now (after corrections by hand)."""
    c = post.get("content") or ""
    text = lambda s: html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", s))).strip()
    m = re.search(r"<!--bn-title:(.*?)-->", c, re.S)
    box = re.search(r'<div class="bn-summary">.*?</ul>', c, re.S)
    nums = re.findall(r'<div class="bn-num"><b>(.*?)</b>\s*<span>(.*?)</span>', c, re.S)
    return {"title_hi": text(m[1]) if m else text(post.get("title", "")),
            "summary": [text(b) for b in re.findall(r"<li>(.*?)</li>", box[0], re.S)] if box else [],
            "key_numbers": [{"value": text(v), "label": text(l)} for v, l in nums]}


def _right(text, data):
    """Right names and no source numbers in a finished story or title (glossary.tidy + headlines corrected by hand)."""
    for old, new in (data.get("old_headlines") or {}).items():
        for a, b in ((old, new), (html.escape(old), html.escape(new)), (_clip(old, 90), new), (html.escape(_clip(old, 90)), html.escape(new))):
            text = text.replace(a, b)
    for old, new in (data.get("fixes") or {}).items():
        text = text.replace(old, new)
    return glossary.tidy(text, data)


def tidy_old():
    """Older stories: the same name corrections as in the articles. Only files that change are written."""
    data, changed = glossary._data(), []
    for path in sorted(glob.glob(os.path.join(DIR, "2*.html"))):
        try:
            with open(path, encoding="utf-8") as f:
                old = f.read()
            new = _right(old, data)
            if new != old and new.count("<amp-story-page ") == old.count("<amp-story-page "):
                with open(path, "w", encoding="utf-8") as f:
                    f.write(new)
                changed.append(path)
        except Exception as x:  # noqa: BLE001
            print(f"  ! older story {os.path.basename(path)}: {x}")
    if changed:
        print(f"  names corrected in {len(changed)} older web stories")
    return changed


def save(article, section, post_url, card_url, post_id=""):
    """Write the story + update the index used by the website. Returns list of changed paths."""
    made = []
    name, url, doc = build(article, section, post_url, card_url, made=made)
    os.makedirs(DIR, exist_ok=True)
    with open(os.path.join(DIR, name), "w", encoding="utf-8") as f:
        f.write(doc)
    changed = [os.path.join(DIR, name), *made]
    if not os.path.exists(LOGO):
        brand.logo(LOGO)
        changed.append(LOGO)
    try:
        with open(INDEX, encoding="utf-8") as f:
            idx = json.load(f)
    except (FileNotFoundError, ValueError):
        idx = []
    idx = [s for s in idx if s.get("story") != url and s.get("post") != post_url]
    idx.insert(0, {"title": article["title_hi"], "story": url, "post": post_url, "id": post_id,
                   "poster": _photo(article.get("_photo"), 480, 853) or
                   (f"{base_url()}/stories/img/{name.replace('.html', '.jpg')}" if any("/img/" in m.replace(os.sep, "/") for m in made)
                    else card_url), "section": section,
                   "date": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})
    idx = idx[:60]
    data = glossary._data()
    for it in idx:
        it["title"] = _right(it.get("title", ""), data)
    with open(INDEX, "w", encoding="utf-8") as f:
        json.dump(idx, f, ensure_ascii=False, indent=0)
    changed.append(INDEX)
    _write_listing(idx)
    changed.append(os.path.join(DIR, "index.html"))
    nojekyll = os.path.join(DOCS, ".nojekyll")
    if not os.path.exists(nojekyll):
        open(nojekyll, "w").close()
        changed.append(nojekyll)
    print(f"  web story: {url}")
    changed += upgrade_old() + tidy_old()
    changed = list(dict.fromkeys(changed))
    return changed, url


def _write_listing(idx):
    e = html.escape
    cards = "".join(f'<a href="{e(s["story"])}"><img src="{e(s["poster"])}" alt="" loading="lazy"><b>{e(s["title"])}</b></a>'
                    for s in idx)
    doc = f"""<!doctype html><html lang="hi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>वेब स्टोरीज़ | बिजली न्यूज़</title><link rel="canonical" href="{base_url()}/stories/">
<style>body{{margin:0;font-family:Mukta,system-ui,sans-serif;background:#111;color:#fff}}h1{{margin:0;padding:18px 16px;background:#e1001a}}
main{{display:grid;grid-template-columns:repeat(auto-fill,minmax(160px,1fr));gap:12px;padding:16px}}
a{{position:relative;display:block;aspect-ratio:9/15;border-radius:10px;overflow:hidden;color:#fff;text-decoration:none;background:#222}}
img{{width:100%;height:100%;object-fit:cover}}b{{position:absolute;left:0;right:0;bottom:0;padding:40px 10px 10px;background:linear-gradient(transparent,#000);font-size:15px;line-height:1.4}}</style>
</head><body><h1>⚡ बिजली न्यूज़ वेब स्टोरीज़</h1><main>{cards}</main>
<p style="padding:0 16px 24px"><a href="https://www.bijlinews.com/" style="display:inline;aspect-ratio:auto;background:none;color:#ffc107">bijlinews.com पर सभी खबरें →</a></p></body></html>
"""
    with open(os.path.join(DIR, "index.html"), "w", encoding="utf-8") as f:
        f.write(doc)
