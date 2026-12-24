import json
import logging
import re
from typing import Any

from groq_client import (
    EDITOR_MODEL_ID,
    EDITOR_REASONING_EFFORT,
    EDITOR_TIMEOUT_SECONDS,
    generate_text,
)

logger = logging.getLogger(__name__)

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

CONTENT_TYPES = [
    "news_report",
    "breaking_news",
    "analysis",
    "opinion",
    "press_release",
    "sports_result",
    "job_listing",
    "market_price",
    "advertisement",
    "promotion",
    "channel_notice",
    "greeting",
    "link_only",
    "other",
]

SYSTEM_INSTRUCTION = """You are a senior news editor for an Ethiopian news aggregator.

Review the scraped Telegram news post below and do a LIGHT editorial pass:
1. Fix spacing, line breaks, punctuation, repeated words, and obvious typos.
2. You may remove channel promos/mentions/boilerplate only when clearly not part of the news.
3. Preserve ALL facts, names, numbers, dates, places, quotes, and meaning. Do NOT invent, infer, or add facts.
4. Keep the ORIGINAL language. If the post is Amharic, editedText must stay Amharic. If English, stay English.
5. Classify the post using the fields below.

Content types: news_report, breaking_news, analysis, opinion, press_release, sports_result,
job_listing, market_price, advertisement, promotion, channel_notice, greeting, link_only, other.

This aggregator is for an ETHIOPIAN audience. The most important question is whether the post
involves Ethiopia in any way. Score that separately from general news quality.

Ethiopia relevance:
- "direct": explicitly about Ethiopia, Ethiopians, the Ethiopian government, regions/cities,
  Addis Ababa, the diaspora, Ethiopian athletes, businesses, institutions, or events.
- "indirect": a clear link to Ethiopia or Ethiopians (Horn of Africa, Eritrea/Sudan/Somalia/Djibouti,
  the Nile, African Union, Ethiopian diaspora communities, Ethiopian-linked organizations).
- "none": no meaningful Ethiopia connection.

Scoring (0-100):
- ethiopiaRelevanceScore: strength of the Ethiopia connection (0 = none, 100 = directly about Ethiopia).
- importanceForEthiopians: how important or interesting this is for Ethiopians to see.
  A direct Ethiopia story with major impact scores high. A non-Ethiopia story scores high only
  if it is genuinely exceptional and globally significant enough that Ethiopians should know.
- newsworthiness: general quality independent of Ethiopia relevance:
  - 30 public impact/importance
  - 25 timeliness
  - 20 factual detail (who/what/when/numbers)
  - 15 editorial completeness/readability
  - 10 clarity of the news hook

Return ONLY a valid JSON object (no markdown, no explanation) with exactly these fields:
{
  "editedText": "the cleaned article text",
  "language": "En" or "Amh",
  "contentType": one of the content types above,
  "category": one of ["Politics", "Business", "Sports", "Healthcare", "Entertainment", "International", "Neutral", "Technology", "Religion", "Geopolitics", "Military", "Regional", "Jobs", "Collage", "Lifestyle"],
  "importance": 1 or 2 or 3 (1=minor, 2=normal, 3=major),
  "isBreaking": true or false,
  "isNews": true or false,
  "ethiopiaRelevance": "direct" or "indirect" or "none",
  "ethiopiaRelevanceScore": integer 0-100,
  "importanceForEthiopians": integer 0-100,
  "newsworthiness": integer 0-100,
  "confidence": number 0.0-1.0,
  "sensitive": true or false,
  "incompleteText": true or false,
  "requiresReview": true or false,
  "factsChanged": true or false,
  "reasons": ["short reason", "..."],
  "editSummary": "short description of edits made"
}"""


class EditorError(RuntimeError):
    pass


def _extract_json(raw: str) -> dict[str, Any]:
    text = (raw or "").strip()
    if not text:
        raise EditorError("Editor model returned empty response")

    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise EditorError("Editor model did not return JSON")
        try:
            parsed = json.loads(text[start : end + 1])
        except json.JSONDecodeError as exc:
            raise EditorError(f"Editor model returned invalid JSON: {exc}") from exc

    if not isinstance(parsed, dict):
        raise EditorError("Editor model returned non-object JSON")
    return parsed


def _as_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "yes", "1"}:
            return True
        if lowered in {"false", "no", "0"}:
            return False
    if isinstance(value, (int, float)):
        return bool(value)
    return default


def _as_int(value: Any, default: int = 0, minimum: int | None = None, maximum: int | None = None) -> int:
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        number = default
    if minimum is not None:
        number = max(minimum, number)
    if maximum is not None:
        number = min(maximum, number)
    return number


def _as_float(value: Any, default: float = 0.0, minimum: float | None = None, maximum: float | None = None) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = default
    if number > 1.0 and number <= 100.0:
        number = number / 100.0
    if minimum is not None:
        number = max(minimum, number)
    if maximum is not None:
        number = min(maximum, number)
    return number


def _normalize_language(value: Any, fallback: str = "Amh") -> str:
    lowered = str(value or "").strip().lower()
    if lowered in {"en", "eng", "english"}:
        return "En"
    if lowered in {"am", "amh", "amharic", "አማርኛ"}:
        return "Amh"
    return fallback if fallback in {"En", "Amh"} else "Amh"


def _detect_language_simple(text: str) -> str:
    eth_count = sum(1 for ch in text if "\u1200" <= ch <= "\u137F")
    latin_count = sum(1 for ch in text if ("A" <= ch <= "Z") or ("a" <= ch <= "z"))
    if eth_count > 0 and eth_count >= latin_count:
        return "Amh"
    return "En"


def _normalize_result(raw: dict[str, Any], original_text: str, language_hint: str = "") -> dict[str, Any]:
    edited = str(raw.get("editedText") or "").strip()
    if not edited:
        raise EditorError("Editor response missing editedText")

    language = _normalize_language(
        raw.get("language"),
        fallback=(language_hint if language_hint in {"En", "Amh"} else _detect_language_simple(edited)),
    )

    content_type = str(raw.get("contentType") or "other").strip().lower()
    if content_type not in CONTENT_TYPES:
        content_type = "other"

    category = str(raw.get("category") or "Neutral").strip()
    if category not in VALID_CATEGORIES:
        category = "Neutral"

    ethiopia_relevance = str(raw.get("ethiopiaRelevance") or "").strip().lower()
    if ethiopia_relevance not in {"direct", "indirect", "none"}:
        ethiopia_relevance = ""

    reasons = raw.get("reasons")
    if isinstance(reasons, list):
        reasons = [str(item).strip() for item in reasons if str(item).strip()]
    elif isinstance(reasons, str) and reasons.strip():
        reasons = [reasons.strip()]
    else:
        reasons = []

    return {
        "editedText": edited,
        "language": language,
        "contentType": content_type,
        "category": category,
        "importance": _as_int(raw.get("importance"), default=2, minimum=1, maximum=3),
        "isBreaking": _as_bool(raw.get("isBreaking"), False),
        "isNews": _as_bool(raw.get("isNews"), content_type in {"news_report", "breaking_news", "analysis", "sports_result"}),
        "ethiopiaRelevance": ethiopia_relevance,
        "ethiopiaRelevanceScore": _as_int(raw.get("ethiopiaRelevanceScore"), default=0, minimum=0, maximum=100),
        "importanceForEthiopians": _as_int(raw.get("importanceForEthiopians"), default=0, minimum=0, maximum=100),
        "newsworthiness": _as_int(raw.get("newsworthiness"), default=0, minimum=0, maximum=100),
        "confidence": _as_float(raw.get("confidence"), default=0.0, minimum=0.0, maximum=1.0),
        "sensitive": _as_bool(raw.get("sensitive"), False),
        "incompleteText": _as_bool(raw.get("incompleteText"), False),
        "requiresReview": _as_bool(raw.get("requiresReview"), False),
        "factsChanged": _as_bool(raw.get("factsChanged"), False),
        "reasons": reasons,
        "editSummary": str(raw.get("editSummary") or "").strip(),
        "editorError": None,
    }


def analyze_and_edit(content: str, language_hint: str = "") -> dict[str, Any]:
    text = (content or "").strip()
    if not text:
        raise EditorError("Cannot edit empty content")

    prompt = f"Language hint: {language_hint or 'unknown'}\n\nText to review:\n{text}"
    try:
        raw = generate_text(
            SYSTEM_INSTRUCTION,
            prompt,
            response_format={"type": "json_object"},
            temperature=0.1,
            reasoning_effort=EDITOR_REASONING_EFFORT,
            timeout=EDITOR_TIMEOUT_SECONDS,
            model=EDITOR_MODEL_ID,
        )
    except Exception as exc:
        raise EditorError(str(exc)) from exc

    parsed = _extract_json(raw)
    return _normalize_result(parsed, text, language_hint)


def fallback_result(content: str, language_hint: str = "", error: Exception | None = None) -> dict[str, Any]:
    text = (content or "").strip()
    return {
        "editedText": text,
        "language": _normalize_language(language_hint, fallback=_detect_language_simple(text)),
        "contentType": "other",
        "category": "Neutral",
        "importance": 2,
        "isBreaking": False,
        "isNews": False,
        "ethiopiaRelevance": "",
        "ethiopiaRelevanceScore": 0,
        "importanceForEthiopians": 0,
        "newsworthiness": 0,
        "confidence": 0.0,
        "sensitive": False,
        "incompleteText": False,
        "requiresReview": True,
        "factsChanged": False,
        "reasons": ["editor_unavailable"],
        "editSummary": "",
        "editorError": str(error) if error else "Editor unavailable",
    }
