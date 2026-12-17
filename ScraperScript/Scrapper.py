from telethon import TelegramClient, events
from telethon.tl.types import MessageMediaPhoto, MessageMediaDocument
from telethon.sessions import StringSession
import re
import os
import json
import tempfile
from anyio import open_file
from dotenv import load_dotenv
from datetime import datetime, timezone
from langdetect import detect

load_dotenv()
JSON_FILE_PATH = "./unprocessed.json"
LAST_SCRAPED_JSON = "./lastScraped.json"

API_ID_STR = os.getenv("TELEGRAM_API_ID")
if API_ID_STR is None:
    raise EnvironmentError("Missing TELEGRAM_API_ID environment variable")
API_ID = int(API_ID_STR)
API_HASH = os.getenv("TELEGRAM_API_HASH")
PHONE = os.getenv("TELEGRAM_PHONE")
SESSION_STRING = os.getenv("SESSION_STRING")
if not SESSION_STRING:
    print("session string missing")

# Add the @usernames of the Ethiopian news channels you want to scrape
TARGET_CHANNELS = [
    "ETNewsOn",
    "Capitalethiopia",
    "tikvahethiopia",
    "AddisstandardEng",
    "Ethiopianbusinessdaily",
]

client = TelegramClient(StringSession(SESSION_STRING), API_ID, API_HASH)


def clean_text(text: str, lang: str) -> str:
    text = (text or "").strip()
    text = re.sub(r"read more.*", "", text, flags=re.IGNORECASE | re.DOTALL)

    # Remove 3 or more consecutive stars
    text = re.sub(r"\*{3,}", " ", text)

    # Remove mentions completely (@word -> "")
    text = re.sub(r"@\w+", "", text)

    # Remove remaining single stars
    text = text.replace("*", "")

    # Normalize spaces
    text = re.sub(r"\s+", " ", text).strip()

    if lang == "En":
        # Remove hashtag symbol only (#word -> word)
        text = re.sub(r"#(?=\w+)", "", text)
        count = 0

        def replace_dot(match):
            nonlocal count
            count += 1
            return ".\n\n" if count % 2 == 0 else "."

        # Only format sentence-ending dots to avoid breaking URLs/decimals.
        text = re.sub(r"\.(?=\s|$)", replace_dot, text)

    elif lang == "Amh":
        # Remove hashtags completely (#word -> "")
        text = re.sub(r"#\w+", "", text)
        count = 0

        def replace_eth(match):
            nonlocal count
            count += 1
            return "።\n\n" if count % 2 == 0 else "።"

        text = re.sub(r"።", replace_eth, text)

    return text.strip()


def deep_clean(text: str) -> str:
    text = (text or "")
    text = re.sub(r"\*{3,}", " ", text)
    text = re.sub(r"[#@]\w+", "", text)
    text = text.replace("*", "")
    text = re.sub(r"\s+", " ", text).strip()
    return text


def detect_language(text: str) -> str:
    text = (text or "").strip()
    if not text:
        return "Amh"

    # Heuristic first: Ethiopic script is a strong Amharic signal.
    eth_count = len(re.findall(r"[\u1200-\u137F]", text))
    latin_count = len(re.findall(r"[A-Za-z]", text))

    if eth_count > 0 and eth_count >= latin_count:
        return "Amh"

    if latin_count > 0 and latin_count > eth_count:
        try:
            lang = detect(text)
            if lang == "en":
                return "En"
            if lang == "am":
                return "Amh"
        except Exception:
            pass
        return "En"

    try:
        lang = detect(text)
        if lang == "en":
            return "En"
        if lang == "am":
            return "Amh"
    except Exception:
        pass
    return "Amh"


async def scraper():
    await client.start()
    async with await open_file(JSON_FILE_PATH, mode="r") as f:
        content = await f.read()
        if not content.strip():
            jsonData = []
        else:
            try:
                jsonData = json.loads(content)
            except json.JSONDecodeError:
                jsonData = []
        if not isinstance(jsonData, list):
            jsonData = []
        editable = jsonData

    # for last scraped
    async with await open_file(LAST_SCRAPED_JSON, mode="r") as f:
        lastScraped = await f.read()
        if not lastScraped.strip():
            print("last scaped info not found")
            lastStringified = {}
        else:
            try:
                lastStringified = json.loads(lastScraped)
            except json.JSONDecodeError:
                lastStringified = {}
        if not isinstance(lastStringified, dict):
            lastStringified = {}
        lastScrapedEditable = lastStringified

    existing_keys = {
        (str(item.get("source", "")), str(item.get("id", "")))
        for item in editable
        if isinstance(item, dict)
    }

    media_dir = os.path.join(tempfile.gettempdir(), "ocea_media")
    os.makedirs(media_dir, exist_ok=True)

    for c in TARGET_CHANNELS:
        max_seen_id = int(lastScrapedEditable.get(c, 0) or 0)
        channel = await client.get_entity(c)
        async for message in client.iter_messages(channel, min_id=max_seen_id, limit=5):
            imagePath = ""
            if not message.text or not message.text.strip():
                print("⏭️ Skipped empty message")
                continue

            msg_key = (c, str(message.id))
            if msg_key in existing_keys:
                if message.id and message.id > max_seen_id:
                    max_seen_id = message.id
                continue

            original_language = detect_language(deep_clean(message.text))
            raw_text = clean_text(message.text, original_language)
            if not raw_text:
                continue

            if message.photo:
                imagePath = await message.download_media(file=media_dir)

            editable.append(
                {
                    "id": message.id,
                    "content": raw_text,
                    "language": original_language,
                    "image": imagePath or "",
                    "source": c,
                    "postedAt": message.date.replace(tzinfo=timezone.utc).isoformat()
                    if message.date
                    else "",
                    "scrapedAt": datetime.now(timezone.utc).isoformat(),
                }
            )
            existing_keys.add(msg_key)

            if message.id and message.id > max_seen_id:
                max_seen_id = message.id

        lastScrapedEditable[c] = max_seen_id

    async with await open_file(JSON_FILE_PATH, mode="w") as f:
        await f.write(json.dumps(editable, indent=4, ensure_ascii=False))
    async with await open_file(LAST_SCRAPED_JSON, mode="w") as f:
        await f.write(json.dumps(lastScrapedEditable, indent=4, ensure_ascii=False))


# notify me if at any stage encoutner an error
async def report_tg(error: str):
    try:
        await client.start()
        await client.send_message("MICKEYAS_A", error)
    except Exception as e:
        print(f"Failed to send telegram report: {e}")
