"""AI client for Groq (two different models on one free key), and optional OpenRouter/Mistral.
All are OpenAI-compatible.

ask(prompt, providers=["openrouter", "groq"]) tries each provider in order and returns
(json_result, provider_name). If a model name has been retired, it picks the best available
model from the provider's /models list automatically.
"""
import json
import re
import time

import requests

from . import config


class AIUnavailable(RuntimeError):
    """Every provider failed (outage, rate limit, missing key)."""


class KeyProblem(AIUnavailable):
    """This Groq key is invalid or has used up its daily allowance: try the next key."""


class TooLarge(AIUnavailable):
    """The prompt is bigger than the free plan allows; retry with fewer sources."""
    per_minute = False      # True: over this model's per-minute allowance (HTTP 429); another model may still take it


PROVIDERS = {
    "groq": {
        "base": "https://api.groq.com/openai/v1",
        "key": lambda: config.GROQ_API_KEY,
        "model": lambda: config.GROQ_MODEL,
        # best first; used only if the configured model no longer exists
        "prefer": ["openai/gpt-oss-120b", "qwen/qwen3", "llama-3.3-70b", "llama-4", "gpt-oss-20b"],
    },
    # a second, different model on the same Groq key: backup writer and independent fact-checker
    "groq_alt": {
        "base": "https://api.groq.com/openai/v1",
        "key": lambda: config.GROQ_API_KEY,
        "model": lambda: config.GROQ_ALT_MODEL,
        "prefer": ["llama-3.3-70b", "qwen/qwen3", "llama-4", "kimi", "gpt-oss-20b"],
    },
    "openrouter": {
        "base": "https://openrouter.ai/api/v1",
        "key": lambda: config.OPENROUTER_API_KEY,
        "model": lambda: config.OPENROUTER_MODEL,
        # free models only (ids ending in ":free"), best first
        "prefer": ["nemotron-3-ultra", "nemotron-3.5-super", "deepseek", "qwen3", "llama-3.3-70b", "gpt-oss-120b", "gemma", ""],
        "free_only": True,
    },
    "mistral": {
        "base": "https://api.mistral.ai/v1",
        "key": lambda: config.MISTRAL_API_KEY,
        "model": lambda: config.MISTRAL_MODEL,
        "prefer": ["mistral-medium-latest", "mistral-large-latest", "mistral-medium", "mistral-large", "mistral-small-latest"],
    },
}
_resolved = {}


def _headers(p):
    h = {"Authorization": f"Bearer {PROVIDERS[p]['key']()}", "Content-Type": "application/json"}
    if p == "openrouter":
        h.update({"HTTP-Referer": "https://www.bijlinews.com", "X-Title": "Bijlinews Desk"})
    return h


def _pick_model(p):
    url = PROVIDERS[p].get("catalog") or f"{PROVIDERS[p]['base']}/models"
    r = requests.get(url, headers=_headers(p), timeout=60)
    r.raise_for_status()
    data = r.json()
    ids = [m.get("id", "") for m in (data if isinstance(data, list) else data.get("data", []))]
    if PROVIDERS[p].get("free_only"):
        ids = [i for i in ids if i.endswith(":free")]
    for want in PROVIDERS[p]["prefer"]:
        hits = sorted([i for i in ids if want in i and not any(b in i for b in ("guard", "whisper", "tts", "embed", "ocr", "moderation"))])
        if hits:
            return hits[-1]
    raise AIUnavailable(f"{p}: no suitable model among {ids[:15]}")


def _extract_json(text):
    text = (text or "").strip()
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()   # some models emit reasoning tags
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1).strip()
    start = min([i for i in (text.find("{"), text.find("[")) if i >= 0], default=0)
    end = max(text.rfind("}"), text.rfind("]"))
    return json.loads(text[start:end + 1] if end > start else text[start:])


def _call(p, prompt, temperature, max_tokens):
    model = _resolved.get(p) or PROVIDERS[p]["model"]()
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": "You are a careful news-desk assistant. Always answer with valid JSON only."},
            {"role": "user", "content": prompt},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "response_format": {"type": "json_object"},
    }
    if p == "openrouter":
        body.pop("response_format")   # many free OpenRouter models return an empty reply in JSON mode
    last = ""
    for attempt in range(3):
        try:
            r = requests.post(f"{PROVIDERS[p]['base']}/chat/completions", headers=_headers(p), json=body, timeout=180)
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
            last = f"network: {e}"
            time.sleep(10)
            continue
        if r.status_code == 400 and "response_format" in body and (
                "response_format" in r.text or "json_validate_failed" in r.text):
            # strict JSON mode rejected the reply (long Hindi text): retry without it, the prompt still asks for JSON
            body.pop("response_format")          # some free models don't support JSON mode; the prompt still asks for JSON
            continue
        if r.status_code == 404 or (r.status_code == 400 and "model" in r.text.lower() and p not in _resolved):
            _resolved[p] = _pick_model(p)
            body["model"] = _resolved[p]
            print(f"  ! {p}: model '{model}' unavailable, using '{_resolved[p]}'")
            continue
        if r.status_code == 429 and "too large" in r.text.lower():
            # waiting never helps here: the request is bigger than the model's whole allowance for a minute
            m = re.search(r"Limit:?\s*(\d+)", r.text)
            limit = int(m.group(1)) if m else 0
            if "output tokens" in r.text and body["max_tokens"] > 700 and attempt < 2:
                room = int(limit * 0.95) if 300 < limit < body["max_tokens"] else body["max_tokens"] // 2
                print(f"  ! {p}: answer limited to {room} tokens (allowance {limit or 'unknown'})")
                body["max_tokens"] = room
                continue
            e = TooLarge(f"{p}: too large for one minute's allowance: {r.text[:300]}")
            e.per_minute = True
            raise e
        if r.status_code in (429, 500, 502, 503, 529):
            last = f"HTTP {r.status_code}: {r.text[:160]}"
            wait = float(r.headers.get("retry-after", 0) or 0) or 15 * (attempt + 1)
            if wait > 120 or "per day" in r.text.lower():   # daily limit reached: switch key / backup AI
                if p.startswith("groq"):
                    raise KeyProblem(f"{p}: daily limit reached for this key")
                raise AIUnavailable(f"{p}: rate limit, retry after {int(wait)}s")
            time.sleep(min(wait, 60))
            continue
        if r.status_code == 413 or "too large" in r.text.lower() or "tokens_limit_reached" in r.text:
            raise TooLarge(f"{p}: prompt too large for free limits")
        if r.status_code in (401, 403) and p.startswith("groq"):
            raise KeyProblem(f"{p}: key rejected (HTTP {r.status_code})")
        if r.status_code >= 400:
            raise AIUnavailable(f"{p}: HTTP {r.status_code}: {r.text[:300]}")
        try:
            msg = r.json()["choices"][0]["message"]
            # "thinking" models sometimes leave content empty and put the answer in a reasoning field
            text = msg.get("content") or msg.get("reasoning") or msg.get("reasoning_content") or ""
            if not text.strip():
                raise json.JSONDecodeError("empty reply", "", 0)
            return _extract_json(text)
        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as e:
            last = f"bad JSON: {e} | HTTP {r.status_code} {r.headers.get('content-type','')} | {r.text[:300]!r}"
            body["temperature"] = 0.1
            continue
    raise AIUnavailable(f"{p}: {last}")


# ---- Groq key rotation -------------------------------------------------
_pool = {"keys": [], "i": 0, "dead": set()}


def use_groq_keys(keys):
    """keys: [(label, key), ...] in the order to try them this run."""
    _pool.update(keys=list(keys), i=0, dead=set())
    if keys:
        config.GROQ_API_KEY = keys[0][1]
        print(f"Groq key this run: {keys[0][0]}")


def _next_groq_key():
    """Mark the current key as used up and switch to the next one. False if none left."""
    keys = _pool["keys"]
    if not keys:
        return False
    _pool["dead"].add(_pool["i"])
    for j in range(len(keys)):
        if j not in _pool["dead"]:
            _pool["i"] = j
            config.GROQ_API_KEY = keys[j][1]
            print(f"  ! switching to Groq key: {keys[j][0]}")
            return True
    return False


def as_dict(x):
    """Some models wrap the JSON object in a list: return the object, or {} if there is none."""
    if isinstance(x, list):
        x = next((a for a in x if isinstance(a, dict)), None)
    return x if isinstance(x, dict) else {}


def ask(prompt, providers=("groq", "groq_alt"), temperature=0.4, max_tokens=4000):
    """Try providers in order. Returns (result_dict, provider_used)."""
    errors, big = [], None
    for p in providers:
        while True:
            if not PROVIDERS[p]["key"]():
                errors.append(f"{p}: no API key")
                break
            try:
                return _call(p, prompt, temperature, max_tokens), p
            except KeyProblem as e:
                print(f"  ! {e}")
                if _next_groq_key():
                    continue                     # same step, next friend's key
                errors.append(str(e))
                break
            except AIUnavailable as e:
                if isinstance(e, TooLarge):
                    if not e.per_minute:
                        raise
                    big = e
                print(f"  ! {e}")
                errors.append(str(e))
                break
    if big:
        raise TooLarge(" | ".join(errors))
    raise AIUnavailable(" | ".join(errors))
