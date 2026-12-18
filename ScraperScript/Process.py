from firebase_client import save_post
from translator import (
    translate_to_english,
    translate_to_amharic,
    classify_post,
    generate_text,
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

    headline = ""
    try:
        for attempt in range(3):
            headline = generate_text(system_instruction, prompt).replace('"', "")
            word_count = len(headline.split())

            if 0 < word_count <= 10:
                return headline

            print(f"Attempt {attempt + 1} failed. LLM generated {word_count} words: '{headline}'")
            prompt = (
                f'Text to summarize:\n"""\n{text}\n"""\n\n'
                f'Previous headline (too long): "{headline}"\n'
                "Rewrite it to be 8 words or less strictly. Return only the headline."
            )
    except Exception as e:
        print(f"summarization error: {e}")
        return " ".join(text.split()[:10])

    return " ".join(headline.split()[:10]) if headline else " ".join(text.split()[:10])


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
        if language == "Amh":
            text_am = content
            text_en = timed_stage(
                "translate_to_english", article_id, translate_to_english, content
            )
            summrization_text = timed_stage(
                "summarization", article_id, summarization, content
            )
        elif language == "En":
            text_en = content
            text_am = timed_stage(
                "translate_to_amharic", article_id, translate_to_amharic, content
            )
            summrization_text = timed_stage(
                "summarization", article_id, summarization, content
            )
        else:
            text_en = timed_stage(
                "translate_to_english", article_id, translate_to_english, content
            )
            text_am = timed_stage(
                "translate_to_amharic", article_id, translate_to_amharic, content
            )
            summrization_text = timed_stage(
                "summarization", article_id, summarization, content
            )
            if text_en == content and text_am != content:
                language = "En"
            elif text_am == content and text_en != content:
                language = "Amh"
            else:
                language = "Amh"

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
