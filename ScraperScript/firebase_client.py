import firebase_admin
from firebase_admin import credentials, firestore, storage
import os
from dotenv import load_dotenv
from notification import breaking_news_notification
from datetime import datetime, timezone

load_dotenv()
today = datetime.now(timezone.utc).replace(
    hour=0,
    minute=0,
    second=0,
    microsecond=0,
).isoformat()


cred = credentials.Certificate(os.getenv("FIREBASE_CREDENTIALS_PATH"))
firebase_admin.initialize_app(cred)
db = firestore.client()


def getTodaysPosts():
    docs = (
        db.collection("posts")
        .where("postedAt", ">=", today)
        .stream()
    )
    articles = []
    for doc in docs:
        article = doc.to_dict() or {}
        article["id"] = doc.id
        articles.append(article)
    return articles


def save_post(post_data: dict):
    doc_ref = db.collection("posts").document()
    post_data["postId"] = doc_ref.id
    if post_data.get("isBreaking"):
        breaking_news_notification(post_data.get("summarizedText", "Breaking news"), doc_ref.id)
    doc_ref.set(post_data)
    return doc_ref.id


def update_post_category(post_id: str, category: str):
    if not post_id:
        raise ValueError("Missing post id")
    if not category:
        raise ValueError("Missing category")

    doc_ref = db.collection("posts").document(post_id)
    snapshot = doc_ref.get()
    if not snapshot.exists:
        return None

    doc_ref.update({"category": category})
    updated = snapshot.to_dict() or {}
    updated["id"] = snapshot.id
    updated["category"] = category
    return updated
