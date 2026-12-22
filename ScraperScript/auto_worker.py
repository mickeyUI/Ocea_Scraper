import argparse
import asyncio
import json
import os
import sys
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
# Keep relative paths used by Scrapper/main consistent with the existing project layout.
os.chdir(SCRIPT_DIR)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from dotenv import load_dotenv

load_dotenv(os.path.join(SCRIPT_DIR, ".env"))
load_dotenv()

from editor import EditorError, analyze_and_edit, fallback_result
from policy import decide, fingerprint, load_policy, policy_mode, prefilter, text_preview
from Process import Process
from Scrapper import report_tg, scraper

UNPROCESSED_PATH = os.path.join(SCRIPT_DIR, "unprocessed.json")
AUDIT_PATH = os.path.join(SCRIPT_DIR, "editor_audit.jsonl")
DROPPED_PATH = os.path.join(SCRIPT_DIR, "dropped.json")
STATUS_PATH = os.path.join(SCRIPT_DIR, "auto_worker_status.json")
LOCK_PATH = os.path.join(SCRIPT_DIR, "auto_worker.lock")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def utc_now_iso() -> str:
    return utc_now().isoformat()


def read_json_list(path: str) -> list[Any]:
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            content = f.read()
        if not content.strip():
            return []
        data = json.loads(content)
        return data if isinstance(data, list) else []
    except Exception as exc:
        print(f"[warn] Could not read {path}: {exc}")
        return []


def write_json_list(path: str, data: list[Any]) -> None:
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=4, ensure_ascii=False)
    os.replace(tmp, path)


def write_status(status: dict[str, Any]) -> None:
    try:
        tmp = f"{STATUS_PATH}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(status, f, indent=2, ensure_ascii=False)
        os.replace(tmp, STATUS_PATH)
    except Exception as exc:
        print(f"[warn] Could not write status: {exc}")


def append_audit(entry: dict[str, Any]) -> None:
    try:
        with open(AUDIT_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception as exc:
        print(f"[warn] Could not append audit entry: {exc}")


def load_audit_entries() -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    if not os.path.exists(AUDIT_PATH):
        return entries
    try:
        with open(AUDIT_PATH, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                    if isinstance(item, dict):
                        entries.append(item)
                except json.JSONDecodeError:
                    continue
    except Exception as exc:
        print(f"[warn] Could not read audit log: {exc}")
    return entries


def text_hash(text: str) -> str:
    import hashlib

    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:24]


def recent_fingerprint_keys(
    entries: list[dict[str, Any]],
    now_epoch: float,
    window_seconds: int,
) -> dict[str, set[tuple[str, str]]]:
    cutoff = now_epoch - max(0, window_seconds)
    result: dict[str, set[tuple[str, str]]] = {}
    for entry in entries:
        try:
            ts = float(entry.get("time_epoch") or 0)
        except (TypeError, ValueError):
            ts = 0
        if ts and ts < cutoff:
            continue
        fp = entry.get("fingerprint")
        if not fp:
            continue
        key = (str(entry.get("source", "")), str(entry.get("id", "")))
        result.setdefault(str(fp), set()).add(key)
    return result


def fallback_prefilter_result(content: str, language_hint: str = "") -> dict[str, Any]:
    text = (content or "").strip()
    hint = language_hint if language_hint in {"En", "Amh"} else ""
    return {
        "editedText": text,
        "language": hint or "Amh",
        "contentType": "other",
        "category": "Neutral",
        "importance": 2,
        "isBreaking": False,
        "isNews": False,
        "newsworthiness": 0,
        "confidence": 0.0,
        "sensitive": False,
        "incompleteText": False,
        "requiresReview": True,
        "factsChanged": False,
        "reasons": ["prefiltered"],
        "editSummary": "",
        "editorError": None,
    }


def make_process_input(item: dict[str, Any]) -> SimpleNamespace:
    return SimpleNamespace(
        id=item.get("id"),
        content=item.get("content") or "",
        title=item.get("title") or "",
        language=item.get("language") or "",
        image=item.get("image") or "",
        source=item.get("source") or "",
        scrapedAt=item.get("scrapedAt") or "",
        postedAt=item.get("postedAt") or "",
        editorCategory=item.get("editorCategory") or "Neutral",
        editorImportance=item.get("editorImportance") or 2,
        editorIsBreaking=bool(item.get("editorIsBreaking")),
    )


def parse_iso(value: str) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


async def run_cycle(
    policy: dict[str, Any],
    *,
    skip_scrape: bool = False,
) -> dict[str, Any]:
    started_iso = utc_now_iso()
    stats: dict[str, Any] = {
        "startedAt": started_iso,
        "finishedAt": None,
        "mode": policy_mode(policy),
        "scraped": False,
        "scrapeError": None,
        "analyzed": 0,
        "decisions": {"publish": 0, "review": 0, "drop": 0},
        "published": 0,
        "dropped": 0,
        "publishedIds": [],
        "errors": [],
    }

    if not skip_scrape:
        try:
            await scraper()
            stats["scraped"] = True
        except Exception as exc:
            stats["scrapeError"] = str(exc)
            stats["errors"].append(f"scrape: {exc}")
            print(f"[error] scrape failed: {exc}")
            try:
                await report_tg(f"Auto worker scrape error:\n{exc}")
            except Exception:
                pass

    items = read_json_list(UNPROCESSED_PATH)
    mode = policy_mode(policy)
    limits = policy.get("limits", {}) or {}
    worker_cfg = policy.get("worker", {}) or {}
    max_items = int(limits.get("max_items_per_cycle", 10) or 10)
    max_publishes = int(limits.get("max_auto_publishes_per_cycle", 5) or 5)
    retry_after = int(limits.get("retry_failed_process_after_seconds", 300) or 300)
    window_hours = int((policy.get("prefilters", {}) or {}).get("duplicate_window_hours", 48) or 48)
    window_seconds = window_hours * 3600
    now_epoch = time.time()
    now_iso = utc_now_iso()

    audit_entries = load_audit_entries()
    known_fps = recent_fingerprint_keys(audit_entries, now_epoch, window_seconds)
    seen_keys: set[tuple[str, str]] = set()
    editor_calls = 0
    changed = False

    # Stage 1: AI editorial pass for new/changed items.
    for item in items:
        if not isinstance(item, dict):
            continue
        key = (str(item.get("source", "")), str(item.get("id", "")))
        if key in seen_keys:
            continue

        content = str(item.get("content") or "").strip()
        if not content:
            continue

        input_hash = text_hash(content)
        if item.get("editorInputHash") == input_hash and item.get("editorProcessedAt"):
            seen_keys.add(key)
            continue

        if editor_calls >= max_items:
            break

        language_hint = str(item.get("language") or "").strip()
        prefilter_reasons = prefilter(content, policy)
        editor_result: dict[str, Any]
        duplicate = False

        if prefilter_reasons:
            editor_result = fallback_prefilter_result(content, language_hint)
        else:
            editor_calls += 1
            try:
                editor_result = analyze_and_edit(content, language_hint)
            except Exception as exc:
                print(f"[error] editor failed for {key}: {exc}")
                stats["errors"].append(f"editor {key}: {exc}")
                editor_result = fallback_result(content, language_hint, exc)
                if not isinstance(editor_result, dict):
                    editor_result = fallback_result(content, language_hint, RuntimeError(str(exc)))

            fp = fingerprint(content)
            if fp and any(other_key != key for other_key in known_fps.get(fp, set())):
                duplicate = True

        decision = decide(
            policy,
            editor_result,
            prefilter_reasons=prefilter_reasons,
            duplicate=duplicate,
        )
        decision_name = decision["decision"]
        reasons = decision["reasons"]

        original_content = content
        edited_text = str(editor_result.get("editedText") or content).strip() or content

        if "originalContent" not in item:
            item["originalContent"] = original_content
        item["editorOriginalHash"] = text_hash(original_content)

        # Apply AI edit only when the editor actually ran successfully.
        if not prefilter_reasons and not editor_result.get("editorError"):
            item["content"] = edited_text
            if editor_result.get("language") in {"En", "Amh"}:
                item["language"] = editor_result["language"]
        else:
            item["content"] = original_content

        item["editorDecision"] = decision_name
        item["editorReasons"] = reasons
        item["editorScore"] = editor_result.get("newsworthiness")
        item["editorConfidence"] = editor_result.get("confidence")
        item["editorContentType"] = editor_result.get("contentType")
        item["editorCategory"] = editor_result.get("category")
        item["editorImportance"] = editor_result.get("importance")
        item["editorIsBreaking"] = bool(editor_result.get("isBreaking"))
        item["editorSummary"] = editor_result.get("editSummary") or ""
        item["editorMode"] = mode
        item["editorModel"] = editor_result.get("model") or "gemini"

        editor_failed = bool(editor_result.get("editorError"))
        if editor_failed:
            # Do not mark as editor-processed; retry AI editing next cycle.
            item["editorError"] = editor_result["editorError"]
            item["editorLastErrorAt"] = now_iso
            item.pop("editorProcessedAt", None)
            item["editorInputHash"] = text_hash(str(item.get("content") or ""))
        else:
            item.pop("editorError", None)
            item["editorProcessedAt"] = now_iso
            item["editorInputHash"] = text_hash(str(item.get("content") or ""))

        original_fp = fingerprint(original_content)
        if not editor_failed:
            append_audit(
                {
                    "time": now_iso,
                    "time_epoch": now_epoch,
                    "source": item.get("source"),
                    "id": item.get("id"),
                    "mode": mode,
                    "decision": decision_name,
                    "reasons": reasons,
                    "score": editor_result.get("newsworthiness"),
                    "confidence": editor_result.get("confidence"),
                    "contentType": editor_result.get("contentType"),
                    "category": editor_result.get("category"),
                    "factsChanged": bool(editor_result.get("factsChanged")),
                    "fingerprint": original_fp,
                    "preview": text_preview(original_content),
                    "editedPreview": text_preview(str(item.get("content") or "")),
                }
            )
            if original_fp:
                known_fps.setdefault(original_fp, set()).add(key)

        seen_keys.add(key)
        changed = True
        stats["analyzed"] += 1
        stats["decisions"][decision_name] = stats["decisions"].get(decision_name, 0) + 1
        print(
            f"[edit] {key} decision={decision_name} "
            f"score={editor_result.get('newsworthiness')} "
            f"conf={editor_result.get('confidence')} type={editor_result.get('contentType')}"
        )

    # Stage 2: only auto mode moves drops/dispatches publish items.
    if mode == "auto":
        remaining: list[Any] = []
        dropped_items: list[dict[str, Any]] = []
        publish_count = 0

        for item in items:
            if not isinstance(item, dict):
                remaining.append(item)
                continue

            decision_name = item.get("editorDecision")
            if decision_name == "drop":
                dropped = dict(item)
                dropped["droppedAt"] = now_iso
                dropped["droppedBy"] = "auto_worker"
                dropped_items.append(dropped)
                stats["dropped"] += 1
                changed = True
                print(f"[drop] {item.get('source')}:{item.get('id')} -> dropped.json")
                continue

            if decision_name == "publish":
                if publish_count >= max_publishes:
                    remaining.append(item)
                    continue

                last_attempt = parse_iso(str(item.get("lastProcessAttemptAt") or ""))
                if last_attempt is not None:
                    elapsed = (utc_now() - last_attempt).total_seconds()
                    if elapsed < retry_after:
                        remaining.append(item)
                        continue

                try:
                    ok = await asyncio.to_thread(Process, make_process_input(item))
                except Exception as exc:
                    print(f"[error] process crash {item.get('source')}:{item.get('id')}: {exc}")
                    stats["errors"].append(f"process {item.get('source')}:{item.get('id')}: {exc}")
                    ok = False

                if ok:
                    publish_count += 1
                    stats["published"] += 1
                    stats["publishedIds"].append(
                        {"source": item.get("source"), "id": item.get("id")}
                    )
                    changed = True
                    print(f"[publish] {item.get('source')}:{item.get('id')} processed")
                    continue

                item["processAttempts"] = int(item.get("processAttempts") or 0) + 1
                item["lastProcessAttemptAt"] = now_iso
                item["lastProcessError"] = "Process returned False"
                changed = True
                print(f"[retry] {item.get('source')}:{item.get('id')} process failed; will retry")
                remaining.append(item)
                continue

            remaining.append(item)

        if dropped_items:
            existing_dropped = read_json_list(DROPPED_PATH)
            existing_dropped.extend(dropped_items)
            write_json_list(DROPPED_PATH, existing_dropped)

        items = remaining

    if changed:
        write_json_list(UNPROCESSED_PATH, items)

    stats["finishedAt"] = utc_now_iso()
    stats["remaining"] = len(items)
    return stats


def acquire_lock() -> bool:
    try:
        fd = os.open(LOCK_PATH, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        print(
            f"[stop] Another auto_worker is already running (lock exists: {LOCK_PATH}). "
            "Delete the lock file only if you are sure no worker is running."
        )
        return False
    try:
        os.write(fd, str(os.getpid()).encode("utf-8"))
    finally:
        os.close(fd)
    return True


def release_lock() -> None:
    try:
        if os.path.exists(LOCK_PATH):
            os.remove(LOCK_PATH)
    except Exception as exc:
        print(f"[warn] Could not remove lock file: {exc}")


def build_status(policy: dict[str, Any], stats: dict[str, Any] | None, *, running: bool) -> dict[str, Any]:
    return {
        "updatedAt": utc_now_iso(),
        "running": running,
        "pid": os.getpid(),
        "mode": policy_mode(policy),
        "lastCycle": stats,
    }


async def main_async(args: argparse.Namespace) -> int:
    policy = load_policy(args.policy)
    mode = policy_mode(policy)
    interval = args.interval
    if interval is None:
        interval = int((policy.get("worker", {}) or {}).get("interval_seconds", 600) or 600)
    interval = max(5, int(interval))

    if not acquire_lock():
        return 2

    try:
        if not args.loop:
            print(f"[start] single cycle mode={mode} policy={args.policy or 'policy.yaml'}")
            stats = await run_cycle(policy, skip_scrape=args.skip_scrape)
            write_status(build_status(policy, stats, running=False))
            print(f"[done] {json.dumps(stats, ensure_ascii=False)}")
            return 0

        print(f"[start] loop mode={mode} interval={interval}s policy={args.policy or 'policy.yaml'}")
        while True:
            cycle_started = utc_now_iso()
            try:
                stats = await run_cycle(policy, skip_scrape=args.skip_scrape)
            except Exception as exc:
                print(f"[error] cycle crashed: {exc}")
                stats = {
                    "startedAt": cycle_started,
                    "finishedAt": utc_now_iso(),
                    "mode": mode,
                    "errors": [str(exc)],
                }
                try:
                    await report_tg(f"Auto worker cycle crash:\n{exc}")
                except Exception:
                    pass
            write_status(build_status(policy, stats, running=True))
            print(f"[wait] sleeping {interval}s")
            await asyncio.sleep(interval)
    except asyncio.CancelledError:
        raise
    finally:
        release_lock()


def main() -> int:
    parser = argparse.ArgumentParser(description="Autonomous scrape -> AI edit -> process worker.")
    parser.add_argument("--loop", action="store_true", help="Run continuously instead of one cycle.")
    parser.add_argument("--interval", type=int, default=None, help="Seconds between cycles in loop mode.")
    parser.add_argument("--policy", default=None, help="Path to policy.yaml (default: ScraperScript/policy.yaml).")
    parser.add_argument("--skip-scrape", action="store_true", help="Do not call Telegram scraper; only edit/process existing unprocessed items.")
    args = parser.parse_args()
    try:
        return asyncio.run(main_async(args))
    except KeyboardInterrupt:
        print("\n[stop] interrupted")
        return 130


if __name__ == "__main__":
    sys.exit(main())
