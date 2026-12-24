from firebase_client import post_exists, save_post
from translator import (
    translate_to_english,
    translate_to_amharic,
)
from groq_client import (
    VALID_CATEGORIES,
    classify_post,
    summarization,
)

import hashlib
import logging
import time
from datetime import datetime, timezone

from dotenv import load_dotenv
from supabase import create_client
import os
import random

load_dotenv()

_SUPABASE_CLIENT = None
logger = logging.getLogger(__name__)

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
PROCESS_LOCK_DIR = os.path.join(SCRIPT_DIR, ".process_locks")
PROCESS_LOCK_STALE_SECONDS = max(60, int(os.getenv("PROCESS_LOCK_STALE_SECONDS", "1800")))


def get_supabase_client():
    global _SUPABASE_CLIENT
    if _SUPABASE_CLIENT is None:
        url = os.getenv("SUPABASE_URL")
        key = os.getenv("SUPABASE_KEY")
        if not url or not key:
            raise EnvironmentError("Missing SUPABASE_URL or SUPABASE_KEY environment variable")
        _SUPABASE_CLIENT = create_client(url, key)
    return _SUPABASE_CLIENT


def UploadToSupabase(filepath):
    if not filepath:
        return ""
    if not os.path.exists(filepath):
        logger.warning("Image file not found for upload: %s", filepath)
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
    except Exception:
        # Let the failure fail the article so the next retry re-uploads instead of
        # silently publishing with an empty headerImage.
        logger.exception("Supabase upload failed for %s", filepath)
        raise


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


def normalize_language(value, text: str = "") -> str:
    lowered = str(value or "").strip().lower()
    if lowered in {"en", "eng", "english"}:
        return "En"
    if lowered in {"am", "amh", "amharic", "አማርኛ"}:
        return "Amh"
    eth_count = sum(1 for ch in (text or "") if "\u1200" <= ch <= "\u137F")
    latin_count = sum(1 for ch in (text or "") if ("A" <= ch <= "Z") or ("a" <= ch <= "z"))
    if eth_count > 0 and eth_count >= latin_count:
        return "Amh"
    return "En"


def _extract_title_fallback(*texts: str) -> str:
    try:
        from Scrapper import extract_title
    except Exception:
        return ""
    for text in texts:
        value = (text or "").strip()
        if not value:
            continue
        try:
            title = extract_title(value)
        except Exception:
            continue
        if title:
            return title
    return ""


def _process_lock_path(source_key: str) -> str:
    digest = hashlib.sha256(source_key.encode("utf-8")).hexdigest()[:32]
    return os.path.join(PROCESS_LOCK_DIR, f"{digest}.lock")


def _acquire_process_lock(source_key: str):
    """Return a lock path string, None when no lock is needed, or False when busy."""
    if not source_key:
        return None
    try:
        os.makedirs(PROCESS_LOCK_DIR, exist_ok=True)
    except Exception as exc:
        logger.warning("Could not create process lock dir: %s", exc)
    path = _process_lock_path(source_key)
    for _ in range(2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            try:
                os.write(fd, str(os.getpid()).encode("utf-8"))
            finally:
                os.close(fd)
            return path
        except FileExistsError:
            try:
                age = time.time() - os.path.getmtime(path)
                if age > PROCESS_LOCK_STALE_SECONDS:
                    os.remove(path)
                    continue
            except FileNotFoundError:
                continue
            except Exception:
                pass
            return False
    return False


def _release_process_lock(path) -> None:
    if not isinstance(path, str):
        return
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
    except Exception as exc:
        logger.warning("Could not remove process lock %s: %s", path, exc)


def Process(prePost):
    article_id = getattr(prePost, "id", "unknown")
    source = getattr(prePost, "source", "")
    started = time.perf_counter()
    logger.info("article=%s source=%s processing_start", article_id, source)

    content = (getattr(prePost, "content", "") or "").strip()
    if not content:
        logger.warning("article=%s source=%s processing_crash reason=empty_content", article_id, source)
        return False

    source_key = f"{source}:{article_id}" if source and article_id != "unknown" else ""
    image_path = getattr(prePost, "image", None)
    lock = None

    if source_key:
        try:
            existing_doc_id = post_exists(source_key)
        except Exception:
            logger.exception(
                "article=%s source=%s publish_check_failed; skipping LLM calls",
                article_id,
                source,
            )
            return False
        if existing_doc_id:
            logger.info(
                "article=%s source=%s already_published doc=%s skipping_llm",
                article_id,
                source,
                existing_doc_id,
            )
            if image_path and os.path.exists(image_path):
                try:
                    os.remove(image_path)
                except Exception:
                    pass
            return True

        lock = _acquire_process_lock(source_key)
        if lock is False:
            logger.info(
                "article=%s source=%s already_processing; skipping duplicate work",
                article_id,
                source,
            )
            return False

    try:
        language = normalize_language(getattr(prePost, "language", ""), content)

        provided_title = str(getattr(prePost, "title", "") or "").strip()
        if not provided_title:
            original_content = str(getattr(prePost, "originalContent", "") or "").strip()
            provided_title = _extract_title_fallback(original_content, content)

        if provided_title:
            summrization_text = provided_title
        else:
            summrization_text = timed_stage(
                "summarization", article_id, summarization, content
            )

        # Exactly one translation per post, after local language detection.
        if language == "Amh":
            text_am = content
            text_en = timed_stage(
                "translate_to_english", article_id, translate_to_english, content
            )
        else:
            text_en = content
            text_am = timed_stage(
                "translate_to_amharic", article_id, translate_to_amharic, content
            )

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
            classification_text = text_en or text_am or content
            if summrization_text:
                classification_text = f"{summrization_text}\n{classification_text}"
            classifications = timed_stage(
                "classification",
                article_id,
                classify_post,
                classification_text,
            ) or {
                "category": "Neutral",
                "importance": 2,
                "isBreaking": False,
            }

        # Upload only after all LLM stages succeed, right before saving. This way
        # failed articles never leave unreferenced objects in Supabase.
        supaUrl = ""
        if image_path:
            supaUrl = timed_stage(
                "image_upload", article_id, UploadToSupabase, image_path
            )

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
    finally:
        _release_process_lock(lock)
