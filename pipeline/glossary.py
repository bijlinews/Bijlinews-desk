"""Fix known recurring spelling/translation mistakes (pipeline/glossary.json) in an article."""
import json
import os

from . import hindi

_PATH = os.path.join(os.path.dirname(__file__), "glossary.json")
TEXT_KEYS = ("title_hi", "body_html", "search_description", "image_alt", "why_it_matters")


def load():
    try:
        with open(_PATH, encoding="utf-8") as f:
            return {k: v for k, v in json.load(f).get("fixes", {}).items() if k and isinstance(v, str)}
    except (OSError, ValueError):
        return {}


def _data():
    try:
        with open(_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def tidy(s, data=None):
    """One text: normal spaces, right names, no source numbers. Also used for the Web Stories."""
    data = _data() if data is None else data
    return hindi.notes(hindi.names(hindi.spaces(s), data.get("names") or {}, data.get("latin") or {}))


def _fix(s, fixes):
    if not isinstance(s, str):
        return s
    for wrong in sorted(fixes, key=len, reverse=True):   # longest first, so "X (TRC)" wins over "X"
        s = s.replace(wrong, fixes[wrong])
    return tidy(s, _fix.data)


_fix.data = _data()


def apply(article, fixes=None):
    fixes = load() if fixes is None else fixes
    for k in TEXT_KEYS:
        if k in article:
            article[k] = _fix(article[k], fixes)
    article["summary"] = [_fix(s, fixes) for s in (article.get("summary") or [])]
    for key, fields in (("key_numbers", ("value", "label")), ("timeline", ("when", "what")), ("faq", ("q", "a"))):
        for item in article.get(key) or []:
            if isinstance(item, dict):
                for f in fields:
                    item[f] = _fix(item.get(f), fixes)
    if isinstance(article.get("body_html"), str):
        article["body_html"] = hindi.repeats(hindi.outlets(article["body_html"]))
    return article
