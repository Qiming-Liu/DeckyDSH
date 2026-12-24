import asyncio
import concurrent.futures
import errno
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

import acp
import agent_context
import api_key
import chat
import main
import paths
import plugin_settings
import providers
import runtime

MANIFEST = runtime.load_manifest()


class FakeDsh:
    """Stands in for acp.AcpProcess; the test plays dsh's side."""

    instances: list["FakeDsh"] = []
    lost: set[str] = set()
    opened = 0

    def __init__(self, argv, env, cwd, on_notification, on_request, on_exit):
        self.argv, self.env, self.cwd = argv, env, cwd
        self.notify_client, self.ask_client, self.exit_client = on_notification, on_request, on_exit
        self.requests: list[tuple[str, dict, concurrent.futures.Future]] = []
        self.notifications: list[tuple[str, dict]] = []
        self.responses: list[tuple[object, dict | None]] = []
        self.alive = True
        # Whether a command it started still runs, and the sessions it cannot load.
        self.has_jobs = False
        FakeDsh.instances.append(self)

    def initialize(self, timeout):
        return {"protocolVersion": 1}

    def request(self, method, params):
        future = concurrent.futures.Future()
        if method == "session/new":
            FakeDsh.opened += 1
            future.set_result({"sessionId": f"s{FakeDsh.opened}"})
        elif method == "session/resume" and params["sessionId"] in FakeDsh.lost:
            future.set_exception(acp.AcpError("session is not resumable", -32602))
        elif method == "session/resume":
            future.set_result({"configOptions": []})
        elif method == "session/close":
            future.set_result({})
        self.requests.append((method, params, future))
        return future

    def notify(self, method, params):
        self.notifications.append((method, params))

    def respond(self, message_id, result=None, error=None):
        self.responses.append((message_id, result))

    def stop(self, timeout=1.0):
        self.alive = False

    def prompt(self):
        return next(future for method, _, future in reversed(self.requests) if method == "session/prompt")

    def update(self, session_id, **update):
        self.notify_client("session/update", {"sessionId": session_id, "update": update})


class ProcessTest(unittest.TestCase):
    def test_a_command_dsh_started_counts_as_a_job_until_it_ends(self):
        script = "import subprocess, sys; sys.stdin.readline(); p = subprocess.Popen(['sleep', '30']); " \
                 "sys.stdin.readline(); p.kill(); p.wait(); sys.stdin.read()"
        process = acp.AcpProcess([sys.executable, "-c", script], {}, "/", lambda *a: None, lambda *a: None, lambda *a: None)
        self.addCleanup(process.stop)

        def reaches(wanted):
            for _ in range(100):
                if process.has_jobs == wanted:
                    return True
                time.sleep(0.05)
            return False
        self.assertFalse(process.has_jobs)
        process.notify("x", {})
        self.assertTrue(reaches(True))
        process.notify("x", {})
        self.assertTrue(reaches(False))


class ChatTest(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(paths.DATA_DIR, ignore_errors=True)
        shutil.rmtree(paths.SETTINGS_FILE.parent, ignore_errors=True)
        root = paths.runtime_dir(MANIFEST["dsh"])
        root.mkdir(parents=True)
        for key in MANIFEST["assets"]:
            if key == runtime.platform_key():
                runtime.write_marker(root, MANIFEST["assets"][key]["sha256"], MANIFEST["dsh"])
        FakeDsh.instances, FakeDsh.lost, FakeDsh.opened = [], set(), 0
        self.chats_dir = Path(tempfile.mkdtemp())
        self.service = chat.ChatService(FakeDsh, self.chats_dir, release_delay=0.05, settle_delay=0.05)

    def start_chat(self):
        return self.service.new()["id"]

    def test_reply_streams_into_one_message_and_is_saved(self):
        api_key.save("sk-test")
        session = self.start_chat()
        self.service.send(session, "why does my game crash?")
        dsh = FakeDsh.instances[-1]
        self.assertEqual(dsh.env[api_key.ENV_NAME], "sk-test")
        dsh.update(session, sessionUpdate="agent_message_chunk", messageId="m1", content={"type": "text", "text": "Shader "})
        dsh.update(session, sessionUpdate="agent_message_chunk", messageId="m1", content={"type": "text", "text": "cache."})
        dsh.update(session, sessionUpdate="tool_call", toolCallId="t1", title="bash", rawInput={"command": "ls ~"}, status="in_progress")
        dsh.update(session, sessionUpdate="tool_call_update", toolCallId="t1", status="completed",
                   content=[{"type": "content", "content": {"type": "text", "text": "Games"}}])
        self.assertTrue(self.service.snapshot(session)["busy"])
        dsh.prompt().set_result({"stopReason": "end_turn"})
        snapshot = self.service.snapshot(session)
        self.assertFalse(snapshot["busy"])
        # A normal end is recorded too, with how long the turn took.
        self.assertEqual([item["kind"] for item in snapshot["items"]], ["user", "assistant", "tool", "notice"])
        self.assertEqual(snapshot["items"][3]["code"], "end_turn")
        self.assertEqual(snapshot["items"][1]["text"], "Shader cache.")
        self.assertEqual((snapshot["items"][2]["input"], snapshot["items"][2]["output"]), ("ls ~", "Games"))
        saved = json.loads((self.chats_dir / f"{session}.json").read_text(encoding="utf-8"))
        self.assertEqual(saved, snapshot["items"])
        self.assertEqual(self.service.list()[0]["title"], "why does my game crash?")

    def test_a_poll_gets_only_the_items_changed_since_its_version(self):
        session = self.start_chat()
        self.service.send(session, "hi")
        dsh = FakeDsh.instances[-1]
        dsh.update(session, sessionUpdate="tool_call", toolCallId="t1", title="bash", rawInput={"command": "ls"})
        dsh.update(session, sessionUpdate="agent_message_chunk", messageId="m1", content={"type": "text", "text": "One"})
        first = self.service.snapshot(session)
        self.assertNotIn("from", first)
        dsh.update(session, sessionUpdate="agent_message_chunk", messageId="m1", content={"type": "text", "text": " two"})
        streamed = self.service.snapshot(session, first["version"])
        self.assertEqual((streamed["from"], streamed["items"]),
                         (2, [{"kind": "assistant", "id": "m1", "text": "One two"}]))
        # An earlier item changing sends from there; a whole-chat change sends everything.
        dsh.update(session, sessionUpdate="tool_call_update", toolCallId="t1", status="completed")
        self.assertEqual(self.service.snapshot(session, streamed["version"])["from"], 1)
        dsh.prompt().set_result({"stopReason": "end_turn"})
        self.assertNotIn("from", self.service.snapshot(session, streamed["version"]))

    def test_approval_is_answered_once_and_unanswered_ones_expire(self):
        session = self.start_chat()
        self.service.send(session, "clean up")
        dsh = FakeDsh.instances[-1]
        dsh.ask_client(7, "session/request_permission", {"sessionId": session, "toolCall": {"toolCallId": "t1"}})
        dsh.ask_client(8, "session/request_permission", {"sessionId": session, "toolCall": {"toolCallId": "t2"}})
        pending = [item for item in self.service.snapshot(session)["items"] if item["kind"] == "permission"]
        self.service.answer(session, pending[0]["request"], True)
        self.assertEqual(dsh.responses, [(7, {"outcome": {"outcome": "selected", "optionId": "allow-once"}})])
        with self.assertRaises(chat.ChatError):
            self.service.answer(session, pending[0]["request"], False)
        dsh.prompt().set_result({"stopReason": "cancelled"})
        items = self.service.snapshot(session)["items"]
        self.assertEqual([i["state"] for i in items if i["kind"] == "permission"], ["allowed", "cancelled"])
        self.assertEqual(items[-1], {"kind": "notice", "code": "cancelled", "text": ""})

    def test_dsh_exit_ends_the_running_turn(self):
        session = self.start_chat()
        self.service.send(session, "hello")
        FakeDsh.instances[-1].alive = False
        FakeDsh.instances[-1].exit_client(1, "fatal: out of memory")
        snapshot = self.service.snapshot(session)
        self.assertFalse(snapshot["busy"])
        self.assertEqual(snapshot["items"][-1]["code"], "exited")
        self.assertEqual(snapshot["items"][-1]["text"], "fatal: out of memory")

    def test_a_chat_from_an_earlier_run_is_resumed_before_sending(self):
        session = self.start_chat()
        reopened = chat.ChatService(FakeDsh, self.chats_dir)
        reopened.send(session, "continue")
        methods = [method for method, _, _ in FakeDsh.instances[-1].requests]
        self.assertEqual(methods, ["session/resume", "session/prompt"])

    def test_prepare_resumes_ahead_so_sending_does_not_wait(self):
        session = self.start_chat()
        reopened = chat.ChatService(FakeDsh, self.chats_dir)
        reopened.prepare(session)
        reopened.prepare(session)
        reopened.send(session, "continue")
        methods = [method for method, _, _ in FakeDsh.instances[-1].requests]
        self.assertEqual(methods, ["session/resume", "session/prompt"])

    def join(self, name):
        for thread in [t for t in __import__("threading").enumerate() if t.name == name]:
            thread.join(2)

    def prompts(self):
        return [params["prompt"][0]["text"] for dsh in FakeDsh.instances
                for method, params, _ in dsh.requests if method == "session/prompt"]

    def test_messages_added_during_a_turn_are_sent_together_after_it(self):
        session = self.start_chat()
        self.service.send(session, "one")
        version = self.service.snapshot(session)["version"]
        self.service.send(session, "two")
        self.service.send(session, "three", ["/home/deck/notes.txt"])
        waiting = self.service.snapshot(session, version)
        self.assertEqual(waiting["queued"], {"text": "two\n\nthree", "files": ["/home/deck/notes.txt"], "failed": False})
        self.assertEqual(self.prompts(), ["one"])
        # The panel is closed: the message is sent all the same, and dsh stops after its turn.
        self.service.release()
        FakeDsh.instances[-1].prompt().set_result({"stopReason": "end_turn"})
        self.assertTrue(self.service.snapshot(session)["busy"])
        self.join("dsh-queued")
        self.assertEqual(self.prompts(), ["one", "two\n\nthree"])
        self.assertIsNone(self.service.snapshot(session)["queued"])
        FakeDsh.instances[-1].prompt().set_result({"stopReason": "end_turn"})
        self.join_release()
        self.assertFalse(FakeDsh.instances[-1].alive)

    def test_a_queued_message_stays_in_sight_until_the_chat_shows_it(self):
        session = self.start_chat()
        self.service.send(session, "one")
        self.service.send(session, "two")
        self.service.restart()  # dsh starts again before it can take the message.
        seen = []
        start = self.service._ensure_live
        def starting(*args):
            seen.append(self.service.snapshot(session)["queued"]["text"])
            self.service.send(session, "three")
            seen.append(self.service.snapshot(session)["queued"]["text"])
            return start(*args)
        self.service._ensure_live = starting
        FakeDsh.instances[-1].prompt().set_result({"stopReason": "end_turn"})
        self.join("dsh-queued")
        self.assertEqual(seen, ["two", "two\n\nthree"])
        snapshot = self.service.snapshot(session)
        self.assertEqual(snapshot["queued"]["text"], "three")
        self.assertEqual([item["text"] for item in snapshot["items"] if item["kind"] == "user"], ["one", "two"])

    def test_a_queued_message_survives_the_plugin_ending(self):
        session = self.start_chat()
        self.service.send(session, "one")
        self.service.send(session, "two", ["/home/deck/notes.txt"])
        reopened = chat.ChatService(FakeDsh, self.chats_dir)
        self.assertEqual(reopened.snapshot(session)["queued"],
                         {"text": "two", "files": ["/home/deck/notes.txt"], "failed": True})
        self.assertNotIn("queued", reopened.list()[0])
        reopened.unqueue(session)
        self.assertIsNone(chat.ChatService(FakeDsh, self.chats_dir).snapshot(session)["queued"])

    def test_stopping_a_turn_sends_what_was_added_to_it(self):
        session = self.start_chat()
        self.service.send(session, "one")
        self.service.send(session, "two")
        self.service.cancel(session)
        FakeDsh.instances[-1].prompt().set_result({"stopReason": "cancelled"})
        self.join("dsh-queued")
        self.assertEqual(self.prompts(), ["one", "two"])

    def test_a_queued_message_can_be_taken_back(self):
        session = self.start_chat()
        self.service.send(session, "one")
        self.service.send(session, "two")
        self.assertEqual(self.service.unqueue(session)["text"], "two")
        self.assertIsNone(self.service.unqueue(session))
        FakeDsh.instances[-1].prompt().set_result({"stopReason": "end_turn"})
        self.assertFalse(self.service.snapshot(session)["busy"])
        self.assertEqual(self.prompts(), ["one"])

    def test_a_queued_message_stays_when_it_cannot_be_sent(self):
        session = self.start_chat()
        self.service.send(session, "one")
        self.service.send(session, "two")
        FakeDsh.instances[-1].prompt().set_exception(RuntimeError("network down"))
        snapshot = self.service.snapshot(session)
        self.assertEqual((snapshot["busy"], snapshot["queued"]["text"], snapshot["queued"]["failed"]), (False, "two", True))
        self.service.unqueue(session)
        self.service.send(session, "three")
        self.service.send(session, "four")
        FakeDsh.instances[-1].alive = False
        self.service._spawn = None  # dsh cannot start again
        FakeDsh.instances[-1].prompt().set_result({"stopReason": "end_turn"})
        self.join("dsh-queued")
        snapshot = self.service.snapshot(session)
        self.assertEqual((snapshot["busy"], snapshot["queued"]["text"], snapshot["queued"]["failed"]), (False, "four", True))

    def test_settings_changed_during_a_turn_apply_when_it_ends(self):
        session = self.start_chat()
        self.service.send(session, "one")
        first = FakeDsh.instances[-1]
        plugin_settings.save({"default_permission": "read-only"})
        self.service.restart()
        self.assertTrue(first.alive)
        first.prompt().set_result({"stopReason": "end_turn"})
        self.join("dsh-restart")
        self.assertFalse(first.alive)
        self.service.new()
        self.assertEqual(self.service.list()[0]["preset"], "read-only")

    def test_settings_changed_during_a_turn_apply_to_the_message_queued_after_it(self):
        session = self.start_chat()
        self.service.send(session, "one")
        first = FakeDsh.instances[-1]
        self.service.restart()
        self.service.send(session, "two")
        first.prompt().set_result({"stopReason": "end_turn"})
        self.join("dsh-queued")
        self.assertFalse(first.alive)
        # The stopped dsh reports its exit late; the chat it no longer runs stays busy.
        first.exit_client(0, "")
        self.assertTrue(self.service.snapshot(session)["busy"])
        self.assertEqual([method for method, _, _ in FakeDsh.instances[-1].requests], ["session/resume", "session/prompt"])

    def test_rename_and_star_stay_in_the_plugin_and_delete_also_removes_what_dsh_kept(self):
        session = self.start_chat()
        self.service.update(session, {"title": "  Battery tips ", "starred": True})
        meta = self.service.list()[0]
        self.assertEqual((meta["title"], meta["starred"]), ("Battery tips", True))
        with self.assertRaises(chat.ChatError):
            self.service.update(session, {"cwd": "/"})
        log = paths.DSH_HOME / "sessions" / "--home-deck-DeckyDSH--" / session
        other = paths.DSH_HOME / "sessions" / "--home-deck-DeckyDSH--" / "another"
        cache = paths.DSH_HOME / "storages" / "session_projcache" / "sessions" / f"{session}.json"
        for folder in (log, other, cache.parent):
            folder.mkdir(parents=True)
        (log / "session.v4.jsonl.zstd").write_bytes(b"log")
        cache.write_text("{}", encoding="utf-8")
        self.service.delete(session)
        self.assertEqual(self.service.list(), [])
        self.assertFalse((self.chats_dir / f"{session}.json").exists())
        self.assertEqual(FakeDsh.instances[-1].requests[-1][0], "session/close")
        self.assertEqual((log.exists(), cache.exists(), other.exists()), (False, False, True))
        # dsh writes the summary once more after closing; the next start clears what has no log.
        cache.write_text("{}", encoding="utf-8")
        self.service.stop()
        self.start_chat()
        # So does it clear a session no chat belongs to.
        self.assertEqual((cache.exists(), other.exists()), (False, False))

    def leave(self, session, text, picture=None):
        """What dsh keeps of a session: a log and a picture the agent looked at."""
        folder = paths.DSH_HOME / "sessions" / "--home-deck-DeckyDSH--" / session
        folder.mkdir(parents=True)
        (folder / "session.v4.jsonl").write_text(text, encoding="utf-8")
        if picture is None:
            return folder
        stored = paths.DSH_HOME / "attachments" / "v1" / "objects" / picture[:2] / picture
        stored.parent.mkdir(parents=True)
        stored.write_bytes(b"png")
        return folder, stored

    def test_pictures_and_records_of_deleted_chats_go_once_the_panel_is_closed(self):
        workspace = Path(tempfile.mkdtemp())
        plugin_settings.save({"workspace": str(workspace)})
        used, unused = "a" * 64, "b" * 64
        shots = {name: workspace / "screenshots" / name for name in (
            "screen-20261201-101010.png", "screen-20261202-101010.png", "screen-20261203-101010.png", "my-map.png")}
        (workspace / "screenshots").mkdir()
        session = self.start_chat()
        self.service.send(session, "look")
        FakeDsh.instances[-1].prompt().set_result({"stopReason": "end_turn"})
        for name, path in shots.items():
            path.write_bytes(b"png")
            if name != "screen-20261203-101010.png":
                os.utime(path, (0, 0))
        folder, stored = self.leave(session, f"sha256:{used} screen-20261201-101010.png child", used)
        child = self.leave("child", "")
        orphan, orphan_picture = self.leave("orphan", f"sha256:{unused}", unused)
        self.service.release()
        time.sleep(0.3)
        self.assertFalse(orphan.exists() or orphan_picture.exists())
        self.assertTrue(folder.exists() and stored.exists() and child.exists())
        # Kept: one a chat uses, one just taken, and a picture that is the player's own.
        self.assertEqual([path.exists() for path in shots.values()], [True, False, True, True])

    def test_nothing_goes_while_a_needed_log_cannot_be_read(self):
        session = self.start_chat()
        folder = self.leave(session, "")
        (folder / "session.v4.jsonl.zstd").write_bytes(b"not zstd")
        orphan, picture = self.leave("orphan", "", "c" * 64)
        self.service.stop()
        self.start_chat()
        self.assertTrue(folder.exists() and orphan.exists() and picture.exists())

    def test_clearing_deletes_every_chat_and_picture_but_not_while_one_runs(self):
        workspace = Path(tempfile.mkdtemp())
        plugin_settings.save({"workspace": str(workspace)})
        (workspace / "screenshots").mkdir()
        shot, own = workspace / "screenshots" / "screen-20261201-101010.png", workspace / "screenshots" / "my-map.png"
        shot.write_bytes(b"png")
        own.write_bytes(b"png")
        session = self.start_chat()
        folder, picture = self.leave(session, "", "d" * 64)
        self.service.send(session, "hi")
        with self.assertRaises(chat.ChatError) as refused:
            self.service.clear()
        self.assertEqual(refused.exception.code, "chats_busy")
        FakeDsh.instances[-1].prompt().set_result({"stopReason": "end_turn"})
        self.service.clear()
        self.assertFalse(FakeDsh.instances[-1].alive)
        self.assertEqual((self.service.list(), [path.name for path in self.chats_dir.iterdir()]), ([], ["index.json"]))
        self.assertEqual([path.exists() for path in (folder, picture, shot, own)], [False, False, False, True])
        self.assertNotEqual(self.start_chat(), session)

    def test_an_approval_shows_the_whole_request_until_it_is_answered(self):
        session = self.start_chat()
        self.service.send(session, "clean up")
        dsh = FakeDsh.instances[-1]
        command = "echo " + "x" * 1000 + "; rm -rf ~/Games"
        dsh.update(session, sessionUpdate="tool_call", toolCallId="t1", title="bash",
                   rawInput={"description": "tidy", "command": command})
        dsh.ask_client(7, "session/request_permission", {"sessionId": session, "toolCall": {"toolCallId": "t1"}})
        item = self.service.snapshot(session)["items"][-1]
        self.assertEqual((item["input"], item["cut"]), (command + "\ndescription: tidy", 0))
        self.service.answer(session, item["request"], False)
        self.assertNotIn("input", self.service.snapshot(session)["items"][-1])
        # What a file would be written with is part of the request, and a cut one says so.
        content = "y" * chat.REQUEST_LIMIT
        dsh.update(session, sessionUpdate="tool_call", toolCallId="t2", title="write",
                   rawInput={"content": content, "file_path": "/a"})
        dsh.ask_client(8, "session/request_permission", {"sessionId": session, "toolCall": {"toolCallId": "t2"}})
        item = self.service.snapshot(session)["items"][-1]
        self.assertTrue(item["input"].startswith("/a\ncontent: yyy"))
        self.assertEqual(item["cut"], len("/a\ncontent: "))

    def write_totals(self, session, uncached, output, cached, turn_open=False):
        path = paths.DSH_HOME / "storages" / "session_projcache" / "sessions" / f"{session}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"record": {"rows": {
            "turnBoundary": {"val": {"openTurnStartSeq": 3 if turn_open else None}},
            "tokenUsage": {"val": {"totals": {"uncachedInputTokens": uncached, "outputTokens": output,
                                              "cacheReadTokens": cached, "cacheWriteTokens": 0}}}}}}), encoding="utf-8")

    def test_every_turn_says_how_many_tokens_it_used(self):
        session = self.start_chat()

        def turn(*totals):
            self.service.send(session, "hi")
            self.write_totals(session, *totals, turn_open=True)
            FakeDsh.instances[-1].prompt().set_result({"stopReason": "end_turn"})
            time.sleep(0.15)
            self.assertNotIn("tokens", self.service.snapshot(session)["items"][-1])
            self.write_totals(session, *totals)
            time.sleep(0.3)
            return self.service.snapshot(session)["items"][-1]["tokens"]
        self.assertEqual(turn(400, 50, 600), {"total": 1050, "cached": 600})
        self.assertEqual(turn(500, 60, 1600), {"total": 1110, "cached": 1000})
        saved = json.loads((self.chats_dir / f"{session}.json").read_text(encoding="utf-8"))
        self.assertEqual(saved[-1]["tokens"]["total"], 1110)

    def test_a_running_turn_says_when_it_started(self):
        session = self.start_chat()
        self.assertIsNone(self.service.snapshot(session)["started"])
        self.service.send(session, "hello")
        self.assertGreater(self.service.snapshot(session)["started"], 0)
        FakeDsh.instances[-1].prompt().set_result({"stopReason": "end_turn"})
        self.assertIsNone(self.service.snapshot(session)["started"])

    def test_stop_ends_dsh_when_the_turn_left_background_jobs(self):
        session = self.start_chat()
        self.service.send(session, "sleep in the background")
        dsh = FakeDsh.instances[-1]
        dsh.update(session, sessionUpdate="tool_call", toolCallId="t1", title="bash",
                   rawInput={"command": "sleep 90", "run_in_background": True})
        self.service.cancel(session)
        self.assertEqual(dsh.notifications, [("session/cancel", {"sessionId": session})])
        dsh.prompt().set_result({"stopReason": "cancelled"})
        for thread in [t for t in __import__("threading").enumerate() if t.name == "dsh-restart"]:
            thread.join(2)
        self.assertFalse(dsh.alive)

    def join_release(self):
        for thread in [t for t in __import__("threading").enumerate() if t.name == "dsh-release"]:
            thread.join(2)

    def test_closing_the_panel_stops_dsh_and_the_next_message_resumes_the_chat(self):
        session = self.start_chat()
        first = FakeDsh.instances[-1]
        self.service.release()
        self.assertTrue(first.alive)
        self.join_release()
        self.assertFalse(first.alive)
        self.service.send(session, "again")
        methods = [method for method, _, _ in FakeDsh.instances[-1].requests]
        self.assertIsNot(FakeDsh.instances[-1], first)
        self.assertEqual(methods, ["session/resume", "session/prompt"])

    def test_a_new_chat_is_not_made_while_an_empty_one_is_there(self):
        first = self.start_chat()
        self.assertEqual(self.start_chat(), first)
        self.service.send(first, "hello")
        second = self.start_chat()
        self.assertNotEqual(second, first)
        # Empty chats left by an earlier version go; a named one stays.
        for name in ("old1", "old2"):
            self.service._chats[name] = chat.Chat({"id": name, "title": "", "cwd": "/elsewhere", "updated": 1})
        self.service._chats["named"] = chat.Chat({"id": "named", "title": "Mine", "cwd": "/elsewhere", "updated": 1})
        self.assertEqual(self.start_chat(), second)
        self.assertEqual({meta["id"] for meta in self.service.list()}, {first, second, "named"})

    def test_an_empty_chat_with_another_approval_mode_is_not_used_again(self):
        first = self.start_chat()
        plugin_settings.save({"default_permission": "danger-full-access", "risk_accepted": True})
        self.service.restart()
        second = self.service.new()
        self.assertEqual((second["preset"], second["id"] == first), ("danger-full-access", False))
        self.assertEqual([meta["id"] for meta in self.service.list()], [second["id"]])

    def test_a_chat_dsh_cannot_load_goes_on_in_a_new_session(self):
        session = self.start_chat()
        self.service.send(session, "my save is on the SD card")
        dsh = FakeDsh.instances[-1]
        dsh.update(session, sessionUpdate="agent_message_chunk", messageId="m1", content={"type": "text", "text": "Noted."})
        dsh.prompt().set_result({"stopReason": "end_turn"})
        self.service.stop()
        FakeDsh.lost = {session}
        self.service.send(session, "where is it?")
        dsh = FakeDsh.instances[-1]
        self.assertEqual([method for method, _, _ in dsh.requests], ["session/resume", "session/new", "session/prompt"])
        sent = dsh.requests[-1][1]
        replacement = sent["sessionId"]
        self.assertNotEqual(replacement, session)
        self.assertIn("Player: my save is on the SD card\n\nYou: Noted.", sent["prompt"][0]["text"])
        self.assertEqual(sent["prompt"][1]["text"], "where is it?")
        # The answer of the new session lands in the same chat, which shows what happened.
        dsh.update(replacement, sessionUpdate="agent_message_chunk", messageId="m2", content={"type": "text", "text": "On the card."})
        dsh.prompt().set_result({"stopReason": "end_turn"})
        items = self.service.snapshot(session)["items"]
        self.assertEqual([item.get("code") or item["kind"] for item in items],
                         ["user", "assistant", "end_turn", "memory_lost", "user", "assistant", "end_turn"])
        # The background goes along once, and the new session is the one resumed from now on.
        self.service.send(session, "thanks")
        self.assertEqual([part["text"] for part in dsh.requests[-1][1]["prompt"]], ["thanks"])
        dsh.prompt().set_result({"stopReason": "end_turn"})
        self.service.stop()
        again = chat.ChatService(FakeDsh, self.chats_dir, release_delay=0.05)
        again.prepare(session)
        self.assertEqual(FakeDsh.instances[-1].requests[-1][1]["sessionId"], replacement)

    def test_dsh_going_away_while_loading_a_chat_does_not_replace_its_session(self):
        session = self.start_chat()
        self.service.send(session, "hello")
        FakeDsh.instances[-1].prompt().set_result({"stopReason": "end_turn"})
        self.service.stop()

        def gone(fake, method, params):
            future = concurrent.futures.Future()
            future.set_exception(acp.AcpError("dsh exited"))
            return future
        with unittest.mock.patch.object(FakeDsh, "request", gone), self.assertRaises(chat.ChatError):
            self.service.send(session, "again")
        self.assertNotIn("session", self.service.list()[0])

    def test_a_background_job_keeps_dsh_until_it_ends(self):
        session = self.start_chat()
        self.service.send(session, "copy the game")
        dsh = FakeDsh.instances[-1]
        dsh.has_jobs = True
        dsh.prompt().set_result({"stopReason": "end_turn"})
        self.service.release()
        time.sleep(0.2)
        self.assertTrue(dsh.alive)
        # A changed setting waits for the job too; a new chat, which must follow it, does not.
        self.service.restart()
        self.assertTrue(dsh.alive)
        # dsh answers the job's end by itself and says nothing until the answer is whole.
        dsh.has_jobs = False
        time.sleep(0.2)
        self.assertTrue(dsh.alive)
        dsh.update(session, sessionUpdate="agent_message_chunk", messageId="m9", content={"type": "text", "text": "Copied."})
        time.sleep(0.3)
        self.assertFalse(dsh.alive)

    def test_an_answer_that_never_comes_does_not_hold_dsh_for_good(self):
        session = self.start_chat()
        self.service.send(session, "copy the game")
        dsh = FakeDsh.instances[-1]
        dsh.has_jobs = True
        dsh.prompt().set_result({"stopReason": "end_turn"})
        dsh.has_jobs = False
        with unittest.mock.patch.object(chat, "ANSWER_LIMIT", 0.2):
            self.service.release()
            time.sleep(0.1)
            self.assertTrue(dsh.alive)
            time.sleep(0.4)
        self.assertFalse(dsh.alive)

    def test_an_approval_outside_a_turn_keeps_dsh_and_expires_with_it(self):
        session = self.start_chat()
        dsh = FakeDsh.instances[-1]
        dsh.ask_client(7, "session/request_permission", {"sessionId": session, "toolCall": {"toolCallId": "t1"}})
        self.service.release()
        time.sleep(0.2)
        self.assertTrue(dsh.alive)
        with unittest.mock.patch.object(chat, "JOBS_LIMIT", 0.1):
            time.sleep(0.3)
        self.assertFalse(dsh.alive)
        item = self.service.snapshot(session)["items"][-1]
        self.assertEqual(item["state"], "cancelled")
        with self.assertRaises(chat.ChatError):
            self.service.answer(session, item["request"], True)
        # One saved open by an earlier version is closed too.
        (self.chats_dir / f"{session}.json").write_text(json.dumps([dict(item, state="pending")]), encoding="utf-8")
        reopened = chat.ChatService(FakeDsh, self.chats_dir)
        self.assertEqual(reopened.snapshot(session)["items"][-1]["state"], "cancelled")

    def test_an_answer_dsh_no_longer_hears_is_not_shown_as_given(self):
        session = self.start_chat()
        dsh = FakeDsh.instances[-1]
        dsh.ask_client(7, "session/request_permission", {"sessionId": session, "toolCall": {"toolCallId": "t1"}})
        dsh.respond = unittest.mock.Mock(side_effect=BrokenPipeError)
        self.service.answer(session, "7", True)
        self.assertEqual(self.service.snapshot(session)["items"][-1]["state"], "cancelled")

    def test_a_new_chat_follows_changed_settings_even_while_a_job_runs(self):
        session = self.start_chat()
        self.service.send(session, "copy the game")
        dsh = FakeDsh.instances[-1]
        dsh.has_jobs = True
        dsh.prompt().set_result({"stopReason": "end_turn"})
        self.service.restart()
        self.start_chat()
        self.assertFalse(dsh.alive)

    def test_a_job_that_never_ends_does_not_hold_dsh_for_good(self):
        self.start_chat()
        dsh = FakeDsh.instances[-1]
        dsh.has_jobs = True
        with unittest.mock.patch.object(chat, "JOBS_LIMIT", 0.1):
            self.service.release()
            time.sleep(0.4)
        self.assertFalse(dsh.alive)

    def test_what_dsh_says_when_a_job_ended_is_saved_and_announced(self):
        heard = []
        self.service._on_reply = lambda *args: heard.append(args)
        session = self.start_chat()
        self.service.send(session, "copy the game")
        dsh = FakeDsh.instances[-1]
        dsh.prompt().set_result({"stopReason": "end_turn"})
        heard.clear()
        dsh.update(session, sessionUpdate="agent_message_chunk", messageId="m9", content={"type": "text", "text": "Copied."})
        time.sleep(0.2)
        self.assertEqual(heard, [("copy the game", "Copied.", False, session)])
        saved = json.loads((self.chats_dir / f"{session}.json").read_text(encoding="utf-8"))
        self.assertEqual(saved[-1]["text"], "Copied.")

    def test_a_message_sent_after_the_panel_closed_still_lets_dsh_stop(self):
        session = self.start_chat()
        self.service.prepare(session)
        self.service.release()
        self.service.send(session, "hello")  # The words were still being recognized.
        dsh = FakeDsh.instances[-1]
        time.sleep(0.2)
        self.assertTrue(dsh.alive)
        dsh.prompt().set_result({"stopReason": "end_turn"})
        self.join_release()
        self.assertFalse(dsh.alive)
        # So does one that starts dsh again.
        self.service.send(session, "again")
        self.assertIsNot(FakeDsh.instances[-1], dsh)
        FakeDsh.instances[-1].prompt().set_result({"stopReason": "end_turn"})
        self.join_release()
        self.assertFalse(FakeDsh.instances[-1].alive)

    def test_a_full_disk_leaves_the_chat_usable(self):
        session = self.start_chat()
        full = OSError(errno.ENOSPC, "No space left on device")
        with unittest.mock.patch.object(chat, "_write_json", side_effect=full):
            result = asyncio.run(main._chat_call(self.service.send, session, "free some space"))
            self.assertEqual((result["ok"], result["error"]), (False, "disk_full"))
        # The panel keeps the message to send again, so the chat does not have it.
        snapshot = self.service.snapshot(session)
        self.assertEqual((snapshot["busy"], snapshot["items"], snapshot["title"], self.prompts()), (False, [], "", []))
        self.service.send(session, "one")
        with unittest.mock.patch.object(chat, "_write_json", side_effect=full):
            self.service.send(session, "two")
            FakeDsh.instances[-1].prompt().set_result({"stopReason": "end_turn"})
            self.join("dsh-queued")
        snapshot = self.service.snapshot(session)
        self.assertEqual((snapshot["busy"], snapshot["queued"]["text"], snapshot["queued"]["failed"]), (False, "two", True))
        self.assertEqual([item["text"] for item in snapshot["items"] if item["kind"] == "user"], ["one"])
        self.service.release()
        self.join_release()
        self.assertFalse(FakeDsh.instances[-1].alive)
        # The same when dsh first has to start, which writes its files.
        with unittest.mock.patch.object(Path, "write_text", side_effect=full):
            result = asyncio.run(main._chat_call(self.service.send, session, "three"))
        self.assertEqual((result["error"], self.service.snapshot(session)["busy"]), ("disk_full", False))
        self.service.delete(session)

    def test_closing_the_panel_during_a_reply_stops_dsh_after_it(self):
        session = self.start_chat()
        self.service.send(session, "hello")
        dsh = FakeDsh.instances[-1]
        self.service.release()
        self.assertTrue(dsh.alive)
        dsh.prompt().set_result({"stopReason": "end_turn"})
        self.join_release()
        self.assertFalse(dsh.alive)

    def test_a_finished_reply_is_announced(self):
        heard = []
        self.service._on_reply = lambda title, reply, failed, chat_id: heard.append((reply, failed, chat_id))
        session = self.start_chat()
        self.service.send(session, "hello")
        FakeDsh.instances[-1].prompt().set_result({"stopReason": "end_turn"})
        self.assertEqual(heard, [("", False, session)])
        self.assertFalse(plugin_settings.load()["notify_on_reply"])

    def test_reopening_the_panel_within_the_minute_keeps_dsh(self):
        session = self.start_chat()
        dsh = FakeDsh.instances[-1]
        self.service.release()
        self.service.prepare(session)
        self.join_release()
        self.assertTrue(dsh.alive)

    def test_reopening_the_panel_during_a_reply_keeps_dsh(self):
        session = self.start_chat()
        self.service.send(session, "hello")
        dsh = FakeDsh.instances[-1]
        self.service.release()
        self.service.prepare(session)
        dsh.prompt().set_result({"stopReason": "end_turn"})
        self.join_release()
        self.assertTrue(dsh.alive)

    def test_attached_files_go_to_dsh_as_links(self):
        session = self.start_chat()
        self.service.send(session, "", ["/home/deck/notes.txt"])
        prompt = next(params for method, params, _ in FakeDsh.instances[-1].requests if method == "session/prompt")["prompt"]
        self.assertEqual(prompt, [{"type": "resource_link", "uri": "file:///home/deck/notes.txt", "name": "notes.txt"}])
        self.assertEqual(self.service.list()[0]["title"], "notes.txt")

    def test_profile_patch_carries_the_approval_default_and_never_uploads_logs(self):
        values = dict(plugin_settings.DEFAULTS, default_permission="danger-full-access")
        patch = chat.profile_patch(values)
        self.assertIn("defaultPreset: danger-full-access", patch)
        self.assertIn("danger-full-access: {sandbox: danger-full-access, approval: never}", patch)
        self.assertIn("- id: session-log-deepseek\n  disabled: true", patch)
        self.assertIn('- id: system-prompt\n  config:\n    personaPrefix: "You are DeckyDSH', patch)

    def test_writable_folders_restate_the_sandbox_row(self):
        self.assertNotIn("sandbox-policy", chat.profile_patch(dict(plugin_settings.DEFAULTS)))
        patch = chat.profile_patch(dict(plugin_settings.DEFAULTS, writable_dirs=["/run/media/sd/Games"]))
        self.assertIn("- id: sandbox-policy\n  config:\n    mode: !!js process.env.DSH_PERMISSION_MODE ?? 'workspace-write'\n"
                      "    workspaceRoot: !!js process.cwd()\n"
                      '    additionalWritableRoots: ["/run/media/sd/Games"]', patch)

    def test_read_only_is_a_preset_new_chats_can_start_with(self):
        self.assertIn("defaultPreset: read-only", chat.profile_patch(dict(plugin_settings.DEFAULTS, default_permission="read-only")))

    def test_model_and_effort_values_are_read_from_config_options(self):
        options = [
            {"id": "model", "currentValue": '["deepseek-official","deepseek-flash"]', "options": [
                {"group": "deepseek-official", "options": [
                    {"value": '["deepseek-official","deepseek-flash"]', "name": "DeepSeek-V4.1-Flash"},
                    {"value": '["deepseek-official","deepseek-v4-pro"]', "name": "DeepSeek-V4-Pro"}]}]},
            {"id": "reasoning_effort", "currentValue": "high", "options": [
                {"value": "off", "name": "Off"}, {"value": "high", "name": "High"}]},
        ]
        self.assertEqual(chat.model_value(options, "deepseek", "deepseek-v4-pro"), '["deepseek-official","deepseek-v4-pro"]')
        self.assertIsNone(chat.model_value(options, "openai", "gpt-5"))
        self.assertEqual(chat.efforts(options), {"options": [{"value": "off", "name": "Off"}, {"value": "high", "name": "High"}],
                                                 "current": "high"})
        self.assertEqual(chat.efforts(options[:1]), {"options": [], "current": None})

    def test_a_model_dsh_does_not_offer_needs_a_restart_which_waits_for_turns_and_jobs(self):
        def option(*models):
            return [{"id": "model", "currentValue": models[0], "options": [{"value": model, "name": model} for model in models]}]
        flash, pro = '["deepseek-official","deepseek-flash"]', '["deepseek-official","deepseek-v4-pro"]'
        session = self.start_chat()
        dsh = FakeDsh.instances[-1]
        self.service._options[session] = option(flash, pro)
        switched = concurrent.futures.Future()
        switched.set_result({"configOptions": option(pro, flash)})
        with unittest.mock.patch.object(dsh, "request", return_value=switched) as request:
            plugin_settings.save({"model": "deepseek-v4-pro"})
            self.service.apply_model()
        self.assertEqual(request.call_args.args[0], "session/set_config_option")
        self.assertTrue(dsh.alive)
        self.service.send(session, "copy the game")
        plugin_settings.save({"provider": "openrouter", "model": "anthropic/claude-sonnet-4.5"})
        self.service.apply_model()
        self.assertTrue(dsh.alive)
        dsh.has_jobs = True
        dsh.prompt().set_result({"stopReason": "end_turn"})
        self.join("dsh-restart")
        self.start_chat()
        self.assertTrue(dsh.alive)
        dsh.has_jobs = False
        dsh.update(session, sessionUpdate="agent_message_chunk", messageId="m9", content={"type": "text", "text": "Copied."})
        time.sleep(0.2)
        self.service.send(session, "thanks")
        self.assertFalse(dsh.alive)
        self.assertIn("provider: openrouter", chat.PATCH_FILE.read_text(encoding="utf-8"))

    def test_a_model_chosen_while_no_chat_is_open_reaches_the_next_one(self):
        self.service.delete(self.start_chat())
        dsh = FakeDsh.instances[-1]
        plugin_settings.save({"provider": "openrouter", "model": "openai/gpt-5"})
        self.service.apply_model()
        self.start_chat()
        self.assertFalse(dsh.alive)
        self.assertIn("provider: openrouter", chat.PATCH_FILE.read_text(encoding="utf-8"))

    def test_dsh_knows_the_models_the_chats_are_on(self):
        value = '["openrouter","anthropic/claude-sonnet-4.5"]'
        session = self.start_chat()
        options = [{"id": "model", "currentValue": value, "options": [{"value": value, "name": "Claude"}]}]
        self.assertTrue(chat.note_model(self.service._chats[session].meta, options))
        self.assertFalse(chat.note_model(self.service._chats[session].meta, options))
        self.service.update(session, {"starred": True})
        plugin_settings.save({"provider": "openrouter", "model": "openai/gpt-5"})
        chat.ChatService(FakeDsh, self.chats_dir).prepare(session)
        patch = chat.PATCH_FILE.read_text(encoding="utf-8")
        self.assertIn('          - id: "openai/gpt-5"\n          - id: "anthropic/claude-sonnet-4.5"\n', patch)
        plugin_settings.save({"provider": "deepseek", "model": "deepseek-flash"})
        chat.ChatService(FakeDsh, self.chats_dir).prepare(session)
        patch = chat.PATCH_FILE.read_text(encoding="utf-8")
        self.assertIn('      openrouter:\n        apiKeyEnv: OPENROUTER_API_KEY\n        models:\n'
                      '          - id: "anthropic/claude-sonnet-4.5"\n', patch)
        self.assertIn("- id: acp\n  config:\n    provider: deepseek-official\n    model: deepseek-flash\n", patch)

    def test_new_chats_use_the_model_chosen_in_settings_flash_by_default(self):
        self.assertIn("    model: deepseek-flash\n", chat.profile_patch(dict(plugin_settings.DEFAULTS)))
        self.assertIn("    model: deepseek-v4-pro\n", chat.profile_patch(dict(plugin_settings.DEFAULTS, model="deepseek-v4-pro")))
        self.assertIn("    model: deepseek-flash\n", chat.profile_patch(dict(plugin_settings.DEFAULTS, model="gpt")))
        with self.assertRaises(ValueError):
            plugin_settings.save({"model": "gpt"})

    def test_other_providers_run_through_the_pi_ai_route(self):
        patch = chat.profile_patch(dict(plugin_settings.DEFAULTS, provider="openrouter", model="anthropic/claude-sonnet-4.5"))
        self.assertIn('- id: llm-pi-ai\n  config:\n    providers:\n      openrouter:\n        apiKeyEnv: OPENROUTER_API_KEY\n'
                      '        models:\n          - id: "anthropic/claude-sonnet-4.5"\n', patch)
        self.assertIn('- id: acp\n  config:\n    provider: openrouter\n    model: "anthropic/claude-sonnet-4.5"\n', patch)
        self.assertIn('- id: agent-default-model\n  config:\n    provider: openrouter\n', patch)
        self.assertNotIn("deepseek-official", patch)
        providers.store_models("openai", [{"id": "gpt-5", "vision": True}, {"id": "o3-mini", "vision": False}])
        self.addCleanup(providers.models_file().unlink, missing_ok=True)
        sees = chat.profile_patch(dict(plugin_settings.DEFAULTS, provider="openai", model="gpt-5"))
        self.assertIn('          - id: "gpt-5"\n            input: [text, image]\n', sees)
        blind = chat.profile_patch(dict(plugin_settings.DEFAULTS, provider="openai", model="o3-mini"))
        self.assertIn('          - id: "o3-mini"\n            input: [text]\n', blind)
        # An unknown provider falls back to DeepSeek rather than starting a broken dsh.
        self.assertIn("provider: deepseek-official", chat.profile_patch(dict(plugin_settings.DEFAULTS, provider="nope", model="x")))

    def test_dsh_starts_with_the_skills_and_device_instructions(self):
        self.start_chat()
        dsh = FakeDsh.instances[-1]
        self.assertEqual(dsh.env["DSH_BUNDLED_SKILL_DIR"], str(agent_context.ACTIVE_SKILLS_DIR))
        self.assertTrue((agent_context.ACTIVE_SKILLS_DIR / "steam" / "SKILL.md").is_file())
        workspace = plugin_settings.load()["workspace"]
        self.assertEqual(dsh.env["DSH_SCREENSHOT_DIR"], str(Path(workspace) / "screenshots"))
        self.assertEqual(dsh.env["DSH_ACTIVITY_DIR"], str(paths.ACTIVITY_DIR))
        instructions = agent_context.INSTRUCTIONS_FILE.read_text(encoding="utf-8")
        self.assertIn("`steam`", instructions)
        self.assertIn(plugin_settings.load()["workspace"], instructions)
        self.assertNotIn("{device}", instructions)

    def test_skills_turned_off_in_settings_are_not_given_to_dsh(self):
        plugin_settings.save({"disabled_skills": ["steam", "game-tweaks"]})
        self.start_chat()
        active = sorted(p.name for p in agent_context.ACTIVE_SKILLS_DIR.iterdir())
        self.assertNotIn("steam", active)
        self.assertIn("game-files", active)
        instructions = agent_context.INSTRUCTIONS_FILE.read_text(encoding="utf-8")
        self.assertNotIn("- `game-tweaks`:", instructions)
        self.assertIn("- `game-files`:", instructions)

    def test_every_chat_starts_in_caveman_mode_until_the_skill_is_turned_off(self):
        self.start_chat()
        self.assertIn("Caveman mode is on for every chat", agent_context.INSTRUCTIONS_FILE.read_text(encoding="utf-8"))
        plugin_settings.save({"disabled_skills": ["caveman"]})
        self.service.stop()
        self.start_chat()
        instructions = agent_context.INSTRUCTIONS_FILE.read_text(encoding="utf-8")
        self.assertNotIn("Caveman mode", instructions)
        self.assertNotIn("{style}", instructions)


if __name__ == "__main__":
    unittest.main()
