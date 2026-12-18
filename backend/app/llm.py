"""Generation client for any OpenAI-compatible chat API, with timeouts, bounded retries and streaming.
Used ONLY for generation (answers, quizzes, notes) - retrieval and embeddings are fully local."""
import json
import logging
import re
import time

import requests

from .config import settings
from .errors import AppError

log = logging.getLogger("studygen.llm")


class LLMError(AppError):
    pass


def is_configured() -> bool:
    return bool(settings.LLM_API_KEY and settings.LLM_BASE_URL and settings.LLM_MODEL)


def _require():
    if not is_configured():
        raise LLMError(503, "The AI model is not configured. Add LLM_API_KEY to backend/.env and restart the backend.", "not_configured")


def _headers():
    return {"Authorization": f"Bearer {settings.LLM_API_KEY}", "Content-Type": "application/json"}


def _status_error(r):
    code = r.status_code
    if code in (401, 403):
        return LLMError(502, "The AI provider rejected your API key. Check LLM_API_KEY in backend/.env.", "invalid_key")
    if code == 429:
        return LLMError(429, "The AI provider is rate-limiting requests. Wait a minute and try again.", "rate_limited")
    if code >= 500:
        return LLMError(502, "The AI provider is temporarily unavailable. Please try again.", "provider_error")
    msg = ""
    try:
        msg = r.json().get("error", {}).get("message", "") or ""
    except Exception:
        pass
    err = LLMError(502, f"The AI provider rejected the request ({code}). {msg[:160]}".strip(), "provider_rejected")
    err.http_status = code
    return err


def _open(payload, stream=False):
    """POST with bounded retries (timeouts, 429, 5xx). Returns the response."""
    _require()
    url = settings.LLM_BASE_URL + "/chat/completions"
    last = None
    for attempt in range(settings.LLM_MAX_RETRIES + 1):
        retry_after = None
        try:
            r = requests.post(url, json=payload, headers=_headers(), stream=stream, timeout=(10, settings.LLM_TIMEOUT))
        except requests.Timeout:
            last = LLMError(504, "The AI provider took too long to respond. Please try again.", "timeout")
        except requests.RequestException:
            last = LLMError(502, "Could not reach the AI provider. Check your internet connection.", "network")
        else:
            if r.status_code == 200:
                return r
            err = _status_error(r)
            if err.code not in ("rate_limited", "provider_error"):
                raise err
            last = err
            try:
                retry_after = float(r.headers.get("Retry-After"))
            except (TypeError, ValueError):
                pass
        if attempt < settings.LLM_MAX_RETRIES:
            delay = min(retry_after if retry_after is not None else 2 ** attempt, 10)
            log.warning("llm retry attempt=%s code=%s delay=%s", attempt + 1, last.code, delay)
            time.sleep(delay)
    raise last


def _payload(messages, temperature, max_tokens, json_mode=False, stream=False):
    p = {"model": settings.LLM_MODEL, "messages": messages, "temperature": temperature, "max_tokens": max_tokens}
    if json_mode:
        p["response_format"] = {"type": "json_object"}
    if stream:
        p["stream"] = True
    return p


def complete(messages, json_mode=False, temperature=0.3, max_tokens=2500) -> str:
    try:
        r = _open(_payload(messages, temperature, max_tokens, json_mode))
    except LLMError as e:
        if json_mode and getattr(e, "http_status", None) == 400:  # model without JSON mode
            r = _open(_payload(messages, temperature, max_tokens))
        else:
            raise
    try:
        text = r.json()["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError, ValueError):
        raise LLMError(502, "The AI provider returned an unreadable response.", "bad_output")
    if not text or not str(text).strip():
        raise LLMError(502, "The AI provider returned an empty response.", "bad_output")
    return str(text)


def stream(messages, temperature=0.3, max_tokens=1800):
    """Generator of text deltas."""
    r = _open(_payload(messages, temperature, max_tokens, stream=True), stream=True)
    got = False
    try:
        for line in r.iter_lines(decode_unicode=True):
            if not line or not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                delta = json.loads(data)["choices"][0].get("delta", {}).get("content") or ""
            except (ValueError, KeyError, IndexError, TypeError):
                continue
            if delta:
                got = True
                yield delta
    except requests.RequestException:
        raise LLMError(502, "The connection to the AI provider was interrupted. Please retry.", "network")
    finally:
        r.close()
    if not got:
        raise LLMError(502, "The AI provider returned an empty response.", "bad_output")


def parse_json(text: str):
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.I)
    try:
        return json.loads(t)
    except ValueError:
        pass
    s, e = t.find("{"), t.rfind("}")
    if s != -1 and e > s:
        try:
            return json.loads(t[s:e + 1])
        except ValueError:
            pass
    raise LLMError(502, "The AI returned malformed output. Please try again.", "bad_output")


def complete_json(messages, temperature=0.3, max_tokens=2500):
    """Parsed dict; retries once if the model returns invalid JSON."""
    last = None
    msgs = list(messages)
    for _ in range(2):
        text = complete(msgs, json_mode=True, temperature=temperature, max_tokens=max_tokens)
        try:
            data = parse_json(text)
            if isinstance(data, dict):
                return data
        except LLMError as e:
            last = e
        msgs = list(messages) + [{"role": "user", "content": "Your previous reply was not valid JSON. Reply again with ONLY one valid JSON object."}]
    raise last or LLMError(502, "The AI returned malformed output. Please try again.", "bad_output")
