from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from anyio import open_file
from typing import Optional
import os
import json
import hashlib
from Scrapper import scraper, report_tg
from Process import Process
from firebase_client import getTodaysPosts, update_post_category
from fastapi.middleware.cors import CORSMiddleware
from datetime import datetime, timezone
import asyncio
import logging
import time

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger(__name__)

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

JSON_FILE_PATH = "./unprocessed.json"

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


class UnprocessedData(BaseModel):
    id: int
    content: str
    title: str = ""
    language: str = ""
    image: str = ""
    source: str = ""
    scrapedAt: str = ""
    postedAt: str = ""
    # AI editor metadata (optional so older clients keep working).
    editorCategory: Optional[str] = None
    editorImportance: Optional[int] = None
    editorIsBreaking: Optional[bool] = None


class LstOfUnprocessedData(BaseModel):
    queued: list[UnprocessedData]


class QueueDecisionUpdate(BaseModel):
    id: int
    source: str = ""
    decision: str


class ProcessedCategoryUpdate(BaseModel):
    category: str


async def _read_json_list(path: str):
    if not os.path.exists(path):
        return []
    async with await open_file(path, mode="r") as f:
        content = await f.read()
    if not content.strip():
        return []
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        return []
    return data if isinstance(data, list) else []


async def _write_json_list(path: str, data: list):
    async with await open_file(path, mode="w") as f:
        await f.write(json.dumps(data, indent=4, ensure_ascii=False))


@app.get("/health")
async def health():
    return {"status": "ok"}


# Start scrapping
@app.put("/startScrapping")
async def Start():
    try:
        await scraper()
        return {"status": "success"}
    except Exception as e:
        print(f"trouble scrapping {str(e)}")
        try:
            await report_tg(f"Scrape crash:\n{str(e)}")
        except Exception:
            pass
        raise HTTPException(status_code=500, detail=f"Scraping failed: {str(e)}")


# for accessing and updating unprocessed data
@app.get("/getUnprocessed")
async def GetUnprocessed():
    return await _read_json_list(JSON_FILE_PATH)


@app.put("/editUnprocessed")
async def EditUnprocessed(data: UnprocessedData):
    current_data = await _read_json_list(JSON_FILE_PATH)
    updated = False

    for unprocessed in current_data:
        if str(unprocessed.get("id")) == str(data.id) and str(unprocessed.get("source", "")) == str(data.source):
            unprocessed.update(
                {
                    "id": data.id,
                    "content": data.content,
                    "language": data.language,
                    "image": data.image,
                    "source": data.source,
                    "scrapedAt": data.scrapedAt,
                    "postedAt": data.postedAt,
                    "editorInputHash": hashlib.sha256((data.content or "").encode("utf-8")).hexdigest()[:24],
                    "manualEditedAt": datetime.now(timezone.utc).isoformat(),
                }
            )
            updated = True
            break

    if not updated:
        # fallback match by id only for older records
        for unprocessed in current_data:
            if str(unprocessed.get("id")) == str(data.id):
                unprocessed.update(
                    {
                        "id": data.id,
                        "content": data.content,
                        "language": data.language,
                        "image": data.image,
                        "source": data.source,
                        "scrapedAt": data.scrapedAt,
                        "postedAt": data.postedAt,
                        "editorInputHash": hashlib.sha256((data.content or "").encode("utf-8")).hexdigest()[:24],
                        "manualEditedAt": datetime.now(timezone.utc).isoformat(),
                    }
                )
                updated = True
                break

    if not updated:
        raise HTTPException(status_code=404, detail="Unprocessed item not found")

    await _write_json_list(JSON_FILE_PATH, current_data)
    return {"status": "success", "updated_data": current_data}


@app.put("/queue/decision")
async def SetQueueDecision(data: QueueDecisionUpdate):
    if data.decision not in {"publish", "review", "drop"}:
        raise HTTPException(
            status_code=400,
            detail="decision must be one of: publish, review, drop",
        )

    current_data = await _read_json_list(JSON_FILE_PATH)
    now_iso = datetime.now(timezone.utc).isoformat()
    updated = False

    def apply_decision(item):
        item["editorDecision"] = data.decision
        item["manualOverride"] = True
        item["queueUpdatedAt"] = now_iso

    for item in current_data:
        if str(item.get("id")) == str(data.id) and str(item.get("source", "")) == str(data.source):
            apply_decision(item)
            updated = True
            break

    if not updated:
        # fallback match by id only for older records
        for item in current_data:
            if str(item.get("id")) == str(data.id):
                apply_decision(item)
                updated = True
                break

    if not updated:
        raise HTTPException(status_code=404, detail="Unprocessed item not found")

    await _write_json_list(JSON_FILE_PATH, current_data)
    return {"status": "success", "decision": data.decision}


@app.delete("/clearUnprocessed")
async def ClearUnprocessed():
    await _write_json_list(JSON_FILE_PATH, [])
    return {"status": "cleared"}


@app.post("/process")
async def ProcessAndPost(data: LstOfUnprocessedData):
    started = time.perf_counter()
    processed = []
    processed_items = []
    failures = []
    current_data = await _read_json_list(JSON_FILE_PATH)
    semaphore = asyncio.Semaphore(1)

    async def process_one(prePost):
        async with semaphore:
            try:
                success = await asyncio.to_thread(Process, prePost)
                return prePost, bool(success)
            except Exception as exc:
                logger.exception(
                    "process_request article=%s source=%s crashed",
                    getattr(prePost, "id", "unknown"),
                    getattr(prePost, "source", ""),
                )
                return prePost, False

    logger.info(
        "process_request start queued=%s concurrency=%s",
        len(data.queued),
        1,
    )
    results = await asyncio.gather(
        *(process_one(prePost) for prePost in data.queued)
    )

    successful_keys = set()
    for prePost, success in results:
        key = (str(prePost.id), str(prePost.source))
        if success:
            processed.append(prePost.id)
            processed_items.append({"id": prePost.id, "source": prePost.source})
            successful_keys.add(key)
        else:
            failures.append({"id": prePost.id, "source": prePost.source})

    current_data = [
        item
        for item in current_data
        if (str(item.get("id")), str(item.get("source", ""))) not in successful_keys
    ]
    await _write_json_list(JSON_FILE_PATH, current_data)
    logger.info(
        "process_request complete queued=%s processed=%s failed=%s duration=%.3fs",
        len(data.queued),
        len(processed),
        len(failures),
        time.perf_counter() - started,
    )
    return {
        "processedIds": processed,
        "processedItems": processed_items,
        "failed": failures,
        "remaining": len(current_data),
    }


@app.get("/getProcessed")
async def getProcessed():
    Processed = getTodaysPosts()
    return Processed


AUTO_STATUS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "auto_worker_status.json")


@app.get("/auto/status")
async def getAutoStatus():
    if not os.path.exists(AUTO_STATUS_PATH):
        return {"running": False, "lastCycle": None}
    try:
        async with await open_file(AUTO_STATUS_PATH, mode="r") as f:
            content = await f.read()
        data = json.loads(content) if content.strip() else {}
        return data if isinstance(data, dict) else {"running": False, "lastCycle": None}
    except Exception as exc:
        return {"running": False, "lastCycle": None, "error": str(exc)}


@app.put("/updateProcessedCategory/{post_id}")
async def updateProcessedCategory(post_id: str, payload: ProcessedCategoryUpdate):
    category = (payload.category or "").strip()
    if category not in VALID_CATEGORIES:
        raise HTTPException(status_code=400, detail="Invalid category")

    try:
        updated = update_post_category(post_id, category)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to update category: {str(e)}")

    if updated is None:
        raise HTTPException(status_code=404, detail="Processed article not found")

    return {"status": "success", "postId": post_id, "category": category, "article": updated}
