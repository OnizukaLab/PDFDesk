import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from chat_history import ChatEntry, ChatPost, document_key, load_chat_session, save_chat_session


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
