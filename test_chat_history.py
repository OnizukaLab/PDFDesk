import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from chat_history import (
    ChatEntry, ChatPost, document_key, forget_pdf_thread, load_chat_session,
    pdf_thread, save_chat_session, save_pdf_thread,
)


class ChatHistoryTest(unittest.TestCase):
    def test_recovery_and_save_as_keep_provider_context_separate(self):
        with TemporaryDirectory() as folder, patch.dict(os.environ, {"LOCALAPPDATA": folder}):
            source = document_key(Path(folder) / "source.pdf", b"original")
            saved = document_key(Path(folder) / "copy.pdf", b"edited")
            session = load_chat_session(source)
            session.entries.extend([
                ChatEntry("Codex", ChatPost("あなた", "日本語", editing=True, reposted=True, attached_page=2)),
                ChatEntry("Claude Code", ChatPost("Claude Code", "Claude answer"), "Claude question"),
            ])
            save_chat_session(session)
            session.entries.append(ChatEntry("Codex", ChatPost("Codex", "Codex answer"), "日本語"))
            save_chat_session(session, destination=saved)

            reopened = load_chat_session(saved)
            self.assertEqual(reopened.entries, session.entries)
            self.assertEqual(reopened.recent_history("Codex"), [
                {"role": "user", "text": "日本語"}, {"role": "assistant", "text": "Codex answer"},
            ])
            self.assertEqual(reopened.recent_history("Claude Code")[0]["text"], "Claude question")
            self.assertEqual(load_chat_session(source).entries, session.entries[:2])
            self.assertEqual(load_chat_session(document_key(Path(folder) / "copy.pdf", b"unrelated")).entries, [])

    def test_concurrent_sessions_append_without_overwriting_history(self):
        with TemporaryDirectory() as folder, patch.dict(os.environ, {"LOCALAPPDATA": folder}):
            key = document_key(Path(folder) / "sample.pdf", b"pdf")
            first, second = load_chat_session(key), load_chat_session(key)
            first.entries.append(ChatEntry("Codex", ChatPost("あなた", "first", editing=False)))
            second.entries.append(ChatEntry("Claude Code", ChatPost("あなた", "second", editing=False)))
            save_chat_session(first)
            save_chat_session(second)
            save_chat_session(first)
            self.assertEqual([entry.post.text for entry in load_chat_session(key).entries], ["first", "second"])

    def test_provider_threads_survive_annotation_save_and_are_scoped_to_pdf_revision(self):
        with TemporaryDirectory() as folder, patch.dict(os.environ, {"LOCALAPPDATA": folder}):
            path = Path(folder) / "sample.pdf"
            original = document_key(path, b"original")
            annotated = document_key(path, b"annotations only")
            edited = document_key(path, b"new text")
            session = load_chat_session(original)
            session.entries.append(ChatEntry("Codex", ChatPost("Codex", "answer")))
            save_chat_session(session)
            save_pdf_thread(original, "Codex", "base", "codex-session")
            save_pdf_thread(original, "Claude Code", "base", "claude-session")
            save_chat_session(session, destination=annotated, preserve_threads=True)

            self.assertEqual(pdf_thread(annotated, "Codex", "base"), "codex-session")
            self.assertEqual(pdf_thread(annotated, "Claude Code", "base"), "claude-session")
            self.assertIsNone(pdf_thread(annotated, "Codex", "pending redaction"))
            save_chat_session(session, destination=edited)
            self.assertIsNone(pdf_thread(edited, "Codex", "base"))

            forget_pdf_thread(annotated, "Codex", "stale-session")
            self.assertEqual(pdf_thread(annotated, "Codex", "base"), "codex-session")
            forget_pdf_thread(annotated, "Codex", "codex-session")
            self.assertIsNone(pdf_thread(annotated, "Codex", "base"))
            self.assertEqual(pdf_thread(annotated, "Claude Code", "base"), "claude-session")
