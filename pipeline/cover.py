"""Cover image for a new article, best first:
1) an AI image made for the story (Cloudflare Workers AI), checked by an AI photo editor (vision model);
2) an Unsplash photo found with India-first search words, also checked by the AI photo editor;
3) nothing (the caller then makes our branded text card).

Rules for AI images (honesty): a symbolic scene only. No real person's face, no scene presented as the real
event, no text/logos/flags. They are always labelled "AI से बनी प्रतीकात्मक तस्वीर" under the image and
carry the IPTC "AI-generated" marker inside the file (see brand.add_credit)."""
import base64
import io
import json
import os
import re

import requests
from PIL import Image

from . import brand, config, editorial, image, llm

CF_BASE = "https://api.cloudflare.com/client/v4/accounts/{acc}/ai/run/{model}"
SCENE_RULES = ("Photorealistic editorial news photograph, natural light, wide 16:9 composition, set in India "
               "with Indian people, streets, buildings and vehicles. No text, no words, no letters, no signs, "
               "no number plates in focus, no logos, no flags, no emblems, no watermarks. "
               "People only small in the frame, from behind or far away; no close-up faces, no face masks.")
FOREIGN = re.compile(r"\b(fema|nypd|lapd|fbi|cia|homeland|u\.?s\.?a?|united states|america|american|uk|british|"
                     r"london|new york|washington|china|chinese|europe|european|canada|australia|logo|sign|"
                     r"signage|flag|text|letter|words?|poster|banner)\b", re.I)


def enabled():
    return bool(config.AI_IMAGES and config.CF_ACCOUNT_ID and config.CF_API_TOKEN)


def _cf(model, **kw):
    url = CF_BASE.format(acc=config.CF_ACCOUNT_ID, model=model)
    return requests.post(url, headers={"Authorization": f"Bearer {config.CF_API_TOKEN}"}, timeout=120, **kw)


def generate(prompt):
    """JPEG bytes of a new 1200x672 image, or None."""
    try:
        r = _cf(config.CF_IMAGE_MODEL, files={"prompt": (None, prompt), "width": (None, "1200"),
                                              "height": (None, "672")})
        if r.status_code != 200:
            print(f"  ! AI image failed: HTTP {r.status_code} {r.text[:160]}")
            return None
        img = (r.json().get("result") or {}).get("image")
        return base64.b64decode(img) if img else None
    except Exception as e:  # noqa: BLE001  — an image problem must never stop an article
        print(f"  ! AI image failed: {e}")
        return None


def _small(img_bytes):
    im = Image.open(io.BytesIO(img_bytes)).convert("RGB")
    im.thumbnail((768, 768))
    b = io.BytesIO()
    im.save(b, "JPEG", quality=80)
    return "data:image/jpeg;base64," + base64.b64encode(b.getvalue()).decode()


def check(img_bytes, headline, kind):
    """AI photo editor. Returns (ok, score 0-10, reason); (None, 0, why) if the checker is unavailable."""
    prompt = f"""You are the photo editor of an Indian Hindi news website. Judge this {kind} as the cover image for this story:
"{headline}"
Reject it (ok=false) if ANY of these is true:
- it shows a logo, flag, emblem, uniform badge text or agency name of another country (e.g. FEMA, NYPD, US police);
- it has prominent readable or garbled text, letters or signs;
- it shows a recognisable face in close-up, or people in sinister face masks;
- it looks clearly foreign when the story is about India;
- it has obvious AI defects (extra fingers, melted or distorted objects, warped vehicles, impossible scenes);
- it is unrelated to the story's subject, misleading about what happened, graphic or disturbing;
- it shows sick patients, victims or injured people (for illness, death, crime or accident stories).
This is a SYMBOLIC illustration: the real people in the story are never shown, and that is correct.
A setting that matches the story's subject is a GOOD fit: a cricket ground for a cricket story, a hospital for a
health story, police vehicles for a security story, a trading screen for a markets story (score 6-8; 9-10 only if
it is also specific to this story). "Unrelated" means the subject does not match (e.g. a street market for a cricket story).
Return only JSON: {{"ok": true or false, "score": 0-10 for how well it fits the story, "reason": "short"}}"""
    body = {"messages": [{"role": "user", "content": [{"type": "text", "text": prompt},
                                                      {"type": "image_url", "image_url": {"url": _small(img_bytes)}}]}],
            "max_tokens": 200, "temperature": 0}
    try:
        r = _cf(config.CF_CHECK_MODEL, json=body)
        if r.status_code != 200:
            return None, 0, f"checker HTTP {r.status_code}"
        res = r.json().get("result") or {}
        text = res.get("response") or ((res.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        m = re.search(r"\{.*\}", text if isinstance(text, str) else json.dumps(text), re.S)
        data = json.loads(m.group(0)) if m else {}
        return bool(data.get("ok")), int(data.get("score") or 0), str(data.get("reason", ""))[:160]
    except Exception as e:  # noqa: BLE001
        return None, 0, f"checker failed: {e}"


def brief(article, section):
    """Scene descriptions for the AI image + India-first Unsplash search words, from the finished article."""
    prompt = f"""You choose the cover image for a Hindi news article.
Headline: {article['title_hi']}
Summary: {' | '.join(article.get('summary', [])[:3])}
Section: {section}

Return JSON:
- "headline_en": the headline in plain English.
- "scene_en": ONE sentence describing a symbolic news photo for this story that an AI will draw: the most
   natural, obvious setting of the story's subject, as a news photographer would shoot it, e.g. cricket -> an
   Indian cricket ground with players far away; health -> a hospital ward or corridor; markets -> trading screens
   in an office; security -> police vehicles or commandos far away; politics -> a crowd at a rally seen from behind.
   No gimmicks (no clocks, memorabilia, symbols), and name a city or state ONLY if the story names it.
   For illness, death, crime or accident stories: never patients, victims, injured people or bodies; use a
   building exterior, an empty corridor, an ambulance or police tape seen from a distance instead.
   NEVER a real or named person, never a specific real event shown as if photographed (no "the protest at X"),
   no text, signs or logos, and no specific famous building or landmark (the AI draws them wrongly; use a
   typical street, office, market or setting of that city instead). Example: "Indian police escort vehicles with beacon lights driving on a tree-lined road in Patna at dusk".
- "scene2_en": a different, simpler scene for a second try.
- "queries_en": 3 English stock-photo searches, most specific first, each 2-4 words, objects or places only,
   with an Indian place or "india" in the first two (e.g. "patna bihar street", "indian police jeep", "police convoy").
   Never a person's name, brand, party or team name."""
    try:
        data, _ = llm.ask(prompt, providers=("groq", "groq_alt"), temperature=0.3, max_tokens=600)
        data = llm.as_dict(data)
    except llm.AIUnavailable as e:
        print(f"  ! image brief: AI unavailable ({e})")
        data = {}
    q = [str(x).strip() for x in (data.get("queries_en") or []) if str(x).strip()][:3]
    if article.get("image_query_en"):
        q.append(article["image_query_en"])
    return {"headline": str(data.get("headline_en") or article["title_hi"]),
            "scenes": [s for s in (data.get("scene_en"), data.get("scene2_en")) if s],
            "queries": q}


def _use_unsplash(p, section, out_path):
    image.unsplash_ping(p)
    if brand.branded_photo(p["url"], section, out_path, credit={"ai": False, "creator": p["credit_name"]}):
        return dict(p, kind="unsplash")
    return None


def pick(article, section, out_path, used=()):
    """Make the branded cover at out_path. Returns a photo dict (kind 'ai' or 'unsplash') or None."""
    b = brief(article, section)
    print(f"  image brief: {json.dumps(b, ensure_ascii=False)[:300]}")

    # 1) AI image made for the story
    if enabled():
        for scene in b["scenes"][:2]:
            data = generate(f"{scene}. {SCENE_RULES}")
            if not data:
                break                       # service down or out of free quota: go to Unsplash
            ok, score, why = check(data, b["headline"], "AI-generated image")
            print(f"  AI image check: ok={ok} score={score} ({why})")
            if ok and score >= config.MIN_IMAGE_SCORE:
                tmp = out_path + ".src.jpg"
                with open(tmp, "wb") as f:
                    f.write(data)
                made = brand.branded_photo(tmp, section, out_path, credit={"ai": True})
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                if made:
                    return {"kind": "ai", "id": "", "scene_en": scene, "alt_en": scene}
            if ok is None:
                break                       # checker unavailable: don't publish an unchecked AI image

    # 2) Unsplash, India-first words. Every photo is checked (2 per search word, 6 in all); if none reaches the
    #    score, the best photo the checker accepted is used. Unchecked photos are used only if the checker is down.
    checks, best, checker_down = 0, None, not enabled()
    for q in b["queries"]:
        per_q = 0
        for p in image.unsplash_candidates(q, used=used):
            if FOREIGN.search(p.get("alt_en", "")):
                print(f"  skip Unsplash photo: '{p['alt_en'][:60]}'")
                continue
            if not checker_down:
                if checks >= 6 or per_q >= 2:
                    break
                try:
                    thumb = requests.get(p["raw"] + "&w=768&q=70&fm=jpg", timeout=30).content
                    ok, score, why = check(thumb, b["headline"], "stock photo")
                except Exception as e:  # noqa: BLE001
                    ok, score, why = None, 0, str(e)
                checks += 1
                per_q += 1
                print(f"  Unsplash check '{q}': ok={ok} score={score} ({why})")
                if ok is None:
                    checker_down = True     # use the word filter only, like before
                elif not ok:
                    continue
                elif score < config.MIN_IMAGE_SCORE - 1:
                    if not best or score > best[0]:
                        best = (score, p)
                    continue
            return _use_unsplash(p, section, out_path)
        if checks >= 6:
            break
    if best:
        print(f"  using best checked Unsplash photo (score {best[0]})")
        return _use_unsplash(best[1], section, out_path)
    return None
