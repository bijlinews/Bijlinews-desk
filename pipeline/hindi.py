"""Hindi clean-up by plain Python (no AI): right names, no robot notes, normal spaces (26 Dec 2026).

A review of the live posts found "प्रिया गांधी" for Priyanka Gandhi, notes such as "(स्रोत 2)" or "(F1)" left in the
text, words like "प्रीliminary", and thin spaces that glue words together on phones ("पर1,25,720रुपए").
Names live in glossary.json ("names"): add a line there whenever a wrong one is seen."""
import re

_D = r"\u0900-\u0963\u0966-\u097F"          # Hindi letters, signs and digits, but NOT the full stop । (U+0964) or ॥
NB, NE = rf"(?<![{_D}])", rf"(?![{_D}])"
_S = r"स्रोत\s*\d+"
_SM = _S + r"(?:\s*(?:,|और|व)\s*(?:स्रोत\s*)?\d+)*"
_F = r"(?:F\d{1,2}|फैक्ट[\s-]*(?:स्रोत\s*)?F?\d{1,2})"
_FM = _F + r"(?:\s*(?:,|और|व)\s*" + _F + r")*"
_ANY = rf"(?:{_SM}|{_FM})"
LEFT = re.compile(rf"{_S}|\(\s*F\d{{1,2}}\b|फैक्ट[\s-]*F?\d")
MIXED = re.compile(rf"[{_D}][A-Za-z]{{2,}}|[A-Za-z]{{2,}}[{_D}]")
_GLUED = re.compile(rf"(?<=[{_D}])(?=[A-Z]{{2,}}(?![a-z]))|(?<![A-Za-z])([A-Z]{{2,}})(?=[{_D}])")     # "BJPने", "गैरBJP"


def spaces(s):
    """Thin and non-breaking spaces -> a normal space; the non-breaking hyphen -> a normal one."""
    s = re.sub(r"[\u00a0\u2007\u2009\u200a\u202f]", " ", s)
    s = s.replace("\u2011", "-").replace("\u200b", "")
    return _GLUED.sub(lambda m: (m[1] or "") + " ", s)


def names(s, words, latin=None):
    for wrong in sorted(words, key=len, reverse=True):
        if wrong in s:
            s = re.sub(NB + re.escape(wrong) + NE, words[wrong], s)
    for wrong, right in (latin or {}).items():
        if wrong in s:
            s = re.sub(rf"\b{re.escape(wrong)}\b", right, s)
    return s


def notes(s):
    """Take out the writer's own fact and source numbers; the sentence stays as it is."""
    if not LEFT.search(s):
        return s
    s = re.sub(rf"\s*\(\s*{_ANY}(?:\s*,\s*{_ANY})*\s*\)", "", s)
    s = re.sub(rf"\(([^()<>]*?),\s*{_ANY}\s*\)", r"(\1)", s)
    s = re.sub(rf"\({_ANY}\s*,\s*([^()<>]*?)\)", r"(\1)", s)
    s = re.sub(rf",?\s*(?:और\s*)?(?:यह\s*)?जैसा कि\s*(?:दोनों\s*)?{_ANY}\s*(?:दोनों\s*)?(?:ने|में)\s*"
               r"(?:बताया|रिपोर्ट किया|कहा|उल्लेख किया|पुष्टि की|दिया)(?: गया)?(?: है)?", "", s)
    s = re.sub(rf",\s*यह (?:जानकारी|तथ्य)\s*{_ANY}\s*(?:ने|में|से)\s*(?:दी|दिया|बताया|मिली)(?: गई| गया)?(?: है)?", "", s)
    s = re.sub(rf"{_ANY}\s*(?:ने\s*(?:यह भी\s*)?(?:बताया|कहा)|में\s*(?:बताया|कहा) गया है) कि\s*", "", s)
    s = re.sub(rf"{_ANY}\s*(?:के अनुसार|के मुताबिक)\s*,?\s*", "", s)
    # a whole sentence that only talks about the source number
    s = re.sub(rf"(?:(?<=।)|(?<=>))\s*(?:यह|ये|सभी|उक्त)[^।<>]{{0,60}}{_ANY}[^।<>]*।", "", s)
    return s


def outlets(html):
    """"(kanaknews)" after every sentence: each outlet in brackets is kept once in the article."""
    seen = set()

    def one(m):
        k = re.sub(r"\s*(?:के अनुसार|के मुताबिक).*$", "", m[1]).strip().lower()
        if k in seen:
            return ""
        seen.add(k)
        return m[0]
    # "... देना होगा — Dynamite News के मुताबिक।" -> "... देना होगा।" (the outlets are listed under the article anyway)
    html = re.sub(r"\s*[—–]\s*[A-Z][A-Za-z0-9 .&'-]{2,40}\s*(?:के मुताबिक|के अनुसार|की रिपोर्ट)(?=\s*[।<])", "", html)
    html = re.sub(r"(?<=[A-Za-z0-9]) on MSN\b", "", html)                                  # "Mint on MSN" -> "Mint"
    html = re.sub(r"\s*\((?:english|hindi|www)\.[A-Za-z0-9 .,&'-]{3,60}\)", "", html)      # "(english.lokshahi, ABP News)"
    html = re.sub(r"\s*\(([A-Za-z][A-Za-z0-9 .&'-]{3,40}?(?:\s*(?:के अनुसार|के मुताबिक))?)\)(?=\s*[।.,<]|\s+[\u0900-\u097F])",
                  one, html)
    return re.sub(r"(?<=[\u0900-\u097F)])\.(?=\s|<|$)", "।", html)      # Hindi sentences end with ।, not a full stop


def repeats(html):
    """The same sentence twice: the second one goes."""
    seen = set()

    def one(m):
        k = re.sub(r"[^\u0900-\u097FA-Za-z0-9]", "", m[0])
        if len(k) > 25 and k in seen:
            return ""
        seen.add(k)
        return m[0]
    html = re.sub(r"[^।<>]{12,}।", one, html)
    return re.sub(r"<(p|li)>\s*</\1>", "", html)


def problems(article):
    """What is still plainly wrong and must not go live, as short notes; [] = clean."""
    title = str(article.get("title_hi") or "")
    parts = [title, " ".join(map(str, article.get("summary") or [])), str(article.get("body_html") or ""),
             str(article.get("search_description") or ""), str(article.get("why_it_matters") or "")]
    for key in ("key_numbers", "timeline", "faq"):
        for it in article.get(key) or []:
            if isinstance(it, dict):
                parts += [str(v) for v in it.values()]
    text = re.sub(r"<[^>]+>", " ", "\n".join(parts))
    out = []
    if LEFT.search(text):
        out.append("source numbers left in the text: " + LEFT.search(text)[0])
    if MIXED.search(text):
        out.append("a word half Hindi, half English: " + MIXED.search(text)[0])
    if re.search(r"\b[a-z]{4,}\b", title):
        out.append("an English word in the headline: " + re.search(r"\b[a-z]{4,}\b", title)[0])
    if not re.search(r"[\u0900-\u097F]{3}", title):
        out.append("the headline is not in Hindi")
    if len(title) > 110:
        out.append(f"the headline is too long ({len(title)} characters)")
    return out
