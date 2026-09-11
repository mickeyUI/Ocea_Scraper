
from firebase_client import save_post
from translator import translate_to_english, translate_to_amharic, classify_post

from datetime import datetime, timezone

from groq import Groq
from supabase import create_client
import threading
from http.server import HTTPServer, BaseHTTPRequestHandler


#this is for the summurization
import os
from groq import Groq
import random


def summarization(txt: str) -> str:
    client = Groq(
        api_key=os.environ.get("GROQ_API_KEY"),
    )

    # 1. Base Prompt Engineering Configuration
    messages = [
        {
            "role": "system",
            "content": (
                "You are an ultra-concise news editor. Your ONLY job is to write a punchy headline "
                "based on the text. Your output must be an absolute maximum of 10 words. "
                "Fewer words (5-8 words) is preferred. Do not use punctuation, quotes, or pre-text."
            )
        },
        {
            "role": "user",
            "content": f"Text to summarize:\n\"\"\"\n{txt}\n\"\"\""
        }
    ]

   
    for attempt in range(3):
        completion = client.chat.completions.create(
            messages=messages,
            model="openai/gpt-oss-120b",
            temperature=0.0,  
        )
        
        headline = completion.choices[0].message.content.strip().replace('"', '')
        word_count = len(headline.split())

        
        if word_count <= 10:
            return headline

        
        print(f"Attempt {attempt + 1} failed. LLM generated {word_count} words: '{headline}'")
        
        messages.append({"role": "assistant", "content": headline})
        messages.append({
            "role": "user", 
            "content": f"That headline was {word_count} words. Too long! Rewrite it to be 8 words or less strictly."
        })

    return " ".join(headline.split()[:10])


#supabase connection
url= os.getenv("SUPABASE_URL")
key= os.getenv("SUPABASE_KEY")

supabase= create_client(url, key)

def UploadToSupabase(filepath):
    file_name = os.path.basename(filepath)
    with open(filepath, "rb") as f:
        response = (supabase.storage.from_("ETNewsImages").upload(file=f,path=f"IMG/{file_name}", file_options={"upsert": "True"}))
    PublicUrl = (supabase.storage.from_("ETNewsImages").get_public_url(f"IMG/{file_name}"))
    if (PublicUrl):
        return PublicUrl
    return ""

async def Process(prePost):

    supaUrl: str = ""
    if prePost.image:
        supaUrl = UploadToSupabase(prePost.image)  
        
    if not prePost.content or prePost.content.strip() == "":
        print("⏭️ Skipped empty message")
        return
    
    if prePost.language == "Amh":
        text_am = prePost.content
        text_en = translate_to_english(prePost.content)
    else:
        text_en = prePost.content
        text_am = translate_to_amharic(prePost.content)
    summrization_text = summarization(prePost.content)
    classifications= classify_post(text_en)

    #random engagmanet
    false_view = random.randint(20, 40)
    false_read = random.randint(2,15)
    post_data = {
        "summarizedText": summrization_text,
        "headerImage": supaUrl,
        "originalText": prePost.content,
        "originalLanguage": prePost.language,
        "textAm": text_am,
        "textEn": text_en,
        "category": classifications["category"],
        "importance": classifications["importance"],
        "isBreaking": classifications["isBreaking"],
        "channelSource": prePost.source,
        "postedAt": datetime.now(timezone.utc).isoformat(),
        "scrapedAt": prePost.scrapedAt,
        "views": false_view,
        "read": false_read,
        "published": True,
    }
    try:
        save_post(post_data)
        print(
            "StatusCheckOk",
            f"✅{summrization_text}  added successfully\n\n"
        )
        if os.path.exists(prePost.image):
                    os.remove(prePost.image)
    except Exception as e:
        print(
            "StatusCheckOk",
            f"❌ Failed to save post\n\nError:\n{str(e)}"
        )
