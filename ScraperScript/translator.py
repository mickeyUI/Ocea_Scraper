from google import genai
import os
import json
import time
import re
from dotenv import load_dotenv

load_dotenv()

_client = None
MODEL_ID = "gemini-4-hydrogen"


def get_client():
    global _client
    if _client is None:
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            raise EnvironmentError("Missing GEMINI_API_KEY environment variable")
        _client = genai.Client(api_key=api_key)
    return _client


def reset_client():
    global _client
    _client = None


def _safe_text(value):
    return value.strip() if isinstance(value, str) else ""


def _generate_text(system_instruction: str, user_text: str) -> str:
    max_attempts = 5
    last_error = None

    for attempt in range(max_attempts):
        try:
            interaction = get_client().interactions.create(
                model=MODEL_ID,
                system_instruction=system_instruction,
                input=user_text,
                generation_config={"thinking_level": "medium"},
            )
            return _safe_text(getattr(interaction, "output_text", None))
        except Exception as exc:
            last_error = exc
            message = str(exc).lower()
            status_code = getattr(exc, "status_code", None)
            response = getattr(exc, "response", None)
            if status_code is None and response is not None:
                status_code = getattr(response, "status_code", None)

            retryable = (
                status_code in (429, 503)
                or re.search(r"\b(429|503)\b", message)
                or "too many requests" in message
                or "resource exhausted" in message
                or "client has been closed" in message
            )
            if not retryable or attempt == max_attempts - 1:
                raise

            if "client has been closed" in message:
                reset_client()
            delay = min(30, (2 ** attempt) + (attempt * 0.25))
            print(
                f"Gemini request retryable failure "
                f"(attempt {attempt + 1}/{max_attempts}, status={status_code or 'unknown'}); "
                f"retrying in {delay:.2f}s"
            )
            time.sleep(delay)

    raise last_error


def generate_text(system_instruction: str, user_text: str) -> str:
    return _generate_text(system_instruction, user_text)


def detect_language(text: str) -> str:
    text = _safe_text(text)
    if not text:
        return "Amh"
    try:
        result = _generate_text(
            (
                "You are a language detector. The text is either English or Amharic. "
                "Reply with exactly one token: En or Amh."
            ),
            text,
        )
        return "En" if result.lower().startswith("en") else "Amh"
    except Exception as e:
        print(f"detect_language error: {e}")
        return "Amh"


def translate_to_english(amharic_text: str) -> str:
    text = _safe_text(amharic_text)
    if not text:
        return ""
    try:
        translated = _generate_text(
            (
                "You are a professional translator. Translate the following Amharic news text to English. "
                "Preserve meaning and formatting. Return only the translated text."
            ),
            text,
        )
        return translated or text
    except Exception as e:
        print(f"translating to english, error: {e}")
        return text


def translate_to_amharic(english_text: str) -> str:
    text = _safe_text(english_text)
    if not text:
        return ""
    try:
        translated = _generate_text(
            (
                "You are a professional translator. Translate the following English news text to Amharic. "
                "Preserve meaning and formatting. Return only the translated text."
            ),
            text,
        )
        return translated or text
    except Exception as e:
        print(f"translating to amharic, error: {e}")
        return text


def _default_classification():
    return {"category": "Neutral", "importance": 2, "isBreaking": False}


def classify_post(text: str) -> dict:
    # Ask Gemini to classify the post into a category and assign an importance score.
    # We ask for JSON so we can parse it reliably without regex hacks.
    text = _safe_text(text)
    if not text:
        return _default_classification()
    try:
        raw = _generate_text(
            """You are a news classification assistant. Given a news article, return ONLY a valid JSON object with exactly these fields:
{
  "category": one of ["Politics", "Business", "Sports", "Healthcare", "Entertainment", "International", "Neutral", "Technology", "Religion", "Geopolitics", "Military", "Regional", "Jobs", "Collage", "Lifestyle"],
  "importance": one of [1, 2, 3] where 1=minor, 2=normal, 3=major story,
  "isBreaking": true or false
}
Return nothing else. No explanation, no markdown, just the JSON object.""",
            text,
        )
        # Handle cases where model wraps JSON in fences
        cleaned = raw.strip()
        if cleaned.startswith("```"):
            cleaned = cleaned.strip("`")
            if cleaned.lower().startswith("json"):
                cleaned = cleaned[4:].strip()
        result = json.loads(cleaned)
        valid_categories = [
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
        if result.get("category") not in valid_categories:
            result["category"] = "Neutral"
        if result.get("importance") not in [1, 2, 3]:
            result["importance"] = 2
        if not isinstance(result.get("isBreaking"), bool):
            result["isBreaking"] = False
        return result
    except json.JSONDecodeError as e:
        print(f"classifying, invalid JSON: {e}")
        return _default_classification()
    except Exception as e:
        print(f"classifying, error: {e}")
        return _default_classification()
