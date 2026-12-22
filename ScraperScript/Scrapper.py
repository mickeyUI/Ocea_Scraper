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


# Minimum characters before inserting a paragraph break at the next sentence end.
PARAGRAPH_MIN_CHARS = 200

# Addis Standard links (e.g. https://addisstandard.com/?p=62276).
ADDIS_STANDARD_LINK_RE = re.compile(
    r"(?:https?://)?(?:www\.)?addisstandard\.com/\S*",
    flags=re.IGNORECASE,
)

# Heuristics for detecting a title already present in the scraped post.
TITLE_MIN_CHARS = 10
TITLE_MAX_CHARS = 100
LABEL_PREFIX_RE = re.compile(
    r"^\s*(?:analysis|daily brief)\s*:\s*",
    flags=re.IGNORECASE,
)
SENTENCE_END_RE = re.compile(r"።|[.!?](?=\s|$)")


def _clean_title(value: str) -> str:
    value = re.sub(r"read more.*", "", value or "", flags=re.IGNORECASE | re.DOTALL)
    value = ADDIS_STANDARD_LINK_RE.sub(" ", value)
    value = re.sub(r"\*+", "", value)
    value = re.sub(r"@\w+", "", value)
    value = re.sub(r"#(?=\w+)", "", value)
    value = re.sub(r"\s+", " ", value).strip()
    return value.rstrip(" .።").strip()


def _first_sentence(text: str, min_chars: int = TITLE_MIN_CHARS) -> tuple[str, str]:
    for match in SENTENCE_END_RE.finditer(text):
        sentence = text[:match.end()].strip()
        if len(sentence) < min_chars:
            continue
        remainder = text[match.end():].strip()
        return sentence, remainder
    return "", ""


def extract_title(text: str) -> str:
    """Return an explicit title already present in the raw post, or ''."""
    raw = (text or "").strip()
    if not raw:
        return ""

    # "Analysis: ..." / "Daily Brief: ..." -> rest of the first line is the title.
    label_match = LABEL_PREFIX_RE.match(raw)
    if label_match:
        rest = raw[label_match.end():].strip()
        if not rest:
            return ""

        if "\n" in rest or "\r" in rest:
            first_line = rest.splitlines()[0].strip()
            if first_line:
                return _clean_title(first_line)

        sentence, remainder = _first_sentence(rest, min_chars=1)
        if sentence and remainder:
            return _clean_title(sentence)
        return _clean_title(rest)

    # A short first line followed by more content is likely a heading.
    lines = raw.splitlines()
    first_line = lines[0].strip() if lines else ""
    after_first_line = "\n".join(lines[1:]).strip()
    if (
        first_line
        and after_first_line
        and TITLE_MIN_CHARS <= len(first_line) <= TITLE_MAX_CHARS
    ):
        return _clean_title(first_line)

    # A short first sentence followed by more content is likely a heading.
    sentence, remainder = _first_sentence(raw)
    if sentence and remainder and len(sentence) <= TITLE_MAX_CHARS:
        return _clean_title(sentence)

    return ""


def _insert_paragraph_breaks(
    text: str, sentence_end_pattern: str, min_chars: int
) -> str:
    """Break at the first sentence end once a paragraph reaches min_chars."""
    if min_chars <= 0:
        return text

    pieces: list[str] = []
    segment_start = 0
    scan_pos = 0
    chars_since_break = 0

    for match in re.finditer(sentence_end_pattern, text):
        chars_since_break += match.end() - scan_pos
        scan_pos = match.end()

        if chars_since_break < min_chars:
            continue

        # Skip whitespace after the sentence end so the next line starts clean.
        whitespace = re.match(r"\s*", text[match.end():])
        after_ws = match.end() + (whitespace.end() if whitespace else 0)

        # Do not add a trailing break when there is no more text.
        if after_ws >= len(text):
            break

        pieces.append(text[segment_start:match.end()])
        pieces.append("\n\n")
        segment_start = after_ws
        scan_pos = after_ws
        chars_since_break = 0

    pieces.append(text[segment_start:])
    return "".join(pieces)


def clean_text(text: str, lang: str) -> str:
    text = (text or "").strip()
    text = re.sub(r"read more.*", "", text, flags=re.IGNORECASE | re.DOTALL)

    # Remove Addis Standard links (path/query varies after .com/).
    text = ADDIS_STANDARD_LINK_RE.sub(" ", text)

    # Remove 3 or more consecutive stars
    text = re.sub(r"\*{3,}", " ", text)

    # Remove mentions completely (@word -> "")
    text = re.sub(r"@\w+", "", text)

    # Remove remaining single stars
    text = text.replace("*", "")

    # Normalize spaces
    text = re.sub(r"\s+", " ", text).strip()

    # Strip "Analysis:" / "Daily Brief:" only at the start of the post.
    # extract_title() already used the original line to build the title.
    text = LABEL_PREFIX_RE.sub("", text, count=1)

    if lang == "En":
        # Remove hashtag symbol only (#word -> word)
        text = re.sub(r"#(?=\w+)", "", text)

        # Break at the first full stop after the character threshold.
        text = _insert_paragraph_breaks(
            text, r"\.(?=\s|$)", PARAGRAPH_MIN_CHARS
        )

    elif lang == "Amh":
        # Remove hashtags completely (#word -> "")
        text = re.sub(r"#\w+", "", text)

        # Break at the first ። after the character threshold.
        text = _insert_paragraph_breaks(text, r"።", PARAGRAPH_MIN_CHARS)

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
            title = extract_title(message.text)

            if message.photo:
                imagePath = await message.download_media(file=media_dir)

            editable.append(
                {
                    "id": message.id,
                    "content": raw_text,
                    "title": title,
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
