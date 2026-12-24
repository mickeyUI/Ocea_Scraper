import hashlib
import os
import re
import unicodedata
from typing import Any

import yaml

DEFAULT_POLICY_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "policy.yaml")

DEFAULT_POLICY: dict[str, Any] = {
    "version": 1,
    "mode": "review",
    "prefilters": {
        "min_chars": 60,
        "max_chars": 8000,
        "drop_if_only_links": True,
        "drop_if_only_emoji": True,
        "duplicate_window_hours": 48,
        "drop_patterns": [],
    },
    "blocked_content_types": [
        "advertisement",
        "promotion",
        "channel_notice",
        "greeting",
        "link_only",
    ],
    "always_review_content_types": ["job_listing", "market_price"],
    "scoring": {
        "ethiopia_relevance": {
            # Non-Ethiopia posts are dropped unless they are exceptional.
            "allow_exceptional_non_ethiopia": True,
            "exceptional_non_ethiopia": {
                "min_importance_for_ethiopians": 85,
                "min_newsworthiness": 70,
            },
        },
    },
    "thresholds": {
        "auto_publish": {
            "min_newsworthiness": 65,
            "min_importance_for_ethiopians": 65,
            "min_confidence": 0.75,
            "require_is_news": True,
        },
        "review": {
            "min_newsworthiness": 45,
            "min_importance_for_ethiopians": 45,
        },
        "drop_below_newsworthiness": 45,
        "drop_below_importance_for_ethiopians": 35,
    },
    "review_rules": {
        "sensitive": False,
        "requires_review_flag": True,
        "facts_changed": True,
        "incomplete_text": True,
    },
    "fallback": {"on_gemini_error": "review"},
    "limits": {
        "max_items_per_cycle": 10,
        "max_auto_publishes_per_cycle": 5,
        "retry_failed_process_after_seconds": 300,
        "max_editor_attempts": 3,
        "editor_retry_backoff_seconds": 3600,
    },
    "worker": {"interval_seconds": 600},
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = dict(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def load_policy(path: str | None = None) -> dict[str, Any]:
    policy_path = path or os.getenv("SCRAPER_POLICY_PATH") or DEFAULT_POLICY_PATH
    if not os.path.exists(policy_path):
        return dict(DEFAULT_POLICY)

    with open(policy_path, "r", encoding="utf-8") as f:
        loaded = yaml.safe_load(f) or {}
    if not isinstance(loaded, dict):
        raise ValueError(f"Policy file must contain a YAML mapping: {policy_path}")
    return _deep_merge(DEFAULT_POLICY, loaded)


def policy_mode(policy: dict[str, Any]) -> str:
    mode = str(policy.get("mode") or "review").strip().lower()
    return mode if mode in {"review", "auto"} else "review"


_URL_RE = re.compile(r"https?://\S+|www\.\S+|t\.me/\S+", flags=re.IGNORECASE)


def _strip_urls(text: str) -> str:
    return re.sub(r"\s+", " ", _URL_RE.sub(" ", text or "")).strip()


def prefilter(content: str, policy: dict[str, Any]) -> list[str]:
    """Return reasons to drop/flag before spending an LLM call. Empty list = pass."""
    text = (content or "").strip()
    pre = policy.get("prefilters", {}) or {}
    reasons: list[str] = []

    if not text:
        return ["prefilter:empty"]

    min_chars = int(pre.get("min_chars", 60) or 0)
    max_chars = int(pre.get("max_chars", 8000) or 0)
    if min_chars and len(text) < min_chars:
        reasons.append(f"prefilter:too_short({len(text)}<{min_chars})")
    if max_chars and len(text) > max_chars:
        reasons.append(f"prefilter:too_long({len(text)}>{max_chars})")

    stripped = _strip_urls(text)
    if pre.get("drop_if_only_links", True) and not stripped:
        reasons.append("prefilter:link_only")

    has_text_chars = bool(re.search(r"[A-Za-z0-9\u1200-\u137F]", stripped))
    if pre.get("drop_if_only_emoji", True) and not has_text_chars and stripped:
        reasons.append("prefilter:no_text")

    for pattern in pre.get("drop_patterns", []) or []:
        pattern_str = str(pattern).strip()
        if not pattern_str:
            continue
        if re.search(rf"(?<!\w){re.escape(pattern_str)}(?!\w)", text, flags=re.IGNORECASE):
            reasons.append(f"prefilter:pattern:{pattern_str}")

    return reasons


def normalize_for_fingerprint(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "").lower()
    text = _URL_RE.sub(" ", text)
    # Keep letters/numbers including Ethiopic; collapse whitespace/punctuation.
    text = re.sub(r"[^\w\u1200-\u137F]+", " ", text, flags=re.UNICODE)
    return re.sub(r"\s+", " ", text).strip()


def fingerprint(text: str) -> str:
    normalized = normalize_for_fingerprint(text)
    if not normalized:
        return ""
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:24]


def text_preview(text: str, limit: int = 240) -> str:
    cleaned = re.sub(r"\s+", " ", text or "").strip()
    return cleaned[:limit] + ("..." if len(cleaned) > limit else "")


def decide(
    policy: dict[str, Any],
    editor_result: dict[str, Any],
    *,
    prefilter_reasons: list[str] | None = None,
    duplicate: bool = False,
) -> dict[str, Any]:
    reasons: list[str] = list(prefilter_reasons or [])

    if prefilter_reasons:
        reasons.append("dropped_by_prefilter")
        return {"decision": "drop", "reasons": reasons}

    if duplicate:
        reasons.append("duplicate_recent")
        return {"decision": "drop", "reasons": reasons}

    if editor_result.get("editorError"):
        fallback_decision = str(
            (policy.get("fallback") or {}).get("on_gemini_error", "review")
        ).strip().lower()
        if fallback_decision not in {"publish", "review", "drop"}:
            fallback_decision = "review"
        reasons.append("editor_error")
        reasons.append(f"fallback:{fallback_decision}")
        return {"decision": fallback_decision, "reasons": reasons}

    content_type = str(editor_result.get("contentType") or "other").strip().lower()
    blocked = {str(item).strip().lower() for item in policy.get("blocked_content_types", []) or []}
    always_review = {
        str(item).strip().lower() for item in policy.get("always_review_content_types", []) or []
    }

    if content_type in blocked:
        reasons.append(f"blocked_content_type:{content_type}")
        return {"decision": "drop", "reasons": reasons}

    if content_type in always_review:
        reasons.append(f"always_review_content_type:{content_type}")
        return {"decision": "review", "reasons": reasons}

    thresholds = policy.get("thresholds", {}) or {}
    auto_cfg = thresholds.get("auto_publish", {}) or {}
    review_cfg = thresholds.get("review", {}) or {}
    review_rules = policy.get("review_rules", {}) or {}
    scoring = policy.get("scoring", {}) or {}
    eth_cfg = scoring.get("ethiopia_relevance", {}) or {}
    exc_cfg = eth_cfg.get("exceptional_non_ethiopia", {}) or {}

    score = int(editor_result.get("newsworthiness") or 0)
    confidence = float(editor_result.get("confidence") or 0.0)
    is_news = bool(editor_result.get("isNews"))
    requires_review = bool(editor_result.get("requiresReview"))
    sensitive = bool(editor_result.get("sensitive"))
    facts_changed = bool(editor_result.get("factsChanged"))
    incomplete_text = bool(editor_result.get("incompleteText"))

    eth_rel = str(editor_result.get("ethiopiaRelevance") or "").strip().lower()
    if eth_rel not in {"direct", "indirect", "none"}:
        eth_rel = ""  # legacy result without Ethiopia fields

    has_eth_importance = editor_result.get("importanceForEthiopians") is not None and bool(eth_rel)
    eth_importance = (
        int(editor_result.get("importanceForEthiopians") or 0)
        if has_eth_importance
        else score
    )
    eth_relevance_score = int(editor_result.get("ethiopiaRelevanceScore") or 0)

    drop_below = int(thresholds.get("drop_below_newsworthiness", 45) or 0)
    drop_below_eth = int(thresholds.get("drop_below_importance_for_ethiopians", 35) or 0)
    review_min = int(review_cfg.get("min_newsworthiness", 45) or 0)
    review_min_eth = int(review_cfg.get("min_importance_for_ethiopians", review_min) or 0)
    auto_min_score = int(auto_cfg.get("min_newsworthiness", 65) or 0)
    auto_min_eth = int(auto_cfg.get("min_importance_for_ethiopians", auto_min_score) or 0)
    auto_min_conf = float(auto_cfg.get("min_confidence", 0.75) or 0.0)
    require_is_news = bool(auto_cfg.get("require_is_news", True))

    if score < drop_below:
        reasons.append(f"low_newsworthiness({score}<{drop_below})")
        return {"decision": "drop", "reasons": reasons}

    if has_eth_importance and eth_importance < drop_below_eth:
        reasons.append(
            f"low_importance_for_ethiopians({eth_importance}<{drop_below_eth})"
        )
        return {"decision": "drop", "reasons": reasons}

    non_ethiopia = eth_rel == "none"
    exceptional_non_ethiopia = False
    exceptional_min_eth = int(exc_cfg.get("min_importance_for_ethiopians", 85) or 0)
    exceptional_min_score = int(exc_cfg.get("min_newsworthiness", 70) or 0)
    if non_ethiopia and eth_cfg.get("allow_exceptional_non_ethiopia", True):
        if eth_importance >= exceptional_min_eth and score >= exceptional_min_score:
            exceptional_non_ethiopia = True

    review_flags: list[str] = []
    if requires_review and review_rules.get("requires_review_flag", True):
        review_flags.append("requires_review")
    if sensitive and review_rules.get("sensitive", False):
        review_flags.append("sensitive")
    if facts_changed and review_rules.get("facts_changed", True):
        review_flags.append("facts_changed")
    if incomplete_text and review_rules.get("incomplete_text", True):
        review_flags.append("incomplete_text")

    if require_is_news and not is_news:
        review_flags.append("not_is_news")
    if confidence < auto_min_conf:
        review_flags.append(f"low_confidence({confidence:.2f}<{auto_min_conf:.2f})")

    if non_ethiopia and not exceptional_non_ethiopia:
        review_flags.append(
            f"non_ethiopia_not_exceptional(importance={eth_importance}<{exceptional_min_eth}"
            f",score={score}<{exceptional_min_score})"
        )

    if non_ethiopia and exceptional_non_ethiopia:
        publish_score_needed = exceptional_min_score
        publish_importance_needed = exceptional_min_eth
    else:
        publish_score_needed = auto_min_score
        publish_importance_needed = auto_min_eth

    if (
        score >= publish_score_needed
        and (not has_eth_importance or eth_importance >= publish_importance_needed)
        and not review_flags
    ):
        if exceptional_non_ethiopia:
            reasons.append(
                f"exceptional_non_ethiopia(importance={eth_importance},score={score})"
            )
        reasons.append(
            f"auto_publish(score={score},importance={eth_importance},"
            f"ethiopia={eth_rel or 'legacy'},confidence={confidence:.2f})"
        )
        return {"decision": "publish", "reasons": reasons}

    if score >= review_min and (not has_eth_importance or eth_importance >= review_min_eth):
        reasons.extend(review_flags)
        if eth_rel and eth_rel != "none":
            reasons.append(
                f"ethiopia_relevance({eth_rel},relevance_score={eth_relevance_score})"
            )
        if score < publish_score_needed:
            reasons.append(f"below_auto_threshold({score}<{publish_score_needed})")
        if has_eth_importance and eth_importance < publish_importance_needed:
            reasons.append(
                f"below_auto_importance({eth_importance}<{publish_importance_needed})"
            )
        reasons.append(
            f"review(score={score},importance={eth_importance},confidence={confidence:.2f})"
        )
        return {"decision": "review", "reasons": reasons}

    reasons.append(
        f"below_review_threshold(score={score}<{review_min},"
        f"importance={eth_importance}<{review_min_eth})"
    )
    return {"decision": "drop", "reasons": reasons}
