import concurrent.futures
import json
import shutil
import tempfile
import unittest
from pathlib import Path

import agent_context
import api_key
import chat
import paths
import plugin_settings
import providers
import runtime

MANIFEST = runtime.load_manifest()


class FakeDsh:
    """Stands in for acp.AcpProcess; the test plays dsh's side."""

    instances: list["FakeDsh"] = []

    def __init__(self, argv, env, cwd, on_notification, on_request, on_exit):
        self.argv, self.env, self.cwd = argv, env, cwd
        self.notify_client, self.ask_client, self.exit_client = on_notification, on_request, on_exit
        self.requests: list[tuple[str, dict, concurrent.futures.Future]] = []
        self.notifications: list[tuple[str, dict]] = []
        self.responses: list[tuple[object, dict | None]] = []
        self.alive = True
        FakeDsh.instances.append(self)

    def initialize(self, timeout):
        return {"protocolVersion": 1}

    def request(self, method, params):
        future = concurrent.futures.Future()
        if method == "session/new":
            future.set_result({"sessionId": f"s{len(FakeDsh.instances)}"})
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


class ChatTest(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(paths.DATA_DIR, ignore_errors=True)
        shutil.rmtree(paths.SETTINGS_FILE.parent, ignore_errors=True)
        root = paths.runtime_dir(MANIFEST["dsh"])
        root.mkdir(parents=True)
        for key in MANIFEST["assets"]:
            if key == runtime.platform_key():
                runtime.write_marker(root, MANIFEST["assets"][key]["sha256"], MANIFEST["dsh"])
        FakeDsh.instances = []
        self.chats_dir = Path(tempfile.mkdtemp())
        self.service = chat.ChatService(FakeDsh, self.chats_dir, release_delay=0.05)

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

    def test_a_second_message_waits_for_the_first(self):
        session = self.start_chat()
        self.service.send(session, "one")
        with self.assertRaises(chat.ChatError) as raised:
            self.service.send(session, "two")
        self.assertEqual(raised.exception.code, "busy")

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
        kept = cache.with_name("another.json")
        kept.write_text("{}", encoding="utf-8")
        self.service.stop()
        self.start_chat()
        self.assertEqual((cache.exists(), kept.exists()), (False, True))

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
