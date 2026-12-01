"""Chats with dsh: one `dsh --profile acp` process, the plugin's own transcripts.

ACP's session/resume restores a conversation without replaying it, so the
plugin keeps what it showed (messages, tool calls, approvals) in its data
folder and dsh keeps the conversation itself in DSH_HOME.
"""
from __future__ import annotations

import json
import os
import posixpath
import re
import shutil
import threading
import time
from pathlib import Path
from urllib.parse import quote

import acp
import agent_context
import api_key
import installer
import paths
import plugin_settings
import providers
import runtime

START_TIMEOUT = 60
REQUEST_TIMEOUT = 60
TEXT_LIMIT = 2000
INPUT_LIMIT = 400
TITLE_LIMIT = 40
CHATS_DIR = paths.DATA_DIR / "chats"
PATCH_FILE = paths.DATA_DIR / "acp.patch.yml"
# The permission presets dsh ships, restated because a patch replaces the whole row.
PRESETS = {
    "read-only": ("read-only", "ask"),
    "workspace-write": ("workspace-write", "ask"),
    "danger-full-access": ("danger-full-access", "never"),
}


# How long deleting a chat waits for dsh to close its session.
CLOSE_TIMEOUT = 5
# How long after that its files are removed a second time.
SUMMARY_DELAY = 3.0
SESSION_ID = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def remove_session_files(dsh_home: Path, session_id: str) -> None:
    """Delete what dsh keeps of one session: its log folder, `sessions/<project>/<id>`,
    and its cached summary. The id comes from dsh; one that is not a plain name is left alone."""
    if not SESSION_ID.match(session_id):
        return
    for folder in (dsh_home / "sessions").glob(f"*/{session_id}"):
        if folder.is_dir() and not folder.is_symlink():
            shutil.rmtree(folder, ignore_errors=True)
    (dsh_home / "storages" / "session_projcache" / "sessions" / f"{session_id}.json").unlink(missing_ok=True)


def remove_orphan_summaries(dsh_home: Path) -> None:
    """Delete cached summaries whose session log is gone. dsh writes a session's summary once
    more after closing it, so a deleted chat's summary can come back; this runs while dsh is down."""
    try:
        logs = {folder.name for folder in (dsh_home / "sessions").glob("*/*")}
        for summary in (dsh_home / "storages" / "session_projcache" / "sessions").glob("*.json"):
            if summary.stem not in logs:
                summary.unlink(missing_ok=True)
    except OSError:
        pass


class ChatError(Exception):
    """A request the frontend made that cannot run; `code` is translated there."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(detail or code)
        self.code = code


def profile_patch(values: dict) -> str:
    """The overlay every dsh the plugin starts runs with: the handheld persona, the user's
    approval default, and dsh's session-log upload to DeepSeek switched off; the plugin
    never sends it."""
    lines = ["- id: permission", "  config:", "    presets:"]
    for name, (sandbox, approval) in PRESETS.items():
        lines.append(f"      {name}: {{sandbox: {sandbox}, approval: {approval}}}")
    lines.append(f"    defaultPreset: {values['default_permission']}")
    # Folders "workspace-write" may also write in. A patch replaces the row's whole config,
    # so the shipped mode and workspace root are restated as the base bundle has them.
    if values.get("writable_dirs"):
        lines += ["- id: sandbox-policy", "  config:",
                  "    mode: !!js process.env.DSH_PERMISSION_MODE ?? 'workspace-write'",
                  "    workspaceRoot: !!js process.cwd()",
                  f"    additionalWritableRoots: {json.dumps(values['writable_dirs'])}"]
    lines += ["- id: session-log-deepseek", "  disabled: true"]
    # A JSON string is a valid YAML scalar, so the persona needs no YAML quoting rules.
    lines += ["- id: system-prompt", "  config:", f"    personaPrefix: {json.dumps(agent_context.PERSONA)}"]
    # The model new chats start with, from Settings (V4.1-Flash, which reads images, by default).
    provider, model = values.get("provider", providers.DEEPSEEK), values.get("model")
    if provider == providers.DEEPSEEK or provider not in providers.PROVIDERS or not providers.valid_model_id(model):
        model = model if provider == providers.DEEPSEEK and model in plugin_settings.MODELS else plugin_settings.MODELS[0]
        lines += ["- id: acp", "  config:", "    provider: deepseek-official", f"    model: {model}"]
        return "\n".join(lines) + "\n"
    # Another provider runs through dsh's pi-ai route. Listing only the chosen model keeps
    # the installed catalog's facts for it (protocol, context size, image input) and still
    # serves a model newer than that catalog.
    quoted = json.dumps(model)
    lines += ["- id: llm-pi-ai", "  config:", "    providers:", f"      {provider}:",
              f"        apiKeyEnv: {providers.PROVIDERS[provider]['env']}", "        models:", f"          - id: {quoted}"]
    # Whether screenshots reach the model, from the provider's own listing; without an
    # answer the installed catalog decides.
    sees = providers.vision(provider, model)
    if sees is not None:
        lines.append("            input: [text, image]" if sees else "            input: [text]")
    for row in ("acp", "agent-default-model"):
        lines += [f"- id: {row}", "  config:", f"    provider: {provider}", f"    model: {quoted}"]
    return "\n".join(lines) + "\n"


def model_name(config_options) -> str:
    """The display name of the session's current model, from session/new's config options."""
    for option in config_options or []:
        if isinstance(option, dict) and option.get("id") == "model":
            current = option.get("currentValue")
            for group in option.get("options") or []:
                choices = (group.get("options") or [group]) if isinstance(group, dict) else []
                for choice in choices:
                    if isinstance(choice, dict) and choice.get("value") == current:
                        return str(choice.get("name", ""))
    return ""


def acp_provider(provider: str) -> str:
    """dsh's provider id for a plugin provider: DeepSeek runs on its official route."""
    return "deepseek-official" if provider == providers.DEEPSEEK else provider


def _option(config_options, option_id: str) -> dict | None:
    for option in config_options or []:
        if isinstance(option, dict) and option.get("id") == option_id:
            return option
    return None


def _choices(option: dict | None) -> list[dict]:
    """The flat choices of a select option, whose entries may be grouped."""
    result = []
    for entry in (option or {}).get("options") or []:
        if isinstance(entry, dict) and isinstance(entry.get("options"), list):
            result += [choice for choice in entry["options"] if isinstance(choice, dict)]
        elif isinstance(entry, dict):
            result.append(entry)
    return result


def model_value(config_options, provider: str, model: str) -> str | None:
    """The model option's value for this provider and model, or None when dsh does not offer it."""
    wanted = [acp_provider(provider), model]
    for choice in _choices(_option(config_options, "model")):
        try:
            if json.loads(choice.get("value", "")) == wanted:
                return choice["value"]
        except (TypeError, ValueError):
            continue
    return None


def efforts(config_options) -> dict:
    """The reasoning efforts the session's model offers, and the one in use."""
    option = _option(config_options, "reasoning_effort")
    if option is None:
        return {"options": [], "current": None}
    return {"options": [{"value": str(choice.get("value", "")), "name": str(choice.get("name", ""))}
                        for choice in _choices(option)],
            "current": str(option.get("currentValue", ""))}


def summarize_input(raw) -> str:
    if isinstance(raw, dict):
        for key in ("command", "cmd", "path", "file_path", "url", "query"):
            if isinstance(raw.get(key), str):
                return raw[key][:INPUT_LIMIT]
    text = raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False)
    return text[:INPUT_LIMIT]


def content_text(blocks) -> str:
    """Text of ACP content blocks (or tool-call content wrappers), images left out."""
    parts = []
    for block in blocks or []:
        if isinstance(block, dict) and block.get("type") == "content":
            block = block.get("content")
        if isinstance(block, dict) and block.get("type") == "text":
            parts.append(str(block.get("text", "")))
    return "".join(parts)


class Chat:
    def __init__(self, meta: dict, items: list | None = None):
        self.meta = meta
        self.items: list[dict] = items or []
        self.version = 1
        # (version, first item it changed), oldest first, so a poll can get only
        # the items changed since the version it already has.
        self._marks: list[tuple[int, int]] = []
        # A client at an older version than this gets every item again.
        self._full_after = 1
        self.busy = False
        # When the running turn was sent, for how long it took.
        self.started = 0.0
        self.usage: dict | None = None
        # Set when Stop interrupts a turn that left background jobs running.
        self.restart_after = False

    def changed(self, index: int | None = None) -> None:
        """Record a change; `index` is the first item it touched, None for any or all."""
        self.version += 1
        self.meta["updated"] = time.time()
        if index is None:
            self._full_after = self.version
            self._marks.clear()
            return
        self._marks.append((self.version, index))
        if len(self._marks) > MARKS:
            dropped, _ = self._marks.pop(0)
            self._full_after = max(self._full_after, dropped)

    def changed_since(self, version: int) -> int | None:
        """The first item changed after `version`, or None when every item must be sent."""
        if version <= 0 or version < self._full_after:
            return None
        return min((index for mark, index in self._marks if mark > version), default=len(self.items or []))


# Changes remembered per chat for partial snapshots; an older poll gets every item.
MARKS = 500


# How long dsh stays up once the panel is closed and the agent has finished, in case
# the player comes back; any turn still running or waiting for an approval comes first.
RELEASE_DELAY = 60.0


class ChatService:
    def __init__(self, spawn=acp.AcpProcess, chats_dir: Path = CHATS_DIR, release_delay: float = RELEASE_DELAY,
                 on_reply=None, on_permission=None, dsh_home: Path = paths.DSH_HOME):
        self._spawn = spawn
        # Told when a turn ends: (chat title, the reply's text, whether it failed, the chat's id).
        self._on_reply = on_reply
        # Told when dsh asks to approve an action: (chat title, what it wants to run).
        self._on_permission = on_permission
        # Each open session's config options (model, reasoning effort), as dsh last sent them.
        self._options: dict[str, list] = {}
        # The reasoning efforts the last session offered, for Settings > Model.
        self._efforts: dict = {"options": [], "current": None}
        self._release_delay = release_delay
        self._release_timer: threading.Timer | None = None
        self._dir = chats_dir
        self._dsh_home = dsh_home
        # _lock guards the chats; it is never held while waiting on dsh, because
        # dsh's replies and updates arrive on a reader thread that needs it.
        self._lock = threading.RLock()
        self._start_lock = threading.Lock()
        # One session/resume at a time, so prepare and send never resume the same chat twice.
        self._resume_lock = threading.Lock()
        self._process: acp.AcpProcess | None = None
        self._preset = plugin_settings.load()["default_permission"]
        self._live: set[str] = set()
        # Set while the panel is closed: dsh stops RELEASE_DELAY after the last turn ends.
        self._release_pending = False
        self._chats: dict[str, Chat] = {}
        self._load_index()

    # Storage -----------------------------------------------------------------

    def _load_index(self) -> None:
        try:
            metas = json.loads((self._dir / "index.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            metas = []
        for meta in metas if isinstance(metas, list) else []:
            if isinstance(meta, dict) and isinstance(meta.get("id"), str):
                # Archiving is gone; chats archived by an earlier version are back in the list.
                meta.pop("archived", None)
                chat = Chat(meta)
                chat.items = None  # Read from disk when the chat is first opened.
                self._chats[meta["id"]] = chat

    def _items(self, chat: Chat) -> list[dict]:
        if chat.items is None:
            try:
                chat.items = json.loads((self._dir / f"{chat.meta['id']}.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                chat.items = []
        return chat.items

    def _save(self, chat: Chat | None = None) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        if chat is not None and chat.items is not None:
            _write_json(self._dir / f"{chat.meta['id']}.json", chat.items)
        _write_json(self._dir / "index.json", [c.meta for c in self._chats.values()])

    # The dsh process ---------------------------------------------------------

    def _ensure_process(self) -> acp.AcpProcess:
        with self._start_lock:
            if self._process is not None and self._process.alive:
                return self._process
            return self._start()

    def _start(self) -> acp.AcpProcess:
        manifest = runtime.load_manifest()
        key = runtime.platform_key()
        if key is None or not runtime.is_installed(manifest["dsh"], manifest["assets"][key]["sha256"]):
            raise ChatError("not_installed")
        values = plugin_settings.load()
        self._preset = values["default_permission"]
        paths.DATA_DIR.mkdir(parents=True, exist_ok=True)
        PATCH_FILE.write_text(profile_patch(values), encoding="utf-8")
        remove_orphan_summaries(self._dsh_home)
        # Device facts and skill list for this start; a failure here must not stop the chat.
        try:
            agent_context.write_instructions(values["workspace"], values["disabled_skills"])
        except OSError as error:
            import decky
            decky.logger.warning("could not write dsh instructions: %s", error)
        env = installer.dsh_environment()
        env.update(agent_context.environment(values["workspace"]))
        env.update(api_key.environment())
        argv = [str(runtime.executable(manifest["dsh"], key)), "--profile", "acp", "--patch", str(PATCH_FILE)]
        process = self._spawn(argv, env, str(paths.USER_HOME), self._on_notification, self._on_request, self._on_exit)
        try:
            process.initialize(START_TIMEOUT)
        except Exception as error:
            process.stop()
            raise ChatError("start_failed", str(error)) from error
        with self._lock:
            self._process = process
            self._live = set()
        return process

    def restart(self) -> None:
        """Settings changed: the next request starts dsh with them, unless a chat is running."""
        with self._lock:
            if self._process is not None and not any(c.busy for c in self._chats.values()):
                self._process.stop()
                self._process = None

    def release(self) -> None:
        """The panel closed: stop dsh, which holds hundreds of MB while idle, a minute
        after the agent has finished. A running turn, or one waiting for an approval,
        counts as active, so the minute starts when it ends. The next request starts
        dsh again and resumes the chat."""
        with self._lock:
            self._release_pending = True
            if not any(c.busy for c in self._chats.values()):
                self._arm_release()

    def _arm_release(self) -> None:
        """Start (or restart) the countdown to stopping dsh. Called with the lock held."""
        if self._release_timer is not None:
            self._release_timer.cancel()
        timer = threading.Timer(self._release_delay, self._release_now)
        timer.name = "dsh-release"
        timer.daemon = True
        self._release_timer = timer
        timer.start()

    def _keep(self) -> None:
        """The panel opened or a message was sent: dsh stays. Called with the lock held."""
        self._release_pending = False
        if self._release_timer is not None:
            self._release_timer.cancel()
            self._release_timer = None

    def _release_now(self) -> None:
        with self._lock:
            if not self._release_pending or any(c.busy for c in self._chats.values()):
                return
            self._release_pending = False
            self._release_timer = None
            process, self._process = self._process, None
        if process is not None:
            process.stop()

    def stop(self, timeout: float = 1.0) -> None:
        with self._lock:
            self._keep()
            process, self._process = self._process, None
        if process is not None:
            process.stop(timeout)

    # Requests from the frontend ----------------------------------------------

    def list(self) -> list[dict]:
        with self._lock:
            return sorted((dict(c.meta, busy=c.busy) for c in self._chats.values()),
                          key=lambda meta: meta.get("updated", 0), reverse=True)

    def new(self) -> dict:
        process = self._ensure_process()
        workspace = plugin_settings.load()["workspace"]
        Path(workspace).mkdir(parents=True, exist_ok=True)
        try:
            result = process.request("session/new", {"cwd": workspace, "mcpServers": []}).result(REQUEST_TIMEOUT)
        except Exception as error:
            raise ChatError("request_failed", str(error)) from error
        session_id = result["sessionId"]
        options = self._select_model(process, session_id, result.get("configOptions"))
        now = time.time()
        meta = {"id": session_id, "title": "", "cwd": workspace, "created": now, "updated": now,
                "preset": self._preset, "model": model_name(options),
                "starred": False}
        with self._lock:
            chat = Chat(meta, [])
            self._chats[session_id] = chat
            self._live.add(session_id)
            self._save(chat)
            return dict(chat.meta)

    def snapshot(self, session_id: str, version: int = 0) -> dict:
        with self._lock:
            chat = self._chat(session_id)
            if version == chat.version:
                return {"version": chat.version, "unchanged": True}
            items = self._items(chat)
            result = {"version": chat.version, "busy": chat.busy, "title": chat.meta.get("title", ""),
                      "usage": chat.usage, "model": chat.meta.get("model", ""),
                      "preset": chat.meta.get("preset", self._preset), "starred": chat.meta.get("starred", False),
                      # When the running turn was sent, so its clock survives closing the panel.
                      "started": chat.started if chat.busy and chat.started else None}
            start = chat.changed_since(version)
            if start is None or start > len(items):
                result["items"] = list(items)
            else:
                # While a reply streams only its last item grows: the items from the
                # first changed one on, and the client keeps those before it.
                result["from"] = start
                result["items"] = items[start:]
            return result

    def _ensure_live(self, session_id: str, chat: "Chat") -> acp.AcpProcess:
        """dsh running with this chat's session loaded, resuming it if this dsh has not seen it."""
        process = self._ensure_process()
        with self._resume_lock:
            with self._lock:
                live = session_id in self._live and self._process is process
            if not live:
                try:
                    result = process.request("session/resume", {"sessionId": session_id, "cwd": chat.meta["cwd"],
                                                                "mcpServers": []}).result(REQUEST_TIMEOUT)
                except Exception as error:
                    raise ChatError("resume_failed", str(error)) from error
                # A chat follows the model chosen in Settings, also one started before the change.
                options = self._select_model(process, session_id, (result or {}).get("configOptions"))
                with self._lock:
                    self._live.add(session_id)
                    if model_name(options):
                        chat.meta["model"] = model_name(options)
        return process

    def _select_model(self, process: acp.AcpProcess, session_id: str, options) -> list:
        """Switch a session to the Settings model and reasoning effort where it differs, and
        return its config options afterwards. A refused switch leaves the session as it was."""
        values = plugin_settings.load()
        try:
            wanted = model_value(options, values["provider"], values["model"])
            current = (_option(options, "model") or {}).get("currentValue")
            if wanted is not None and wanted != current:
                options = process.request("session/set_config_option", {
                    "sessionId": session_id, "configId": "model", "value": wanted,
                }).result(REQUEST_TIMEOUT)["configOptions"]
            offered = efforts(options)
            effort = values["reasoning_effort"]
            if (offered["current"] is not None and effort != offered["current"]
                    and any(choice["value"] == effort for choice in offered["options"])):
                options = process.request("session/set_config_option", {
                    "sessionId": session_id, "configId": "reasoning_effort", "value": effort,
                }).result(REQUEST_TIMEOUT)["configOptions"]
        except Exception as error:  # noqa: BLE001  The chat keeps working on its old model.
            import decky
            decky.logger.warning("could not switch the session's model: %s", error)
        with self._lock:
            self._options[session_id] = options or []
            self._efforts = efforts(options)
        return options or []

    def apply_model(self) -> None:
        """Settings changed the model or reasoning effort: every open session switches now,
        and a dsh started later gets them from its patch."""
        with self._lock:
            process = self._process
            live = [(sid, self._options.get(sid)) for sid in self._live] if process is not None and process.alive else []
        for session_id, options in live:
            if options:
                options = self._select_model(process, session_id, options)
                with self._lock:
                    chat = self._chats.get(session_id)
                    if chat is not None and model_name(options):
                        chat.meta["model"] = model_name(options)
                        chat.version += 1

    def reasoning_options(self) -> dict:
        """The reasoning efforts the current model offers ("options" is empty before any chat opened)."""
        with self._lock:
            return {"options": list(self._efforts["options"]), "current": self._efforts["current"]}

    def prepare(self, session_id: str) -> None:
        """Start dsh and load the shown chat ahead of time, so sending it needs no wait."""
        with self._lock:
            chat = self._chat(session_id)
            self._keep()
            if chat.busy:
                return
        self._ensure_live(session_id, chat)

    def send(self, session_id: str, text: str, files: list[str] | None = None) -> dict:
        text = text.strip()
        files = [path for path in (files or []) if isinstance(path, str) and posixpath.isabs(path)]
        if not text and not files:
            raise ChatError("empty")
        with self._lock:
            chat = self._chat(session_id)
            if chat.busy:
                raise ChatError("busy")
            self._keep()
            chat.busy = True  # Held while dsh starts or resumes, so a second send is refused.
            chat.started = time.time()
        try:
            process = self._ensure_live(session_id, chat)
        except Exception:
            with self._lock:
                chat.busy = False
            raise
        with self._lock:
            items = self._items(chat)
            items.append({"kind": "user", "text": text, "files": [posixpath.basename(path) for path in files]})
            if not chat.meta.get("title"):
                chat.meta["title"] = (text.splitlines() or [posixpath.basename(files[0])])[0][:TITLE_LIMIT]
            chat.changed(len(items) - 1)
            self._save(chat)
            prompt = [{"type": "text", "text": text}] if text else []
            # The model opens a linked file with its own tools.
            prompt += [{"type": "resource_link", "uri": "file://" + quote(path), "name": posixpath.basename(path)}
                       for path in files]
            future = process.request("session/prompt", {"sessionId": session_id, "prompt": prompt})
        future.add_done_callback(lambda done: self._finish(session_id, done))
        return {"version": chat.version}

    def cancel(self, session_id: str) -> None:
        with self._lock:
            chat = self._chat(session_id)
            # dsh keeps background jobs running after a cancel; ending dsh ends them.
            turn = []
            for item in reversed(self._items(chat)):
                if item["kind"] == "user":
                    break
                turn.append(item)
            chat.restart_after = any(item.get("background") for item in turn)
            if self._process is not None and self._process.alive:
                self._process.notify("session/cancel", {"sessionId": session_id})

    def answer(self, session_id: str, request_id: str, allow: bool) -> None:
        with self._lock:
            chat = self._chat(session_id)
            for index, item in enumerate(self._items(chat)):
                if item.get("kind") == "permission" and item.get("request") == request_id and item["state"] == "pending":
                    item["state"] = "allowed" if allow else "rejected"
                    chat.changed(index)
                    if self._process is not None:
                        self._process.respond(json.loads(request_id), {"outcome": {
                            "outcome": "selected", "optionId": "allow-once" if allow else "reject-once"}})
                    return
        raise ChatError("no_request")

    def update(self, session_id: str, changes: dict) -> dict:
        """Rename or star a chat; these live in the plugin, not in dsh."""
        with self._lock:
            chat = self._chat(session_id)
            for key, value in changes.items():
                if key == "title" and isinstance(value, str) and value.strip():
                    chat.meta["title"] = value.strip()[:80]
                elif key == "starred" and isinstance(value, bool):
                    chat.meta[key] = value
                else:
                    raise ChatError("bad_change", key)
            chat.version += 1
            self._save(chat)
            return dict(chat.meta)

    def delete(self, session_id: str) -> None:
        """Forget a chat. dsh has no request to delete a session, so it is closed there and
        the plugin removes what dsh kept of it in DSH_HOME."""
        with self._lock:
            chat = self._chat(session_id)
            if chat.busy:
                raise ChatError("busy")
            del self._chats[session_id]
            live = session_id in self._live
            self._live.discard(session_id)
            process = self._process
            (self._dir / f"{session_id}.json").unlink(missing_ok=True)
            self._save()
        if live and process is not None and process.alive:
            try:
                # dsh lets go of the session's files before they are removed.
                process.request("session/close", {"sessionId": session_id}).result(CLOSE_TIMEOUT)
            except Exception:  # noqa: BLE001  The chat is gone from the plugin either way.
                pass
        remove_session_files(self._dsh_home, session_id)
        # dsh writes the closed session's summary a moment after answering; take that one too.
        again = threading.Timer(SUMMARY_DELAY, remove_session_files, (self._dsh_home, session_id))
        again.name = "dsh-forget"
        again.daemon = True
        again.start()

    def _chat(self, session_id: str) -> Chat:
        chat = self._chats.get(session_id)
        if chat is None:
            raise ChatError("unknown_chat")
        return chat

    # Messages from dsh (reader thread) ---------------------------------------

    def _finish(self, session_id: str, future) -> None:
        with self._lock:
            chat = self._chats.get(session_id)
            if chat is None:
                return
            chat.busy = False
            items = self._items(chat)
            reply = next((item.get("text", "") for item in reversed(items) if item.get("kind") == "assistant"), "")
            title = chat.meta.get("title", "")
            error = future.exception()
            if error is not None:
                items.append({"kind": "notice", "code": "error", "text": str(error)[:TEXT_LIMIT]})
            else:
                # Every turn says how it ended; a normal end also says how long it took.
                reason = (future.result() or {}).get("stopReason", "end_turn")
                seconds = max(1, round(time.time() - chat.started)) if chat.started else 0
                items.append({"kind": "notice", "code": reason, "text": str(seconds) if reason == "end_turn" else ""})
            for item in items:
                if item.get("kind") == "permission" and item["state"] == "pending":
                    item["state"] = "cancelled"
            chat.changed()
            self._save(chat)
            idle = not any(c.busy for c in self._chats.values())
            restart = chat.restart_after and idle and not self._release_pending
            if self._release_pending and idle:
                self._arm_release()
            chat.restart_after = False
        if restart:
            threading.Thread(target=self.restart, name="dsh-restart", daemon=True).start()
        if self._on_reply is not None:
            try:
                self._on_reply(title, reply, error is not None, session_id)
            except Exception:  # noqa: BLE001  A failed notification must not break the chat.
                pass

    def _on_notification(self, method: str, params: dict) -> None:
        if method != "session/update":
            return
        with self._lock:
            chat = self._chats.get(params.get("sessionId", ""))
            update = params.get("update") or {}
            if chat is None or not isinstance(update, dict):
                return
            if update.get("sessionUpdate") == "config_option_update":
                self._on_config(params.get("sessionId", ""), update)
                return
            index = self._apply(self._items(chat), chat, update)
            if index is not None:
                chat.changed(index)

    @staticmethod
    def _apply(items: list[dict], chat: Chat, update: dict) -> int | None:
        """Apply one dsh update. Returns the index of the item it changed (the item
        count when only the chat itself changed), or None when nothing changed."""
        kind = update.get("sessionUpdate")
        if kind in ("agent_message_chunk", "agent_thought_chunk"):
            text = content_text([update.get("content")])
            if not text:
                return None
            item_kind = "assistant" if kind == "agent_message_chunk" else "thought"
            message_id = update.get("messageId")
            last = items[-1] if items else None
            if last and last["kind"] == item_kind and last.get("id") == message_id:
                last["text"] += text
            else:
                items.append({"kind": item_kind, "id": message_id, "text": text})
            return len(items) - 1
        if kind == "tool_call":
            items.append({"kind": "tool", "id": update.get("toolCallId"), "title": str(update.get("title", "")),
                          "input": summarize_input(update.get("rawInput")),
                          "status": update.get("status", "in_progress"), "output": "",
                          "background": isinstance(update.get("rawInput"), dict)
                          and bool(update["rawInput"].get("run_in_background"))})
            return len(items) - 1
        if kind == "tool_call_update":
            for index in range(len(items) - 1, -1, -1):
                item = items[index]
                if item["kind"] == "tool" and item.get("id") == update.get("toolCallId"):
                    item["status"] = update.get("status", item["status"])
                    if update.get("content"):
                        item["output"] = content_text(update["content"])[:TEXT_LIMIT]
                    return index
            return None
        if kind == "usage_update":
            chat.usage = {"used": update.get("used"), "size": update.get("size")}
            return len(items)
        return None

    def _on_config(self, session_id: str, update: dict) -> None:
        """dsh changed a session's options on its own (config_option_update)."""
        options = update.get("configOptions")
        if isinstance(options, list):
            self._options[session_id] = options
            self._efforts = efforts(options)

    def _on_request(self, message_id, method: str, params: dict) -> None:
        with self._lock:
            process = self._process
            chat = self._chats.get(params.get("sessionId", "")) if method == "session/request_permission" else None
            if chat is None:
                if process is not None:
                    if method == "session/request_permission":
                        process.respond(message_id, {"outcome": {"outcome": "selected", "optionId": "reject-once"}})
                    else:
                        process.respond(message_id, error={"code": -32601, "message": f"unsupported: {method}"})
                return
            tool = (params.get("toolCall") or {}).get("toolCallId")
            items = self._items(chat)
            items.append({"kind": "permission", "request": json.dumps(message_id), "tool": tool, "state": "pending"})
            chat.changed(len(items) - 1)
            asked = next((item for item in items if item.get("kind") == "tool" and item.get("id") == tool), {})
            what = asked.get("input") or asked.get("title") or (params.get("toolCall") or {}).get("title") or ""
            title = chat.meta.get("title", "")
        if self._on_permission is not None:
            try:
                self._on_permission(title, str(what))
            except Exception:  # noqa: BLE001  A failed notification must not hold up the request.
                pass

    def _on_exit(self, code, stderr: str) -> None:
        with self._lock:
            for chat in self._chats.values():
                if chat.busy:
                    chat.busy = False
                    self._items(chat).append({"kind": "notice", "code": "exited",
                                              "text": (stderr.splitlines() or [f"exit {code}"])[-1][:TEXT_LIMIT]})
                    chat.changed()
                    self._save(chat)
            self._live = set()


def _write_json(path: Path, value) -> None:
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    os.replace(temp, path)
