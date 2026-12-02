from contextlib import closing
from dataclasses import asdict, dataclass, field
from hashlib import sha256
import json
import os
import sqlite3
from typing import Literal
from uuid import uuid4

from localization import settings_path


@dataclass(frozen=True)
class ChatPost:
    speaker: str
    text: str
    # For user posts, retain the send action for editing and reposting.
    editing: bool | None = None
    reposted: bool = False
    attached_page: int | None = None
    attached_pdf: Literal["complete", "partial", "metadata", "continued"] | None = None


@dataclass(frozen=True)
class ChatEntry:
    service: str
    post: ChatPost
    question: str | None = None
    id: str = field(default_factory=lambda: uuid4().hex)


@dataclass
class ChatSession:
    key: str | None = None
    entries: list[ChatEntry] = field(default_factory=list)
    saved_count: int = 0

    def recent_history(self, service):
        turns = []
        for entry in reversed(self.entries):
            if entry.service == service and entry.question is not None:
                turns.append(entry)
                if len(turns) == 2:
                    break
        return [
            message
            for entry in reversed(turns)
            for message in (
                {"role": "user", "text": entry.question},
                {"role": "assistant", "text": entry.post.text[:8000]},
            )
        ]


def document_key(path, data):
    path_key = os.path.normcase(str(path)).encode("utf-8")
    return sha256(path_key + b"\0" + sha256(data).digest()).hexdigest()


def connect_history(path):
    connection = sqlite3.connect(path, timeout=1)
    try:
        connection.execute(
            """CREATE TABLE IF NOT EXISTS messages (
                   sequence INTEGER PRIMARY KEY,
                   document TEXT NOT NULL,
                   id TEXT NOT NULL,
                   service TEXT NOT NULL,
                   post TEXT NOT NULL,
                   question TEXT,
                   UNIQUE (document, id)
               )"""
        )
        connection.execute(
            """CREATE TABLE IF NOT EXISTS pdf_threads (
                   document TEXT NOT NULL,
                   service TEXT NOT NULL,
                   revision TEXT NOT NULL,
                   session_id TEXT NOT NULL,
                   PRIMARY KEY (document, service)
               )"""
        )
    except Exception:
        connection.close()
        raise
    return connection


def load_chat_session(key):
    path = settings_path().with_name("chat-history.sqlite3")
    if not path.exists():
        return ChatSession(key)
    with closing(connect_history(path)) as connection:
        entries = [
            ChatEntry(service, ChatPost(**json.loads(post)), question, message_id)
            for message_id, service, post, question in connection.execute(
                "SELECT id, service, post, question FROM messages WHERE document = ? ORDER BY sequence",
                (key,),
            )
        ]
    return ChatSession(key, entries, len(entries))


def pdf_thread(key, service, revision):
    path = settings_path().with_name("chat-history.sqlite3")
    if not path.exists():
        return None
    with closing(connect_history(path)) as connection:
        row = connection.execute(
            "SELECT session_id FROM pdf_threads WHERE document = ? AND service = ? AND revision = ?",
            (key, service, revision),
        ).fetchone()
    return row[0] if row else None


def save_pdf_thread(key, service, revision, session_id):
    path = settings_path().with_name("chat-history.sqlite3")
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(connect_history(path)) as connection, connection:
        connection.execute(
            "INSERT OR REPLACE INTO pdf_threads (document, service, revision, session_id) VALUES (?, ?, ?, ?)",
            (key, service, revision, session_id),
        )


def forget_pdf_thread(key, service, session_id):
    path = settings_path().with_name("chat-history.sqlite3")
    if path.exists():
        with closing(connect_history(path)) as connection, connection:
            connection.execute("DELETE FROM pdf_threads WHERE document = ? AND service = ? AND session_id = ?",
                               (key, service, session_id))


def save_chat_session(session, *, destination=None, preserve_threads=False):
    key = destination if destination is not None else session.key
    if key is None:
        return
    if session.entries and (key != session.key or session.saved_count < len(session.entries)):
        path = settings_path().with_name("chat-history.sqlite3")
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(connect_history(path)) as connection, connection:
            if session.key is not None and key != session.key:
                connection.execute(
                    """INSERT OR IGNORE INTO messages (document, id, service, post, question)
                       SELECT ?, id, service, post, question FROM messages
                       WHERE document = ? ORDER BY sequence""",
                    (key, session.key),
                )
                if preserve_threads:
                    connection.execute(
                        """INSERT OR IGNORE INTO pdf_threads (document, service, revision, session_id)
                           SELECT ?, service, revision, session_id FROM pdf_threads WHERE document = ?""",
                        (key, session.key),
                    )
            connection.executemany(
                "INSERT OR IGNORE INTO messages (document, id, service, post, question) VALUES (?, ?, ?, ?, ?)",
                ((key, entry.id, entry.service, json.dumps(asdict(entry.post), ensure_ascii=False), entry.question)
                 for entry in session.entries[session.saved_count:]),
            )
    session.key = key
    session.saved_count = len(session.entries)
