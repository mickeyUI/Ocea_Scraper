from firebase_client import save_post
from translator import (
    translate_to_english,
    translate_to_amharic,
)
from groq_client import (
    VALID_CATEGORIES,
    classify_post,
    summarization,
)

import logging
import time
from datetime import datetime, timezone

from supabase import create_client
import os
import random

_supabase_client = None
logger = logging.getLogger(__name__)


def get_supabase_client():
    global _supabase_client
    if _supabase_client is None:
        url = os.getenv("SUPABASE_URL")
        key = os.getenv("SUPABASE_KEY")
        if not url or not key:
            raise EnvironmentError("Missing SUPABASE_URL or SUPABASE_KEY environment variable")
        _supabase_client = create_client(url, key)
    return _supabase_client


def UploadToSupabase(filepath):
    if not filepath:
        return ""
    if not os.path.exists(filepath):
        print(f"Image file not found for upload: {filepath}")
        return ""

    file_name = os.path.basename(filepath)
    try:
        with open(filepath, "rb") as f:
            get_supabase_client().storage.from_("ETNewsImages").upload(
                file=f,
                path=f"IMG/{file_name}",
                file_options={"upsert": "true"},
            )
        public_url = get_supabase_client().storage.from_("ETNewsImages").get_public_url(
            f"IMG/{file_name}"
        )
        return public_url or ""
    except Exception as e:
        print(f"Supabase upload error: {e}")
        return ""


def timed_stage(stage: str, article_id, func, *args):
    started = time.perf_counter()
    try:
        result = func(*args)
        logger.info(
            "article=%s stage=%s duration=%.3fs status=ok",
            article_id,
            stage,
            time.perf_counter() - started,
        )
        return result
    except Exception:
        logger.exception(
            "article=%s stage=%s duration=%.3fs status=crash",
            article_id,
            stage,
            time.perf_counter() - started,
        )
        raise


def Process(prePost):
    article_id = getattr(prePost, "id", "unknown")
    source = getattr(prePost, "source", "")
    started = time.perf_counter()
    logger.info("article=%s source=%s processing_start", article_id, source)

    content = (getattr(prePost, "content", "") or "").strip()
    if not content:
        logger.warning("article=%s source=%s processing_crash reason=empty_content", article_id, source)
        return False

    try:
        supaUrl = ""
        image_path = getattr(prePost, "image", None)
        if image_path:
            supaUrl = timed_stage(
                "image_upload", article_id, UploadToSupabase, image_path
            )

        language = (getattr(prePost, "language", "") or "").strip()
        provided_title = str(getattr(prePost, "title", "") or "").strip()
        if provided_title:
            summrization_text = provided_title
        else:
            summrization_text = timed_stage(
                "summarization", article_id, summarization, content
            )

        if language == "Amh":
            text_am = content
            text_en = timed_stage(
                "translate_to_english", article_id, translate_to_english, content
            )
        elif language == "En":
            text_en = content
            text_am = timed_stage(
                "translate_to_amharic", article_id, translate_to_amharic, content
            )
        else:
            text_en = timed_stage(
                "translate_to_english", article_id, translate_to_english, content
            )
            text_am = timed_stage(
                "translate_to_amharic", article_id, translate_to_amharic, content
            )
            if text_en == content and text_am != content:
                language = "En"
            elif text_am == content and text_en != content:
                language = "Amh"
            else:
                language = "Amh"

        editor_category = getattr(prePost, "editorCategory", None)
        editor_importance = getattr(prePost, "editorImportance", None)
        editor_is_breaking = getattr(prePost, "editorIsBreaking", None)
        if editor_category in VALID_CATEGORIES:
            classifications = {
                "category": editor_category,
                "importance": editor_importance if editor_importance in (1, 2, 3) else 2,
                "isBreaking": bool(editor_is_breaking),
            }
        else:
            classifications = timed_stage(
                "classification",
                article_id,
                classify_post,
                text_en or text_am or content,
            ) or {
                "category": "Neutral",
                "importance": 2,
                "isBreaking": False,
            }

        source_key = f"{source}:{article_id}" if source and article_id != "unknown" else ""
        post_data = {
            "summarizedText": summrization_text,
            "headerImage": supaUrl,
            "originalText": content,
            "originalLanguage": language,
            "textAm": text_am,
            "textEn": text_en,
            "category": classifications.get("category", "Neutral"),
            "importance": classifications.get("importance", 2),
            "isBreaking": bool(classifications.get("isBreaking", False)),
            "channelSource": source,
            "sourceKey": source_key,
            "postedAt": datetime.now(timezone.utc).isoformat(),
            "scrapedAt": getattr(prePost, "scrapedAt", ""),
            "views": random.randint(20, 40),
            "read": random.randint(2, 15),
            "published": True,
        }

        timed_stage("firebase_save", article_id, save_post, post_data)
        logger.info(
            "article=%s source=%s processing_complete duration=%.3fs",
            article_id,
            source,
            time.perf_counter() - started,
        )

        if image_path and os.path.exists(image_path):
            os.remove(image_path)
        return True
    except Exception:
        logger.exception(
            "article=%s source=%s processing_crash duration=%.3fs",
            article_id,
            source,
            time.perf_counter() - started,
        )
        return False
