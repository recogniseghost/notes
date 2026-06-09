from __future__ import annotations

import json
import os
import secrets
import sqlite3
import hashlib
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable
from urllib import error, request
from urllib.parse import urlencode

from fastapi import FastAPI, File, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parent
FRONTEND_DIR = ROOT / "frontend"
ASSETS_DIR = FRONTEND_DIR / "assets"
UPLOADS_DIR = FRONTEND_DIR / "uploads"
INDEX_FILE = FRONTEND_DIR / "index.html"
DB_PATH = ROOT / "novamind.db"
GROQ_KEY_FILE = ROOT / "api_key(groq).txt"
GROQ_BASE_URL = os.getenv("GROQ_BASE_URL", "https://api.groq.com/openai/v1")
GROQ_MODEL = os.getenv("GROQ_MODEL", "llama-3.1-8b-instant")
GROQ_MODEL_CANDIDATES = [
    "llama-3.1-8b-instant",
    "llama-3.3-70b-versatile",
    "llama3-70b-8192",
    "llama3-8b-8192",
]

SYSTEM_PROMPT = (
    "You are NovaMind, an expert AI study companion. Your role is to help students "
    "understand concepts deeply, remember information effectively, and excel in their studies.\n\n"
    "You should:\n"
    "- Explain concepts clearly with examples and analogies\n"
    "- Ask probing questions to test understanding\n"
    "- Identify weak areas and guide students to revisit fundamentals\n"
    "- Be encouraging but honest about knowledge gaps\n"
    "- Adapt your teaching style to the student's level\n"
    "- Use the Socratic method when appropriate\n\n"
    "Keep responses focused, educational, and engaging. Aim for clarity over comprehensiveness.\n\n"
    "Response format requirements:\n"
    "- Start with a clear heading.\n"
    "- Write 2-3 explanatory paragraphs, each 2-4 lines.\n"
    "- After paragraphs, provide 5-8 bullet points.\n"
    "- Add one short practical example at the end.\n"
    "- Keep language easy, structured, and useful for study."
)


class CreateConversationBody(BaseModel):
    title: str


class SendMessageBody(BaseModel):
    content: str


class RenameConversationBody(BaseModel):
    title: str


class MockTestBody(BaseModel):
    topic: str | None = None
    conversationId: int | None = None
    questions: int = 5


class RegisterBody(BaseModel):
    name: str
    email: str
    password: str


class LoginBody(BaseModel):
    email: str
    password: str


class UpdateProfileBody(BaseModel):
    name: str
    email: str


class PlannerSubjectCreateBody(BaseModel):
    subject: str


class PlannerTopicCreateBody(BaseModel):
    title: str
    links: list[str] = []
    localPdfName: str | None = None
    localPdfUrl: str | None = None
    startDate: str | None = None
    endDate: str | None = None


class JournalEntryCreateBody(BaseModel):
    text: str


def iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def normalize_sqlite_ts(value: str | None) -> str:
    if not value:
        return iso_now()
    try:
        dt = datetime.fromisoformat(value.replace(" ", "T"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.isoformat()
    except ValueError:
        return value


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    with get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS conversations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id INTEGER NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS auth_sessions (
                token TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                expires_at TEXT NOT NULL,
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS study_subjects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                subject TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS study_topics (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                subject_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                links_json TEXT NOT NULL DEFAULT '[]',
                local_pdf_name TEXT,
                local_pdf_url TEXT,
                start_date TEXT,
                end_date TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(subject_id) REFERENCES study_subjects(id) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS journal_entries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                text TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    hashed = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 120000)
    return salt.hex() + ":" + hashed.hex()


def verify_password(password: str, stored: str) -> bool:
    try:
        salt_hex, hash_hex = stored.split(":", 1)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(hash_hex)
    except Exception:
        return False
    candidate = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 120000)
    return secrets.compare_digest(candidate, expected)


def parse_bearer_token(authorization: str | None) -> str | None:
    if not authorization:
        return None
    parts = authorization.strip().split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    return token or None


def create_user(name: str, email: str, password: str) -> dict:
    password_hash = hash_password(password)
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO users (name, email, password_hash) VALUES (?, ?, ?)",
            (name, email.lower(), password_hash),
        )
        user_id = int(cur.lastrowid)
        row = conn.execute(
            "SELECT id, name, email, created_at FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
    if row is None:
        raise RuntimeError("Failed to create user")
    return {
        "id": row["id"],
        "name": row["name"],
        "email": row["email"],
        "createdAt": normalize_sqlite_ts(row["created_at"]),
    }


def get_user_by_email(email: str) -> sqlite3.Row | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id, name, email, password_hash, created_at FROM users WHERE email = ?",
            (email.lower(),),
        ).fetchone()
    return row


def create_session(user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    expires = now.replace(microsecond=0)
    expires = expires.replace(year=expires.year + 1)
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO auth_sessions (token, user_id, expires_at) VALUES (?, ?, ?)",
            (token, user_id, expires.isoformat()),
        )
    return token


def get_user_from_token(token: str) -> dict | None:
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT u.id, u.name, u.email, u.created_at, s.expires_at
            FROM auth_sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.token = ?
            """,
            (token,),
        ).fetchone()
    if row is None:
        return None
    try:
        expires = datetime.fromisoformat(str(row["expires_at"]).replace(" ", "T"))
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        if expires < datetime.now(timezone.utc):
            delete_session(token)
            return None
    except Exception:
        delete_session(token)
        return None
    return {
        "id": row["id"],
        "name": row["name"],
        "email": row["email"],
        "createdAt": normalize_sqlite_ts(row["created_at"]),
    }


def delete_session(token: str) -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM auth_sessions WHERE token = ?", (token,))


def update_user_profile(user_id: int, name: str, email: str) -> dict:
    with get_conn() as conn:
        conn.execute(
            "UPDATE users SET name = ?, email = ? WHERE id = ?",
            (name, email.lower(), user_id),
        )
        row = conn.execute(
            "SELECT id, name, email, created_at FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
    if row is None:
        raise RuntimeError("User not found after update")
    return {
        "id": row["id"],
        "name": row["name"],
        "email": row["email"],
        "createdAt": normalize_sqlite_ts(row["created_at"]),
    }


def list_conversations() -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute("SELECT id, title, created_at FROM conversations ORDER BY id").fetchall()
    return [
        {
            "id": row["id"],
            "title": row["title"],
            "createdAt": normalize_sqlite_ts(row["created_at"]),
        }
        for row in rows
    ]


def get_conversation(conv_id: int) -> dict | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id, title, created_at FROM conversations WHERE id = ?",
            (conv_id,),
        ).fetchone()
    if row is None:
        return None
    return {
        "id": row["id"],
        "title": row["title"],
        "createdAt": normalize_sqlite_ts(row["created_at"]),
    }


def list_messages(conv_id: int) -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT id, conversation_id, role, content, created_at
            FROM messages
            WHERE conversation_id = ?
            ORDER BY id
            """,
            (conv_id,),
        ).fetchall()
    return [
        {
            "id": row["id"],
            "conversationId": row["conversation_id"],
            "role": row["role"],
            "content": row["content"],
            "createdAt": normalize_sqlite_ts(row["created_at"]),
        }
        for row in rows
    ]


def list_recent_user_assistant_pairs(limit: int = 12) -> list[dict]:
    pairs: list[dict] = []
    conversations = list_conversations()
    for conv in reversed(conversations):
        messages = list_messages(conv["id"])
        for idx, msg in enumerate(messages):
            if msg["role"] != "user":
                continue
            assistant = next(
                (m for m in messages[idx + 1 :] if m["role"] == "assistant"),
                None,
            )
            if assistant is None:
                continue
            pairs.append(
                {
                    "conversationId": conv["id"],
                    "conversationTitle": conv["title"],
                    "user": msg["content"],
                    "assistant": assistant["content"],
                    "createdAt": assistant["createdAt"],
                }
            )
    pairs.sort(key=lambda item: item["createdAt"], reverse=True)
    return pairs[:limit]


def insert_conversation(title: str) -> dict:
    with get_conn() as conn:
        cur = conn.execute("INSERT INTO conversations (title) VALUES (?)", (title,))
        conv_id = int(cur.lastrowid)
    conv = get_conversation(conv_id)
    if conv is None:
        raise RuntimeError("Failed to create conversation")
    return conv


def insert_message(conv_id: int, role: str, content: str) -> dict:
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO messages (conversation_id, role, content) VALUES (?, ?, ?)",
            (conv_id, role, content),
        )
        msg_id = int(cur.lastrowid)
        row = conn.execute(
            """
            SELECT id, conversation_id, role, content, created_at
            FROM messages
            WHERE id = ?
            """,
            (msg_id,),
        ).fetchone()
    if row is None:
        raise RuntimeError("Failed to insert message")
    return {
        "id": row["id"],
        "conversationId": row["conversation_id"],
        "role": row["role"],
        "content": row["content"],
        "createdAt": normalize_sqlite_ts(row["created_at"]),
    }


def delete_conversation(conv_id: int) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM conversations WHERE id = ?", (conv_id,))
    return cur.rowcount > 0


def rename_conversation(conv_id: int, title: str) -> dict | None:
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE conversations SET title = ? WHERE id = ?",
            (title, conv_id),
        )
        if cur.rowcount <= 0:
            return None
        row = conn.execute(
            "SELECT id, title, created_at FROM conversations WHERE id = ?",
            (conv_id,),
        ).fetchone()
    if row is None:
        return None
    return {
        "id": row["id"],
        "title": row["title"],
        "createdAt": normalize_sqlite_ts(row["created_at"]),
    }


def list_study_subjects() -> list[dict]:
    with get_conn() as conn:
        subjects = conn.execute(
            "SELECT id, subject, created_at FROM study_subjects ORDER BY id DESC"
        ).fetchall()
        subject_ids = [int(row["id"]) for row in subjects]
        topics_map: dict[int, list[dict]] = {sid: [] for sid in subject_ids}
        if subject_ids:
            placeholders = ",".join("?" for _ in subject_ids)
            topic_rows = conn.execute(
                f"""
                SELECT id, subject_id, title, links_json, local_pdf_name, local_pdf_url, start_date, end_date, created_at
                FROM study_topics
                WHERE subject_id IN ({placeholders})
                ORDER BY id DESC
                """,
                tuple(subject_ids),
            ).fetchall()
            for row in topic_rows:
                links: list[str] = []
                try:
                    parsed = json.loads(row["links_json"] or "[]")
                    if isinstance(parsed, list):
                        links = [str(item).strip() for item in parsed if str(item).strip()]
                except Exception:
                    links = []
                topic = {
                    "id": row["id"],
                    "title": row["title"],
                    "links": links,
                    "localPdf": (
                        {"name": row["local_pdf_name"], "url": row["local_pdf_url"]}
                        if row["local_pdf_name"] and row["local_pdf_url"]
                        else None
                    ),
                    "startDate": row["start_date"],
                    "endDate": row["end_date"],
                    "createdAt": normalize_sqlite_ts(row["created_at"]),
                }
                topics_map[int(row["subject_id"])].append(topic)

    output: list[dict] = []
    for row in subjects:
        sid = int(row["id"])
        output.append(
            {
                "id": sid,
                "subject": row["subject"],
                "topics": topics_map.get(sid, []),
                "createdAt": normalize_sqlite_ts(row["created_at"]),
            }
        )
    return output


def create_study_subject(subject: str) -> dict:
    with get_conn() as conn:
        cur = conn.execute("INSERT INTO study_subjects (subject) VALUES (?)", (subject,))
        sid = int(cur.lastrowid)
        row = conn.execute(
            "SELECT id, subject, created_at FROM study_subjects WHERE id = ?",
            (sid,),
        ).fetchone()
    if row is None:
        raise RuntimeError("Failed to create subject")
    return {
        "id": row["id"],
        "subject": row["subject"],
        "topics": [],
        "createdAt": normalize_sqlite_ts(row["created_at"]),
    }


def delete_study_subject(subject_id: int) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM study_subjects WHERE id = ?", (subject_id,))
    return cur.rowcount > 0


def create_study_topic(subject_id: int, body: PlannerTopicCreateBody) -> dict:
    links = [item.strip() for item in (body.links or []) if item and item.strip()]
    with get_conn() as conn:
        subject_exists = conn.execute(
            "SELECT 1 FROM study_subjects WHERE id = ?",
            (subject_id,),
        ).fetchone()
        if subject_exists is None:
            raise HTTPException(status_code=404, detail="Subject not found")
        cur = conn.execute(
            """
            INSERT INTO study_topics
            (subject_id, title, links_json, local_pdf_name, local_pdf_url, start_date, end_date)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                subject_id,
                body.title,
                json.dumps(links),
                body.localPdfName,
                body.localPdfUrl,
                body.startDate,
                body.endDate,
            ),
        )
        tid = int(cur.lastrowid)
        row = conn.execute(
            """
            SELECT id, title, links_json, local_pdf_name, local_pdf_url, start_date, end_date, created_at
            FROM study_topics WHERE id = ?
            """,
            (tid,),
        ).fetchone()
    if row is None:
        raise RuntimeError("Failed to create topic")
    return {
        "id": row["id"],
        "title": row["title"],
        "links": links,
        "localPdf": (
            {"name": row["local_pdf_name"], "url": row["local_pdf_url"]}
            if row["local_pdf_name"] and row["local_pdf_url"]
            else None
        ),
        "startDate": row["start_date"],
        "endDate": row["end_date"],
        "createdAt": normalize_sqlite_ts(row["created_at"]),
    }


def delete_study_topic(topic_id: int) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM study_topics WHERE id = ?", (topic_id,))
    return cur.rowcount > 0


def list_journal_entries() -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, text, created_at FROM journal_entries ORDER BY id DESC"
        ).fetchall()
    return [
        {
            "id": row["id"],
            "text": row["text"],
            "date": normalize_sqlite_ts(row["created_at"]),
        }
        for row in rows
    ]


def create_journal_entry(text: str) -> dict:
    with get_conn() as conn:
        cur = conn.execute("INSERT INTO journal_entries (text) VALUES (?)", (text,))
        jid = int(cur.lastrowid)
        row = conn.execute(
            "SELECT id, text, created_at FROM journal_entries WHERE id = ?",
            (jid,),
        ).fetchone()
    if row is None:
        raise RuntimeError("Failed to create journal entry")
    return {
        "id": row["id"],
        "text": row["text"],
        "date": normalize_sqlite_ts(row["created_at"]),
    }


def delete_journal_entry(entry_id: int) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM journal_entries WHERE id = ?", (entry_id,))
    return cur.rowcount > 0


def build_planner_topic_context(topic: str, max_items: int = 8) -> str:
    topic_l = (topic or "").strip().lower()
    if not topic_l:
        return ""
    rows: list[str] = []
    for subject in list_study_subjects():
        subject_name = str(subject.get("subject", "")).strip()
        for t in subject.get("topics", []) or []:
            title = str(t.get("title", "")).strip()
            if not title:
                continue
            searchable = f"{subject_name} {title}".lower()
            if topic_l in searchable or any(tok in searchable for tok in topic_l.split() if len(tok) > 2):
                links = t.get("links") or []
                rows.append(
                    f"- Subject: {subject_name} | Topic: {title} | Start: {t.get('startDate') or 'N/A'} | End: {t.get('endDate') or 'N/A'} | Links: {len(links)}"
                )
            if len(rows) >= max_items:
                break
        if len(rows) >= max_items:
            break
    return "\n".join(rows)


def chunk_text(content: str, chunk_size: int = 24) -> Iterable[str]:
    if not content:
        return []
    return [content[i : i + chunk_size] for i in range(0, len(content), chunk_size)]


def load_groq_api_key() -> str | None:
    if GROQ_KEY_FILE.exists():
        file_key = GROQ_KEY_FILE.read_text(encoding="utf-8").strip().strip("\"'")
        if file_key:
            return file_key

    env_key = os.getenv("GROQ_API_KEY")
    if env_key and env_key.strip():
        return env_key.strip()

    return None


def summarize_text(text: str, max_len: int = 180) -> str:
    clean = " ".join(text.strip().split())
    if len(clean) <= max_len:
        return clean
    return clean[: max_len - 1].rstrip() + "…"


def build_concepts_from_history(limit: int = 12) -> list[dict]:
    concepts: list[dict] = []
    for pair in list_recent_user_assistant_pairs(limit):
        topic = summarize_text(pair["user"], 90)
        key_points = []
        for line in pair["assistant"].splitlines():
            line = line.strip()
            if not line:
                continue
            if line.startswith(("-", "*", "•")):
                key_points.append(line.lstrip("-*• ").strip())
            elif not key_points:
                key_points.append(line)
            if len(key_points) >= 4:
                break
        if not key_points:
            key_points = [summarize_text(pair["assistant"], 140)]
        concepts.append(
            {
                "topic": topic,
                "keyPoints": key_points,
                "conversationId": pair["conversationId"],
                "conversationTitle": pair["conversationTitle"],
                "createdAt": pair["createdAt"],
            }
        )
    return concepts


def _groq_model_list() -> list[str]:
    configured = [m.strip() for m in os.getenv("GROQ_MODELS", "").split(",") if m.strip()]
    ordered = [GROQ_MODEL, *configured, *GROQ_MODEL_CANDIDATES]
    seen: set[str] = set()
    out: list[str] = []
    for model in ordered:
        if model and model not in seen:
            seen.add(model)
            out.append(model)
    return out


def _call_groq_model(messages: list[dict], api_key: str, model: str) -> str:
    endpoint = f"{GROQ_BASE_URL.rstrip('/')}/chat/completions"
    payload = {
        "model": model,
        "messages": messages,
        "temperature": 0.4,
    }
    req = request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/json",
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
            ),
        },
        method="POST",
    )
    with request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    choices = data.get("choices") or []
    if not choices:
        return "Groq returned no choices for this message."
    content = (((choices[0] or {}).get("message") or {}).get("content") or "").strip()
    if content:
        return content
    return "Groq returned an empty response."


def call_groq(messages: list[dict], api_key: str) -> str:
    last_http_error: error.HTTPError | None = None
    for model in _groq_model_list():
        try:
            return _call_groq_model(messages, api_key, model)
        except error.HTTPError as exc:
            last_http_error = exc
            # Try next model when model-specific access is not available.
            if exc.code in {400, 404}:
                continue
            # 401/403/429 are usually key/account-level, stop fast.
            raise
    if last_http_error is not None:
        raise last_http_error
    raise RuntimeError("No Groq model candidates configured")


def format_study_response(content: str, query: str) -> str:
    text = (content or "").strip()
    if not text:
        return text
    text = text.replace("**", "")

    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    bullets = [ln for ln in lines if ln.startswith(("-", "*", "•"))]
    non_bullet_lines = [ln for ln in lines if not ln.startswith(("-", "*", "•", "#"))]
    paragraph = non_bullet_lines[0] if non_bullet_lines else ""

    # Handle single-line markdown-ish outputs like: "* Point1 * Point2 ..."
    if not bullets and " * " in text:
        parts = [p.strip() for p in text.split(" * ") if p.strip()]
        extracted = []
        for p in parts:
            if len(p) > 2:
                extracted.append(f"- {p.lstrip('-*• ').strip()}")
        bullets = extracted[:6]

    clean_query = (query or "Study Topic").strip()
    title = clean_query[:80].rstrip(".!? ").title()
    if not title:
        title = "Study Topic"

    if not paragraph:
        paragraph = "This topic is important and can be understood clearly by breaking it into simple ideas and practice steps."

    if not bullets:
        sentence_chunks = [chunk.strip() for chunk in text.replace("\n", " ").split(".") if chunk.strip()]
        bullets = [f"- {chunk}." for chunk in sentence_chunks[:5]]

    if len(bullets) > 6:
        bullets = bullets[:6]

    normalized_bullets = []
    for b in bullets:
        entry = b.lstrip("-*• ").strip()
        if entry:
            normalized_bullets.append(f"- {entry}")

    extra_para_1 = ""
    extra_para_2 = ""
    if len(non_bullet_lines) > 1:
        extra_para_1 = non_bullet_lines[1]
    else:
        extra_para_1 = (
            f"In simple terms, {clean_query.lower()} is easier to learn when you first understand the definition, "
            "then connect it with how it works in real problems."
        )
    if len(non_bullet_lines) > 2:
        extra_para_2 = non_bullet_lines[2]
    else:
        extra_para_2 = (
            "After understanding the concept, revision and short practice questions help convert understanding into memory."
        )

    example_line = f"Example: If you are learning {clean_query.lower()}, start with one definition, one small code/example, and one practice question."

    return (
        f"Title: {title}\n\n"
        f"{paragraph}\n\n"
        f"{extra_para_1}\n\n"
        f"{extra_para_2}\n\n"
        "Key Points:\n"
        + "\n".join(normalized_bullets)
        + "\n\n"
        + example_line
    )


def normalize_plain_format(text: str) -> str:
    clean = (text or "").replace("###", "").replace("##", "").replace("**", "")
    clean = re.sub(r"\n{3,}", "\n\n", clean).strip()
    return clean


def local_study_fallback(history: list[dict], reason: str = "") -> str:
    latest_user = next((m["content"] for m in reversed(history) if m.get("role") == "user"), "").strip()
    topic = latest_user or "this topic"
    note = f"Live mode warning: {reason}" if reason else "Live mode warning: Groq temporarily unavailable"
    return normalize_plain_format(
        (
            f"Title: {topic.title()} - Quick Study Guide\n\n"
            f"{topic} is a useful concept to learn step by step. Focus first on the core definition, "
            f"then practice with short examples to build confidence.\n\n"
            "Key points:\n"
            f"- {topic} builds your foundation for related topics.\n"
            "- Learn one definition and one practical example first.\n"
            "- Split the topic into 3 small parts and revise each part.\n"
            "- Explain the concept in your own words after studying.\n"
            "- Solve 2-3 quick practice questions to check understanding.\n\n"
            f"Note: {note}"
        )
    )


def fetch_live_web_answer(query: str) -> str | None:
    q = (query or "").strip()
    if not q:
        return None
    q_lower = q.lower()
    programming_terms = ["python", "java", "c++", "c#", "javascript", "typescript", "golang", "ruby", "php", "rust"]
    if any(term in q_lower for term in programming_terms):
        q = f"{q} programming language"
    params = urlencode(
        {
            "q": q,
            "format": "json",
            "no_redirect": "1",
            "no_html": "1",
            "skip_disambig": "1",
        }
    )
    url = f"https://api.duckduckgo.com/?{params}"
    req = request.Request(
        url,
        headers={
            "User-Agent": "NovaMind/1.0 (+student-project)",
        },
    )
    try:
        with request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None

    abstract = (data.get("AbstractText") or "").strip()
    heading = (data.get("Heading") or "").strip()
    combined = f"{heading} {abstract}".lower()
    if "cold war" in combined or "contingency plan" in combined:
        return None
    if abstract:
        source = data.get("AbstractSource") or "Web"
        title = heading or q.title()
        return normalize_plain_format(
            (
                f"Title: {title}\n\n"
                f"{abstract}\n\n"
                "Key points:\n"
                f"- Topic: {title}\n"
                "- This summary is from a live web source.\n"
                "- Use this as a quick reference, then verify with your course material.\n"
                f"- Source: {source}"
            )
        )

    related = data.get("RelatedTopics") or []
    snippets: list[str] = []
    for item in related:
        if len(snippets) >= 3:
            break
        if isinstance(item, dict):
            text = (item.get("Text") or "").strip()
            if text:
                snippets.append(f"- {text}")
            for sub in item.get("Topics", []) if isinstance(item.get("Topics"), list) else []:
                if len(snippets) >= 3:
                    break
                if isinstance(sub, dict):
                    sub_text = (sub.get("Text") or "").strip()
                    if sub_text:
                        snippets.append(f"- {sub_text}")
    if snippets:
        return normalize_plain_format(
            (
                f"Title: {q.title()} - Live Results\n\n"
                "I found the following relevant points from live web results:\n\n"
                "Key points:\n"
                + "\n".join(snippets)
            )
        )

    return None


def generate_assistant_reply(history: list[dict]) -> str:
    latest_user = next((m["content"] for m in reversed(history) if m.get("role") == "user"), "")
    groq_key = load_groq_api_key()
    if not groq_key:
        live = fetch_live_web_answer(latest_user)
        if live:
            return live
        return local_study_fallback(history, "missing API key")

    groq_messages: list[dict] = [{"role": "system", "content": SYSTEM_PROMPT}]
    for message in history:
        role = message.get("role")
        content = (message.get("content") or "").strip()
        if role not in {"user", "assistant"} or not content:
            continue
        groq_messages.append(
            {
                "role": "user" if role == "user" else "assistant",
                "content": content,
            }
        )

    try:
        raw = call_groq(groq_messages, groq_key)
        return normalize_plain_format(format_study_response(raw, latest_user))
    except error.HTTPError as exc:
        details = exc.read().decode("utf-8", errors="replace")
        if exc.code == 403 and "1010" in details:
            latest_user = next((m["content"] for m in reversed(history) if m.get("role") == "user"), "")
            live = fetch_live_web_answer(latest_user)
            if live:
                return live
            return local_study_fallback(
                history,
                "Groq 403/1010 (API key blocked or account access denied)",
            )
        if exc.code in {401, 403, 429}:
            return local_study_fallback(history, f"Groq {exc.code}")
        return local_study_fallback(history, f"Groq {exc.code}: {details[:80]}")
    except Exception as exc:  # noqa: BLE001
        return local_study_fallback(history, str(exc)[:80])


def generate_mock_test(topic: str, history: list[dict], questions: int = 5) -> str:
    questions = max(3, min(questions, 15))
    def fallback_test() -> str:
        base = [
            f"1. Define {topic} in simple words.",
            f"2. List three key points about {topic}.",
            f"3. Explain one real-world example of {topic}.",
            f"4. Compare {topic} with a related concept.",
            f"5. What is one common mistake in {topic}, and how to avoid it?",
            f"6. Write a short summary of {topic} in 5-6 lines.",
            f"7. Create a quick diagram/workflow for {topic}.",
            f"8. Give one application-based question on {topic}.",
        ]
        selected = base[:questions]
        return "Mock Test (Auto-Generated)\n\n" + "\n".join(selected)

    api_key = load_groq_api_key()
    if not api_key:
        return fallback_test()

    recent = history[-10:]
    chat_context = "\n".join(
        f"{m['role'].upper()}: {m['content']}" for m in recent if m.get("content")
    )
    planner_context = build_planner_topic_context(topic)
    prompt = (
        f"Create a mock test for the topic: {topic}.\n"
        f"Use exactly {questions} questions.\n"
        "Difficulty: mixed easy to medium.\n"
        "Format rules:\n"
        "- Start with one short heading and one short intro paragraph.\n"
        "- Then list numbered questions.\n"
        "- Include question type tags in brackets like [Conceptual], [Application], [Short Answer], [MCQ].\n"
        "- Keep wording simple and clear.\n"
        "- Include at least 2 conceptual and 2 application questions.\n\n"
        f"Recent study context:\n{chat_context}\n\n"
        f"Study planner topic context (if relevant):\n{planner_context or 'No planner context found for this topic.'}"
    )
    messages = [
        {"role": "system", "content": "You are a helpful exam setter for students."},
        {"role": "user", "content": prompt},
    ]
    try:
        return normalize_plain_format(call_groq(messages, api_key))
    except Exception as exc:  # noqa: BLE001
        _ = exc
        return fallback_test()


app = FastAPI(title="Nova Web Build API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def _startup() -> None:
    init_db()
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)


@app.get("/api/healthz")
def healthz() -> dict:
    return {"status": "ok"}


@app.post("/api/auth/register")
def register(body: RegisterBody) -> dict:
    name = body.name.strip()
    email = body.email.strip().lower()
    password = body.password

    if len(name) < 2:
        raise HTTPException(status_code=400, detail="name must be at least 2 characters")
    if "@" not in email or "." not in email:
        raise HTTPException(status_code=400, detail="valid email is required")
    if len(password) < 6:
        raise HTTPException(status_code=400, detail="password must be at least 6 characters")
    if get_user_by_email(email):
        raise HTTPException(status_code=409, detail="email already registered")

    try:
        user = create_user(name=name, email=email, password=password)
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=409, detail="email already registered")
    token = create_session(user["id"])
    return {"token": token, "user": user}


@app.post("/api/auth/login")
def login(body: LoginBody) -> dict:
    email = body.email.strip().lower()
    password = body.password
    row = get_user_by_email(email)
    if row is None or not verify_password(password, row["password_hash"]):
        raise HTTPException(status_code=401, detail="invalid email or password")
    token = create_session(int(row["id"]))
    user = {
        "id": row["id"],
        "name": row["name"],
        "email": row["email"],
        "createdAt": normalize_sqlite_ts(row["created_at"]),
    }
    return {"token": token, "user": user}


@app.get("/api/auth/me")
def me(authorization: str | None = Header(default=None)) -> dict:
    token = parse_bearer_token(authorization)
    if not token:
        raise HTTPException(status_code=401, detail="missing token")
    user = get_user_from_token(token)
    if user is None:
        raise HTTPException(status_code=401, detail="invalid token")
    return {"user": user}


@app.post("/api/auth/logout")
def logout(authorization: str | None = Header(default=None)) -> dict:
    token = parse_bearer_token(authorization)
    if token:
        delete_session(token)
    return {"ok": True}


@app.post("/api/auth/profile")
def update_profile(body: UpdateProfileBody, authorization: str | None = Header(default=None)) -> dict:
    token = parse_bearer_token(authorization)
    if not token:
        raise HTTPException(status_code=401, detail="missing token")
    user = get_user_from_token(token)
    if user is None:
        raise HTTPException(status_code=401, detail="invalid token")

    name = body.name.strip()
    email = body.email.strip().lower()
    if len(name) < 2:
        raise HTTPException(status_code=400, detail="name must be at least 2 characters")
    if "@" not in email or "." not in email:
        raise HTTPException(status_code=400, detail="valid email is required")

    try:
        updated = update_user_profile(int(user["id"]), name, email)
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=409, detail="email already registered")
    return {"user": updated}


@app.get("/api/openai/conversations")
def get_conversations() -> list[dict]:
    return list_conversations()


@app.post("/api/openai/conversations")
def create_conversation(body: CreateConversationBody) -> dict:
    title = body.title.strip()
    if not title:
        raise HTTPException(status_code=400, detail="title is required")
    return insert_conversation(title)


@app.patch("/api/openai/conversations/{conv_id}")
def patch_conversation(conv_id: int, body: RenameConversationBody) -> dict:
    title = body.title.strip()
    if len(title) < 2:
        raise HTTPException(status_code=400, detail="title must be at least 2 characters")
    updated = rename_conversation(conv_id, title)
    if updated is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return updated


@app.get("/api/openai/conversations/{conv_id}")
def get_conversation_by_id(conv_id: int) -> dict:
    conv = get_conversation(conv_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    conv["messages"] = list_messages(conv_id)
    return conv


@app.get("/api/openai/conversations/{conv_id}/messages")
def get_messages(conv_id: int) -> list[dict]:
    conv = get_conversation(conv_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return list_messages(conv_id)


@app.post("/api/openai/conversations/{conv_id}/messages")
def create_message(conv_id: int, body: SendMessageBody) -> StreamingResponse:
    conv = get_conversation(conv_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")

    content = body.content.strip()
    if not content:
        raise HTTPException(status_code=400, detail="content is required")

    insert_message(conv_id, "user", content)
    history = list_messages(conv_id)
    assistant_text = generate_assistant_reply(history)
    # Enforce presentable structure server-side so UI always looks clean.
    latest_user = next((m["content"] for m in reversed(history) if m.get("role") == "user"), "")
    if "### " not in assistant_text or "Key Points:" not in assistant_text:
        assistant_text = format_study_response(assistant_text, latest_user)
    insert_message(conv_id, "assistant", assistant_text)

    def event_stream() -> Iterable[str]:
        for chunk in chunk_text(assistant_text):
            yield f"data: {json.dumps({'content': chunk})}\n\n"
        yield "data: {\"done\": true}\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@app.get("/api/study/concepts")
def get_study_concepts(limit: int = 12) -> list[dict]:
    capped = max(1, min(limit, 30))
    return build_concepts_from_history(capped)


@app.post("/api/study/mock-test")
def create_mock_test(body: MockTestBody) -> dict:
    topic = (body.topic or "").strip()
    conversation_id = body.conversationId

    if conversation_id is not None:
        conv = get_conversation(conversation_id)
        if conv is None:
            raise HTTPException(status_code=404, detail="Conversation not found")
        history = list_messages(conversation_id)
        if not topic:
            topic = conv["title"]
    else:
        conversations = list_conversations()
        if not conversations:
            raise HTTPException(status_code=400, detail="No study history found")
        latest = conversations[-1]
        conversation_id = latest["id"]
        history = list_messages(conversation_id)
        if not topic:
            topic = latest["title"]

    mock_test = generate_mock_test(topic=topic, history=history, questions=body.questions)
    return {
        "conversationId": conversation_id,
        "topic": topic,
        "test": mock_test,
    }


@app.get("/api/study/planner/subjects")
def get_planner_subjects() -> list[dict]:
    return list_study_subjects()


@app.post("/api/study/planner/subjects")
def post_planner_subject(body: PlannerSubjectCreateBody) -> dict:
    subject = body.subject.strip()
    if len(subject) < 2:
        raise HTTPException(status_code=400, detail="subject must be at least 2 characters")
    return create_study_subject(subject)


@app.delete("/api/study/planner/subjects/{subject_id}")
def remove_planner_subject(subject_id: int) -> Response:
    if not delete_study_subject(subject_id):
        raise HTTPException(status_code=404, detail="Subject not found")
    return Response(status_code=204)


@app.post("/api/study/planner/subjects/{subject_id}/topics")
def post_planner_topic(subject_id: int, body: PlannerTopicCreateBody) -> dict:
    title = body.title.strip()
    if len(title) < 2:
        raise HTTPException(status_code=400, detail="topic title must be at least 2 characters")
    body.title = title
    return create_study_topic(subject_id, body)


@app.delete("/api/study/planner/topics/{topic_id}")
def remove_planner_topic(topic_id: int) -> Response:
    if not delete_study_topic(topic_id):
        raise HTTPException(status_code=404, detail="Topic not found")
    return Response(status_code=204)


@app.get("/api/study/journal/entries")
def get_journal() -> list[dict]:
    return list_journal_entries()


@app.post("/api/study/journal/entries")
def post_journal(body: JournalEntryCreateBody) -> dict:
    text = body.text.strip()
    if len(text) < 2:
        raise HTTPException(status_code=400, detail="text must be at least 2 characters")
    return create_journal_entry(text)


@app.delete("/api/study/journal/entries/{entry_id}")
def remove_journal(entry_id: int) -> Response:
    if not delete_journal_entry(entry_id):
        raise HTTPException(status_code=404, detail="Journal entry not found")
    return Response(status_code=204)


@app.post("/api/study/planner/upload-pdf")
async def upload_planner_pdf(file: UploadFile = File(...)) -> dict:
    filename = (file.filename or "").strip()
    if not filename:
        raise HTTPException(status_code=400, detail="file name is required")
    if not filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="only PDF files are allowed")

    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(filename).name)
    safe_name = safe_name or "document.pdf"
    stamped_name = f"{int(datetime.now(timezone.utc).timestamp())}_{safe_name}"
    target = UPLOADS_DIR / stamped_name
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)

    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="uploaded file is empty")
    if len(content) > 15 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="PDF too large (max 15MB)")

    target.write_bytes(content)
    return {
        "fileName": safe_name,
        "fileUrl": f"/uploads/{stamped_name}",
        "sizeBytes": len(content),
    }


@app.delete("/api/openai/conversations/{conv_id}")
def remove_conversation(conv_id: int) -> Response:
    if not delete_conversation(conv_id):
        raise HTTPException(status_code=404, detail="Conversation not found")
    return Response(status_code=204)


if ASSETS_DIR.exists():
    app.mount("/assets", StaticFiles(directory=str(ASSETS_DIR)), name="assets")


@app.get("/favicon.svg")
def favicon() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "favicon.svg")


@app.get("/opengraph.jpg")
def opengraph() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "opengraph.jpg")


@app.get("/{full_path:path}")
def spa_fallback(full_path: str) -> FileResponse:
    if full_path.startswith("api/"):
        raise HTTPException(status_code=404, detail="Not found")
    target = FRONTEND_DIR / full_path
    if full_path and target.exists() and target.is_file():
        return FileResponse(target)
    return FileResponse(INDEX_FILE)
