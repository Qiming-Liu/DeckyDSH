from __future__ import annotations

import asyncio
import errno
import logging
import os
import signal
import subprocess
import sys

sys.path.append(os.path.join(os.path.dirname(__file__), "py_modules"))

import activity  # noqa: E402
import agent_context  # noqa: E402
import api_key  # noqa: E402
import chat  # noqa: E402
import decky  # noqa: E402
import installer  # noqa: E402
import key_handoff  # noqa: E402
import plugin_log  # noqa: E402
import runtime  # noqa: E402
import test_build  # noqa: E402
import plugin_settings  # noqa: E402
import providers  # noqa: E402
import uninstall_cleanup  # noqa: E402
import voice  # noqa: E402

# Decky kills a plugin still running five seconds after asking it to stop.
UNLOAD_WAIT = 3.0
INSTALLER = installer.Installer()
# Decky's event loop, for events sent from the chat's own threads.
LOOP: list[asyncio.AbstractEventLoop] = []


def _announce_reply(title: str, reply: str, failed: bool, session_id: str = "") -> None:
    """Tell the frontend a reply is done, when the player asked for a notification.
    The chat's id lets the notification open that chat."""
    if not LOOP or not plugin_settings.load()["notify_on_reply"]:
        return
    text = " ".join(reply.replace("*", "").replace("`", "").split())
    sent = decky.emit("chat_reply", title, text[:140], failed, session_id)
    if asyncio.iscoroutine(sent):
        asyncio.run_coroutine_threadsafe(sent, LOOP[0])


def _announce_permission(title: str, what: str) -> None:
    """Tell the frontend dsh is waiting for an approval; it notifies while the panel is closed."""
    if not LOOP:
        return
    sent = decky.emit("chat_permission", title, " ".join(what.split())[:140])
    if asyncio.iscoroutine(sent):
        asyncio.run_coroutine_threadsafe(sent, LOOP[0])


CHAT = chat.ChatService(on_reply=_announce_reply, on_permission=_announce_permission)
VOICE_INSTALLER = voice.VoiceInstaller()
RECORDER = voice.Recorder()
LOG = plugin_log.PluginLog(decky.DECKY_PLUGIN_LOG_DIR, "DeckyDSH")
KEY_HANDOFF = key_handoff.KeyHandoff(use=api_key.use, on_saved=CHAT.restart)
# Recording follows the setting; the flag saves reading settings.json on every event.
_RECORDING = [plugin_settings.load()["record_activity"]]
ACTIVITY = activity.ActivityLog(enabled=lambda: _RECORDING[0])


async def _chat_call(function, *args) -> dict:
    """Run a chat request off the event loop; a refusal comes back as data, not an exception."""
    try:
        return {"ok": True, "value": await asyncio.to_thread(function, *args)}
    except chat.ChatError as error:
        decky.logger.warning("chat request failed (%s): %s", error.code, error)
        return {"ok": False, "error": error.code, "detail": str(error)[:300]}
    except OSError as error:
        # Without a text for its code, the player sees the detail.
        code = "disk_full" if error.errno in (errno.ENOSPC, errno.EDQUOT) else "storage"
        decky.logger.warning("chat request failed (%s): %s", code, error)
        return {"ok": False, "error": code, "detail": str(error)[:300]}


async def _voice_call(function, *args) -> dict:
    """Run a voice request off the event loop; a refusal comes back as data, not an exception."""
    try:
        return {"ok": True, "value": await asyncio.to_thread(function, *args)}
    except voice.VoiceError as error:
        decky.logger.warning("voice request failed (%s): %s", error.code, error)
        return {"ok": False, "error": error.code, "detail": str(error)[:300]}


def _check_recorder() -> None:
    """Find the microphone recorder that works here before the player reaches for it."""
    try:
        name = RECORDER.check()
        decky.logger.info("voice recorder: %s", name or "none recorded")
    except Exception:  # noqa: BLE001 - a failed check only means recording picks the first installed recorder
        decky.logger.exception("voice recorder check failed")


# Decky stops a plugin with SIGTERM and then closes its socket. Once the socket
# is closed, Decky's read loop in this process (decky-loader 3.3.1) spins
# without yielding, so neither Decky's own SIGTERM callback nor an await in
# _unload is guaranteed to run before the five-second kill. Stopping therefore
# never waits on the event loop: it runs on this thread, within that limit.
def _stop_background_work() -> None:
    KEY_HANDOFF.stop()
    ACTIVITY.stop()
    CHAT.stop()
    RECORDER.cancel()
    # Both installs are told to stop first, so their waits overlap within UNLOAD_WAIT.
    INSTALLER.cancel()
    VOICE_INSTALLER.cancel()
    if not INSTALLER.close(UNLOAD_WAIT / 2):
        decky.logger.warning("DeckyDSH stopped while the runtime install was still stopping")
    if not VOICE_INSTALLER.close(UNLOAD_WAIT / 2):
        decky.logger.warning("DeckyDSH stopped while the speech recognition install was still stopping")
    # Deletes the runtime and speech recognition if this stop was an uninstall; see uninstall_cleanup.
    uninstall_cleanup.schedule()
    decky.logger.info("DeckyDSH unloaded")
    LOG.detach()


def _terminate(signum, frame):
    # A Python-level handler runs between bytecodes, even while the loop spins.
    _stop_background_work()
    logging.shutdown()
    os._exit(0)


class Plugin:
    """Decky's RPC surface. Each method is a thin call into py_modules."""

    async def get_status(self) -> dict:
        status = runtime.status()
        status["has_api_key"] = api_key.has_key(plugin_settings.load()["provider"])
        # Voice is the only input, so setup is not finished until speech recognition is in.
        speech = voice.status()
        status["voice_supported"] = speech["supported"]
        status["voice_installed"] = speech["installed"]
        status["voice_download_size"] = speech["download_size"]
        status["plugin_version"] = decky.DECKY_PLUGIN_VERSION
        return status

    async def start_install(self) -> dict:
        return INSTALLER.start()

    async def cancel_install(self) -> None:
        INSTALLER.cancel()

    async def get_install_state(self) -> dict:
        return INSTALLER.snapshot()

    async def use_api_key(self, key: str, provider: str = providers.DEEPSEEK) -> str:
        """Check a provider's key and, when it works, save it and switch new chats to it."""
        result = await asyncio.to_thread(api_key.use, key, provider)
        if result == "ok":
            CHAT.restart()
        return result

    async def list_providers(self) -> list:
        """Every provider a key can be added for, with whether one is saved and its models."""
        models = await asyncio.to_thread(providers.load_models)
        keyed = set(await asyncio.to_thread(api_key.keyed))
        return [{"id": provider, "name": spec["name"], "console": spec["console"],
                 "has_key": provider in keyed, "models": models.get(provider, []) if provider in keyed else []}
                for provider, spec in providers.PROVIDERS.items()]

    async def take_screenshot(self) -> dict:
        """The screen for the chat's + menu, as {ok, value: path} or {ok: False, error}."""
        workspace = plugin_settings.load()["workspace"]
        try:
            path = await asyncio.to_thread(agent_context.take_screenshot, workspace)
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as error:
            decky.logger.warning("screenshot failed: %s", error)
            return {"ok": False, "error": "screenshot_failed", "detail": str(error)}
        return {"ok": True, "value": path}

    async def default_model(self, provider: str) -> str | None:
        models = await asyncio.to_thread(providers.load_models)
        return providers.default_model(provider, models.get(provider, []))

    # The phone hand-off for the key step: start shows a QR code, the step polls state.
    async def key_handoff_start(self, language: str = "en", provider: str = providers.DEEPSEEK) -> dict:
        return await asyncio.to_thread(KEY_HANDOFF.start, language, provider)

    async def key_handoff_state(self) -> dict:
        return KEY_HANDOFF.snapshot()

    async def key_handoff_stop(self) -> None:
        KEY_HANDOFF.stop()

    async def test_notice(self) -> str:
        return await asyncio.to_thread(test_build.pending)

    async def acknowledge_test_notice(self) -> None:
        await asyncio.to_thread(test_build.acknowledge)

    async def get_settings(self) -> dict:
        return plugin_settings.load()

    async def save_settings(self, changes: dict) -> dict:
        values = plugin_settings.save(changes)
        _RECORDING[0] = values["record_activity"]
        if not values["record_activity"]:
            await asyncio.to_thread(ACTIVITY.clear)
        # The model and reasoning effort switch the open chats in place where dsh offers
        # them; anything else needs dsh started again with the new settings.
        if set(changes) <= {"provider", "model", "reasoning_effort"}:
            await asyncio.to_thread(CHAT.apply_model)
        else:
            CHAT.restart()
        return values

    async def reasoning_options(self) -> dict:
        return CHAT.reasoning_options()

    async def clear_activity(self) -> None:
        """Settings > Safety: forget the activity record but keep recording."""
        await asyncio.to_thread(ACTIVITY.clear)

    # Settings > Skills: shipped skills are turned off through the settings, the
    # player's own by moving their folder; a change applies from dsh's next start.
    async def skills_list(self) -> list:
        return await asyncio.to_thread(agent_context.list_skills, plugin_settings.load()["disabled_skills"])

    async def skills_set_enabled(self, skill_id: str, source: str, enabled: bool) -> list:
        def change():
            if source == "bundled":
                disabled = set(plugin_settings.load()["disabled_skills"])
                (disabled.discard if enabled else disabled.add)(skill_id)
                plugin_settings.save({"disabled_skills": sorted(disabled)})
            else:
                agent_context.set_user_skill(skill_id, enabled)
            CHAT.restart()
            return agent_context.list_skills(plugin_settings.load()["disabled_skills"])
        return await asyncio.to_thread(change)

    async def skills_add(self, folder: str) -> dict:
        """Copy a skill folder (one with a SKILL.md) into the player's own skills."""
        def add():
            try:
                agent_context.add_user_skill(folder)
            except agent_context.SkillError as error:
                return {"ok": False, "error": error.code}
            CHAT.restart()
            return {"ok": True, "value": agent_context.list_skills(plugin_settings.load()["disabled_skills"])}
        return await asyncio.to_thread(add)

    async def skills_delete(self, skill_id: str) -> list:
        def remove():
            agent_context.delete_user_skill(skill_id)
            CHAT.restart()
            return agent_context.list_skills(plugin_settings.load()["disabled_skills"])
        return await asyncio.to_thread(remove)

    async def activity_record(self, category: str, kind: str, data: dict | None = None) -> bool:
        return await asyncio.to_thread(ACTIVITY.record, category, kind, data)

    async def chat_list(self) -> dict:
        return await _chat_call(CHAT.list)

    async def chat_new(self) -> dict:
        result = await _chat_call(CHAT.new)
        if result["ok"]:
            asyncio.get_running_loop().run_in_executor(None, _check_recorder)
        return result

    async def chat_snapshot(self, session_id: str, version: int) -> dict:
        return await _chat_call(CHAT.snapshot, session_id, version)

    async def chat_prepare(self, session_id: str) -> dict:
        return await _chat_call(CHAT.prepare, session_id)

    async def chat_send(self, session_id: str, text: str, files: list | None = None) -> dict:
        return await _chat_call(CHAT.send, session_id, text, files)

    async def chat_unqueue(self, session_id: str) -> dict:
        return await _chat_call(CHAT.unqueue, session_id)

    async def chat_update(self, session_id: str, changes: dict) -> dict:
        return await _chat_call(CHAT.update, session_id, changes)

    async def chat_delete(self, session_id: str) -> dict:
        return await _chat_call(CHAT.delete, session_id)

    async def chat_clear(self) -> dict:
        """Settings > Safety: delete every chat and screenshot."""
        return await _chat_call(CHAT.clear)

    async def chat_release(self) -> dict:
        return await _chat_call(CHAT.release)

    async def chat_cancel(self, session_id: str) -> dict:
        return await _chat_call(CHAT.cancel, session_id)

    async def chat_answer(self, session_id: str, request_id: str, allow: bool) -> dict:
        return await _chat_call(CHAT.answer, session_id, request_id, allow)

    async def voice_status(self) -> dict:
        state = voice.status()
        state["recording"] = RECORDER.recording()
        return state

    async def voice_install_start(self) -> dict:
        return VOICE_INSTALLER.start()

    async def voice_install_cancel(self) -> None:
        VOICE_INSTALLER.cancel()

    async def voice_install_state(self) -> dict:
        return VOICE_INSTALLER.snapshot()

    async def voice_start(self, language: str = "auto") -> dict:
        return await _voice_call(RECORDER.start, language)

    async def voice_stop(self) -> dict:
        return await _voice_call(RECORDER.stop)

    async def voice_preview(self) -> dict:
        return await _voice_call(RECORDER.preview)

    async def voice_levels(self) -> list:
        return await asyncio.to_thread(RECORDER.levels)

    async def voice_cancel(self) -> None:
        await asyncio.to_thread(RECORDER.cancel)

    async def get_log(self, limit: int = 500) -> list:
        return await asyncio.to_thread(LOG.read, limit)

    async def clear_log(self) -> None:
        await asyncio.to_thread(LOG.clear)

    async def get_log_export_directory(self) -> str:
        return LOG.export_directory(decky.DECKY_USER_HOME)

    async def export_log(self, directory: str) -> str:
        return await asyncio.to_thread(LOG.export, decky.DECKY_USER_HOME, directory)

    async def _main(self):
        # Replaces Decky's event-loop SIGTERM callback; see _stop_background_work.
        signal.signal(signal.SIGTERM, _terminate)
        LOOP[:] = [asyncio.get_running_loop()]
        LOG.attach(decky.logger)
        ACTIVITY.start()
        decky.logger.info("DeckyDSH %s loaded", decky.DECKY_PLUGIN_VERSION)

    async def _unload(self):
        # Used when Decky stops the plugin before _main installed the handler.
        _stop_background_work()

    async def _uninstall(self):
        decky.logger.info("DeckyDSH uninstalled")
