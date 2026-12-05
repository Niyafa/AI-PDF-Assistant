import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Iterator

import pypdf
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from langchain_google_genai import ChatGoogleGenerativeAI
from pydantic import BaseModel, Field

load_dotenv()

DATABASE_PATH = Path(os.getenv("AUTH_DATABASE_PATH", Path(__file__).with_name("auth.sqlite3")))
PASSWORD_HASH_ITERATIONS = 600_000
SESSION_DURATION_SECONDS = 12 * 60 * 60
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

app = FastAPI()

# Uploaded PDF text stays in memory and is isolated by user or guest session.
pdf_storage: dict[str, dict[str, str]] = {}


@dataclass(frozen=True)
class RequestIdentity:
    storage_key: str
    user: dict[str, str] | None


@contextmanager
def connect_database() -> Iterator[sqlite3.Connection]:
    connection = sqlite3.connect(DATABASE_PATH)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def initialize_database() -> None:
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    with connect_database() as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                password_salt TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                created_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                expires_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS sessions_user_id_idx ON sessions(user_id);
            CREATE INDEX IF NOT EXISTS sessions_expires_at_idx ON sessions(expires_at);
            CREATE TABLE IF NOT EXISTS chat_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                question TEXT NOT NULL,
                answer TEXT NOT NULL,
                filename TEXT NOT NULL,
                created_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS chat_history_user_id_idx
                ON chat_history(user_id, id);
            """
        )


initialize_database()


class RegisterRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=8, max_length=256)


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=256)


class QuestionRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4000)


def normalize_email(email: str) -> str:
    normalized = email.strip().lower()
    if not EMAIL_PATTERN.fullmatch(normalized):
        raise HTTPException(status_code=422, detail="Enter a valid email address.")
    return normalized


def hash_password(password: str, salt: bytes | None = None) -> tuple[str, str]:
    salt = salt or secrets.token_bytes(16)
    password_hash = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, PASSWORD_HASH_ITERATIONS
    )
    return salt.hex(), password_hash.hex()


def create_session(connection: sqlite3.Connection, user_id: str) -> str:
    now = int(time.time())
    connection.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
    token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode("ascii")).hexdigest()
    connection.execute(
        "INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
        (token_hash, user_id, now + SESSION_DURATION_SECONDS),
    )
    return token


def session_response(token: str, user: sqlite3.Row) -> dict:
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_in": SESSION_DURATION_SECONDS,
        "user": {"id": user["id"], "name": user["name"], "email": user["email"]},
    }


def get_current_user(
    authorization: Annotated[str | None, Header()] = None,
) -> dict[str, str]:
    if authorization is None:
        raise HTTPException(
            status_code=401,
            detail="Sign in to continue.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    scheme, separator, token = authorization.partition(" ")
    if not separator or scheme.lower() != "bearer" or not token or len(token) > 256:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired session. Please sign in again.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    now = int(time.time())
    with connect_database() as connection:
        row = connection.execute(
            """
            SELECT users.id, users.name, users.email
            FROM sessions
            JOIN users ON users.id = sessions.user_id
            WHERE sessions.token_hash = ? AND sessions.expires_at > ?
            """,
            (token_hash, now),
        ).fetchone()

    if row is None:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired session. Please sign in again.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return {"id": row["id"], "name": row["name"], "email": row["email"]}


def get_request_identity(
    authorization: Annotated[str | None, Header()] = None,
    x_guest_session: Annotated[str | None, Header()] = None,
) -> RequestIdentity:
    if authorization:
        user = get_current_user(authorization)
        return RequestIdentity(storage_key=f"user:{user['id']}", user=user)

    if (
        x_guest_session is None
        or not 20 <= len(x_guest_session) <= 128
        or not re.fullmatch(r"[A-Za-z0-9_-]+", x_guest_session)
    ):
        raise HTTPException(
            status_code=401,
            detail="Start a guest session or sign in to continue.",
        )

    session_hash = hashlib.sha256(x_guest_session.encode("ascii")).hexdigest()
    return RequestIdentity(storage_key=f"guest:{session_hash}", user=None)


@app.get("/")
def read_root():
    return {"status": "Backend API is running"}


@app.post("/auth/register", status_code=201)
def register(request: RegisterRequest):
    name = request.name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="Name cannot be empty.")
    email = normalize_email(request.email)
    salt, password_hash = hash_password(request.password)
    user_id = str(uuid.uuid4())

    try:
        with connect_database() as connection:
            connection.execute(
                """
                INSERT INTO users (id, name, email, password_salt, password_hash, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (user_id, name, email, salt, password_hash, int(time.time())),
            )
            user = connection.execute(
                "SELECT id, name, email FROM users WHERE id = ?", (user_id,)
            ).fetchone()
            token = create_session(connection, user_id)
    except sqlite3.IntegrityError as error:
        if "users.email" in str(error):
            raise HTTPException(
                status_code=409, detail="An account with this email already exists."
            ) from error
        raise

    return session_response(token, user)


@app.post("/auth/login")
def login(request: LoginRequest):
    email = normalize_email(request.email)
    with connect_database() as connection:
        user = connection.execute(
            """
            SELECT id, name, email, password_salt, password_hash
            FROM users WHERE email = ?
            """,
            (email,),
        ).fetchone()

        salt = bytes.fromhex(user["password_salt"]) if user else bytes(16)
        _, candidate_hash = hash_password(
            request.password, salt
        )
        if user is None or not hmac.compare_digest(candidate_hash, user["password_hash"]):
            raise HTTPException(status_code=401, detail="Invalid email or password.")

        token = create_session(connection, user["id"])
        public_user = {"id": user["id"], "name": user["name"], "email": user["email"]}

    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_in": SESSION_DURATION_SECONDS,
        "user": public_user,
    }


@app.get("/auth/me")
def read_current_user(user: Annotated[dict[str, str], Depends(get_current_user)]):
    return {"user": user}


@app.post("/auth/logout", status_code=204)
def logout(
    authorization: Annotated[str, Header()],
    user: Annotated[dict[str, str], Depends(get_current_user)],
):
    token = authorization.partition(" ")[2]
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    with connect_database() as connection:
        connection.execute(
            "DELETE FROM sessions WHERE token_hash = ? AND user_id = ?",
            (token_hash, user["id"]),
        )
    pdf_storage.pop(f"user:{user['id']}", None)


@app.post("/upload")
async def upload_pdf(
    file: UploadFile = File(),
    identity: RequestIdentity = Depends(get_request_identity),
):
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are supported.")

    reader = pypdf.PdfReader(file.file)
    extracted_text = "".join(page.extract_text() or "" for page in reader.pages)

    pdf_storage[identity.storage_key] = {
        "text": extracted_text,
        "filename": file.filename,
    }
    return {
        "filename": file.filename,
        "status": "Success",
        "total_characters": len(extracted_text),
    }


@app.get("/history")
def read_chat_history(user: dict[str, str] = Depends(get_current_user)):
    with connect_database() as connection:
        rows = connection.execute(
            """
            SELECT id, question, answer, filename, created_at
            FROM (
                SELECT id, question, answer, filename, created_at
                FROM chat_history
                WHERE user_id = ?
                ORDER BY id DESC
                LIMIT 100
            )
            ORDER BY id ASC
            """,
            (user["id"],),
        ).fetchall()
    return {"history": [dict(row) for row in rows]}


@app.get("/history/{entry_id}")
def read_chat_history_entry(
    entry_id: int,
    user: dict[str, str] = Depends(get_current_user),
):
    with connect_database() as connection:
        row = connection.execute(
            """
            SELECT id, question, answer, filename, created_at
            FROM chat_history
            WHERE id = ? AND user_id = ?
            """,
            (entry_id, user["id"]),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Chat history entry not found.")
    return {"entry": dict(row)}


@app.post("/query")
async def ask_question(
    request: QuestionRequest,
    identity: RequestIdentity = Depends(get_request_identity),
):
    pdf = pdf_storage.get(identity.storage_key)
    if not pdf or not pdf["text"]:
        raise HTTPException(status_code=400, detail="Please upload a PDF first.")

    llm = ChatGoogleGenerativeAI(model="gemini-3.5-flash-lite")
    prompt = (
        f"Answer the user's question using only the following PDF:\n\n"
        f"{pdf['text']}\n\n"
        f"Question: {request.question}"
    )

    response = llm.invoke(prompt)
    content = response.content
    if isinstance(content, str):
        answer = content
    elif isinstance(content, list):
        text_parts = []
        for part in content:
            if isinstance(part, str):
                text_parts.append(part)
            elif isinstance(part, dict) and isinstance(part.get("text"), str):
                text_parts.append(part["text"])
        answer = "\n".join(text_parts)
    else:
        answer = ""

    if not answer.strip():
        raise HTTPException(status_code=502, detail="The AI returned no text answer.")

    history_id = None
    if identity.user is not None:
        with connect_database() as connection:
            cursor = connection.execute(
                """
                INSERT INTO chat_history (user_id, question, answer, filename, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    identity.user["id"],
                    request.question,
                    answer,
                    pdf["filename"],
                    int(time.time()),
                ),
            )
            history_id = cursor.lastrowid

    return {"answer": answer, "history_id": history_id}


app = CORSMiddleware(
    app=app,
    allow_origins=["http://localhost:5500", "http://127.0.0.1:5500"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["Authorization", "Content-Type", "X-Guest-Session"],
)
