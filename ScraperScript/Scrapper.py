from telethon import TelegramClient, events
from telethon.tl.types import MessageMediaPhoto, MessageMediaDocument
from telethon.sessions import StringSession
import re
import os
import json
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
      "Ethiopianbusinessdaily"
]

client = TelegramClient(StringSession(SESSION_STRING), API_ID, API_HASH)

# for etnewson
# if message.fwd_from:
#         channel = await client.get_entity(message.fwd_from.from_id)
#         composer = channel.title
#         print("Forwarded from:", channel.title)

def clean_text(text: str, lang: str) -> str:
    text = re.sub(r"read more.*", "", text, flags=re.IGNORECASE | re.DOTALL)

    # Remove 3 or more consecutive stars
    text = re.sub(r"\*{3,}", " ", text)

    # Remove mentions completely (@word -> "")
    text = re.sub(r"@\w+", "", text)

    # Remove remaining single stars
    text = text.replace("*", "")

    # Remove https links
    # text = re.sub(r"https?://\S+", "", text)

    # Normalize spaces
    text = re.sub(r"\s+", " ", text).strip()

    if lang == "En":
    # Remove hashtag symbol only (#word -> word)
        text = re.sub(r"#(?=\w+)", "", text)
        count = 0
        def replacedot(match):
            nonlocal count
            count += 1
            return "።\n\n" if count % 2 == 0 else "."
        
        # FIXED: Escape the dot so it targets literal periods only
        text = re.sub(r"\.", replacedot, text)
        
    if lang == "Amh":
        # Remove hashtags completely (#word -> "")
        text = re.sub(r"#\w+", "", text)
        # Add two newlines after every second Ethiopic full stop (።)
        count = 0
        def replace(match):
            nonlocal count
            count += 1
            return "።\n\n" if count % 2 == 0 else "።"
        text = re.sub(r"።", replace, text)
        
    return text

def deep_clean(text: str) -> str:
    text = re.sub(r"\*{3,}", " ", text)
    text = re.sub(r"[#@]\w+", "", text)
    text = text.replace("*", "")
    text = re.sub(r"\s+", " ", text).strip()
    return text

def detect_language(text: str) -> str:
    try:
        lang = detect(text)

        if lang == "en":
            return "En"
        elif lang == "am":
            return "Amh"
        else:
            return "Amh"

    except Exception:
        return "Amh"


async def scraper():
    await client.start()
    async with await open_file(JSON_FILE_PATH, mode="r") as f:
        content = await f.read()
        if not content.strip():
            jsonData = [{
    "id": "",
    "content": "",
    "image": "",
    "source": "",
    "postedAt": "",
    "scrapedAt": ""
  }]
        else:
            jsonData = json.loads(content)
        editable = jsonData
    # for last sracped
    async with await open_file(LAST_SCRAPED_JSON, mode="r") as f:
            lastScraped = await f.read()
            if not lastScraped.strip():
                print("last scaped info not found");
                return
            else:
                lastStringified = json.loads(lastScraped)
            lastScrapedEditable = lastStringified
    for c in TARGET_CHANNELS:
        count = 0
        channel = await client.get_entity(c)
        async for message in client.iter_messages(channel, min_id= lastStringified[c], limit=5):
            imagePath = ''
            if not message.text or message.text.strip() == "":
                print("⏭️ Skipped empty message")
                continue
            original_language = detect_language(deep_clean(message.text))
            raw_text= clean_text(message.text, original_language)
            if message.photo:
                download_dir = '/tmp/Media'
                os.makedirs(download_dir, exist_ok=True)
                imagePath = await message.download_media(file=download_dir)
            editable.append({
                "id": message.id,
                "content": raw_text,
                "language": original_language,
                "image": imagePath,
                "source": c,
                "postedAt":message.date.replace(tzinfo=timezone.utc).isoformat(),
                "scrapedAt": datetime.now(timezone.utc).isoformat()
                })

            if count == 0:
                lastScrapedEditable.update({c: message.id})
            count += 1
    async with await open_file(JSON_FILE_PATH, mode="w") as f:
        await f.write(json.dumps(editable, indent=4, ensure_ascii=False))
    async with await open_file(LAST_SCRAPED_JSON, mode="w") as f:
            await f.write(json.dumps(lastScrapedEditable, indent=4, ensure_ascii=False))

# for automatic clearing 
# today = datetime.now(timezone.utc).replace(
#     hour=0,
#     minute=0,
#     second=0,
#     microsecond=0
# ).isoformat()

# async def clearOldUnprocessed():
#     async with await open_file(JSON_FILE_PATH, mode="r") as f:
#         unprocessed = await f.read()
#         unprocessedStringified = json.load(unprocessed)
#         for unpro in unprocessedStringified:
#             if unpro["scrapedAt"] <= today:


# notify me if at any stage encoutner an error
async def report_tg(error: str):
    await client.start()
    await client.send_message(
        "MICKEYAS_A",
        error
    )
