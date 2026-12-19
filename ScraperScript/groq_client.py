from groq import Groq, APIConnectionError, APITimeoutError, RateLimitError
import json
import logging
import os
import re
import time
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

_client = None
MODEL_ID = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
MAX_ATTEMPTS = 2
REQUEST_TIMEOUT_SECONDS = 30.0
RETRYABLE_STATUS_CODES = {408, 500, 502, 503, 504}

VALID_CATEGORIES = [
    "Politics",
    "Business",
    "Sports",
    "Healthcare",
    "Entertainment",
    "International",
    "Neutral",
    "Technology",
    "Religion",
    "Geopolitics",
    "Military",
    "Regional",
    "Jobs",
    "Collage",
    "Lifestyle",
]


def get_client():
    global _client
    if _client is None:
        api_key = os.getenv("GROQ_API_KEY")
        if not api_key:
            raise EnvironmentError("Missing GROQ_API_KEY environment variable")
        # Disable SDK-level retries so retry policy is controlled in one place.
        _client = Groq(
            api_key=api_key,
            max_retries=0,
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
    return _client


def reset_client():
    global _client
    _client = None


def _safe_text(value):
    return value.strip() if isinstance(value, str) else ""


def _status_code(exc) -> int | None:
    status = getattr(exc, "status_code", None)
    if isinstance(status, int):
        return status
    response = getattr(exc, "response", None)
    code = getattr(response, "status_code", None)
    if isinstance(code, int):
        return code
    return None


def _is_rate_limit(exc) -> bool:
    message = str(exc).lower()
    return (
        _status_code(exc) == 429
        or isinstance(exc, RateLimitError)
        or "rate limit" in message
        or "rate_limit" in message
        or "too many requests" in message
        or "quota" in message
    )


def _is_retryable(exc) -> bool:
    if _is_rate_limit(exc):
        return False
    status = _status_code(exc)
    if status in RETRYABLE_STATUS_CODES:
        return True
    if isinstance(exc, (APIConnectionError, APITimeoutError)):
        return True
    message = str(exc).lower()
    return any(
        marker in message
        for marker in (
            "timeout",
            "timed out",
            "temporarily unavailable",
            "service unavailable",
            "connection reset",
            "connection error",
        )
    )


def _generate_text(
    system_instruction: str,
    user_text: str,
    *,
    response_format: dict | None = None,
    temperature: float = 0.2,
) -> str:
    last_error = None

    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            kwargs = {
                "model": MODEL_ID,
                "messages": [
                    {"role": "system", "content": system_instruction},
                    {"role": "user", "content": user_text},
                ],
                "temperature": temperature,
            }
            if response_format is not None:
                kwargs["response_format"] = response_format

            completion = get_client().chat.completions.create(**kwargs)
            choices = getattr(completion, "choices", None) or []
            content = (
                _safe_text(getattr(choices[0].message, "content", None))
                if choices
                else ""
            )
            if content:
                return content
            last_error = RuntimeError("Groq returned an empty response")
        except Exception as exc:
            last_error = exc
            if _is_rate_limit(exc):
                logger.warning("Groq rate limit/quota reached: %s", exc)
                raise
            if not _is_retryable(exc) or attempt == MAX_ATTEMPTS:
                raise

            delay = 1.0 * attempt
            logger.warning(
                "Groq request retryable failure (attempt %s/%s, status=%s); retrying in %.2fs: %s",
                attempt,
                MAX_ATTEMPTS,
                _status_code(exc) or "unknown",
                delay,
                exc,
            )
            time.sleep(delay)
            continue

        if attempt < MAX_ATTEMPTS:
            time.sleep(1.0 * attempt)

    raise last_error if last_error is not None else RuntimeError("Groq request failed")


def summarization(txt: str) -> str:
    text = (txt or "").strip()
    if not text:
        return ""

    system_instruction = (
        "You are an ultra-concise news editor. Your ONLY job is to write a punchy headline "
        "based on the text. Your output must be an absolute maximum of 10 words. "
        "Fewer words (5-8 words) is preferred. Do not use punctuation, quotes, or pre-text."
    )
    prompt = f'Text to summarize:\n"""\n{text}\n"""'

    headline = _generate_text(system_instruction, prompt, temperature=0.2)
    headline = headline.replace('"', "").strip()
    words = headline.split()
    if not words:
        raise RuntimeError("Groq returned an empty summary")
    if len(words) > 10:
        logger.info("Groq summary exceeded 10 words (%s); truncating", len(words))
    return " ".join(words[:10])


def classify_post(text: str) -> dict:
    text = (text or "").strip()
    if not text:
        return {"category": "Neutral", "importance": 2, "isBreaking": False}

    system_instruction = """You are a news classification assistant. Given a news article, return ONLY a valid JSON object with exactly these fields:
{
  "category": one of ["Politics", "Business", "Sports", "Healthcare", "Entertainment", "International", "Neutral", "Technology", "Religion", "Geopolitics", "Military", "Regional", "Jobs", "Collage", "Lifestyle"],
  "importance": one of [1, 2, 3] where 1=minor, 2=normal, 3=major story,
  "isBreaking": true or false
}
Return nothing else. No explanation, no markdown, just the JSON object."""

    raw = _generate_text(
        system_instruction,
        text,
        response_format={"type": "json_object"},
        temperature=0.1,
    )

    cleaned = raw.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)

    try:
        result = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Groq returned invalid classification JSON: {exc}") from exc
    if not isinstance(result, dict):
        raise RuntimeError("Groq returned a non-object classification payload")

    category = result.get("category")
    importance = result.get("importance")
    is_breaking = result.get("isBreaking")

    return {
        "category": category if category in VALID_CATEGORIES else "Neutral",
        "importance": importance if importance in (1, 2, 3) else 2,
        "isBreaking": is_breaking if isinstance(is_breaking, bool) else False,
    }
