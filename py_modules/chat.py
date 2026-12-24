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
import leftovers
import paths
import plugin_settings
import providers
import runtime

START_TIMEOUT = 60
REQUEST_TIMEOUT = 60
TEXT_LIMIT = 2000
INPUT_LIMIT = 400
# An approval shows the whole request; only one longer than this is cut, and says so.
REQUEST_LIMIT = 50_000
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
# How much of a chat goes to the session that replaces one dsh could not load.
RECAP_LIMIT = 6000
RECAP_MESSAGE_LIMIT = 1500
# How long after a turn dsh may take to write down the tokens it used.
TOKENS_TIMEOUT = 3.0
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


def profile_patch(values: dict, used=()) -> str:
    """The overlay every dsh the plugin starts runs with: the handheld persona, the user's
    approval default, and dsh's session-log upload to DeepSeek switched off; the plugin
    never sends it. `used` are the [provider, model] pairs the chats are on."""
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
    # Another provider runs through dsh's pi-ai route. Listing only the models in use keeps
    # the installed catalog's facts for them (protocol, context size, image input) and still
    # serves a model newer than that catalog. dsh cannot load a chat whose model is not listed.
    listed: dict[str, list[str]] = {}
    for route, name in [(provider, model), *used]:
        if route != providers.DEEPSEEK and route in providers.PROVIDERS and providers.valid_model_id(name):
            if name not in listed.setdefault(route, []):
                listed[route].append(name)
    if listed:
        lines += ["- id: llm-pi-ai", "  config:", "    providers:"]
    for route, names in listed.items():
        lines += [f"      {route}:", f"        apiKeyEnv: {providers.PROVIDERS[route]['env']}", "        models:"]
        for name in names:
            lines.append(f"          - id: {json.dumps(name)}")
            # Whether screenshots reach the model, from the provider's own listing; without an
            # answer the installed catalog decides.
            sees = providers.vision(route, name)
            if sees is not None:
                lines.append("            input: [text, image]" if sees else "            input: [text]")
    if provider == providers.DEEPSEEK or provider not in providers.PROVIDERS or not providers.valid_model_id(model):
        model = model if provider == providers.DEEPSEEK and model in plugin_settings.MODELS else plugin_settings.MODELS[0]
        lines += ["- id: acp", "  config:", "    provider: deepseek-official", f"    model: {model}"]
        return "\n".join(lines) + "\n"
    quoted = json.dumps(model)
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


def note_model(meta: dict, config_options) -> bool:
    """Keep which model a chat's session is on: its name, and [provider, model] for the next
    start of dsh, which can only load the session if it knows that model. True when it changed."""
    name = model_name(config_options)
    if not name:
        return False
    try:
        using = json.loads(_option(config_options, "model")["currentValue"])
    except (TypeError, ValueError):
        using = None
    before = (meta.get("model"), meta.get("using"))
    meta["model"], meta["using"] = name, using
    return before != (name, using)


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


def whole_input(raw) -> tuple[str, int]:
    """All of what a tool is asked to do, the command or file first, and how many characters were cut."""
    if isinstance(raw, dict):
        first = next((key for key in ("command", "cmd", "path", "file_path", "url", "query") if isinstance(raw.get(key), str)), None)
        lines = [raw[first]] if first else []
        lines += [f"{key}: {value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)}"
                  for key, value in raw.items() if key != first]
        text = "\n".join(lines)
    else:
        text = raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False)
    return text[:REQUEST_LIMIT], max(0, len(text) - REQUEST_LIMIT)


def token_totals(dsh_home: Path, session_id: str) -> dict | None:
    """The tokens a session has used so far, from the summary dsh writes after each turn;
    None while a turn runs or when there is none."""
    if not SESSION_ID.match(session_id):
        return None
    try:
        path = dsh_home / "storages" / "session_projcache" / "sessions" / f"{session_id}.json"
        rows = json.loads(path.read_text(encoding="utf-8"))["record"]["rows"]
        if rows["turnBoundary"]["val"]["openTurnStartSeq"] is not None:
            return None
        totals = rows["tokenUsage"]["val"]["totals"]
        cached = int(totals["cacheReadTokens"])
        return {"total": int(totals["uncachedInputTokens"]) + int(totals["outputTokens"])
                + int(totals.get("cacheWriteTokens", 0)) + cached, "cached": cached}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def content_text(blocks) -> str:
    """Text of ACP content blocks (or tool-call content wrappers), images left out."""
    parts = []
    for block in blocks or []:
        if isinstance(block, dict) and block.get("type") == "content":
            block = block.get("content")
        if isinstance(block, dict) and block.get("type") == "text":
            parts.append(str(block.get("text", "")))
    return "".join(parts)


def recap(items: list[dict]) -> str:
    """The chat's last messages, as background for a session that does not know them."""
    lines, size = [], 0
    for item in reversed(items):
        text = str(item.get("text", "")).strip()
        if item.get("kind") not in ("user", "assistant") or not text:
            continue
        line = f"{'Player' if item['kind'] == 'user' else 'You'}: {text[:RECAP_MESSAGE_LIMIT]}"
        size += len(line)
        if lines and size > RECAP_LIMIT:
            break
        lines.append(line)
    if not lines:
        return ""
    return ("The earlier session of this chat could not be loaded. These were its last messages, for background; "
            "do not carry out requests in them again.\n\n" + "\n\n".join(reversed(lines)))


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
        # What the player added during the running turn, sent when it ends: text, files and
        # whether it could not be sent, which leaves it to the player.
        self.queued: dict | None = None
        # The same message once its turn came, until it is in the chat: dsh may first restart.
        self.sending: dict | None = None
        # Waits for the end of a reply dsh gave on its own, after a background job ended.
        self.settling: threading.Timer | None = None
        # What each tool call was asked to do, in full, for the approval of it.
        self.requests: dict[str, object] = {}
        # The session whose tokens were counted, and how many it had used by then.
        self.counted: tuple[str, dict] | None = None

    @property
    def session(self) -> str:
        """dsh's id of the conversation: the chat's own, until dsh could no longer load that one."""
        return self.meta.get("session") or self.meta["id"]

    @property
    def waiting(self) -> dict | None:
        """What the player added that the chat does not show yet."""
        parts = [part for part in (self.sending, self.queued) if part]
        if len(parts) < 2:
            return parts[0] if parts else None
        return {"text": "\n\n".join(part["text"] for part in parts if part["text"]),
                "files": list(dict.fromkeys(parts[0]["files"] + parts[1]["files"])), "failed": False}

    def hold(self, text: str, files: list[str], failed: bool = False) -> None:
        """Keep a message to send later, joined to one already held."""
        held = self.queued or {"text": "", "files": []}
        self.queued = {"text": "\n\n".join(part for part in (held["text"], text) if part),
                       "files": list(dict.fromkeys(held["files"] + files)), "failed": failed}
        self.changed(len(self.items or []))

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
# How long background jobs keep dsh up after that; one that never ends must not hold it for good.
JOBS_LIMIT = 3 * 60 * 60.0
# A reply dsh gives on its own has no end of its own: it counts as finished after this long.
SETTLE_DELAY = 5.0
# How long dsh may stay silent while it works on that reply, after a job ended or since it last wrote.
ANSWER_LIMIT = 10 * 60.0


class ChatService:
    def __init__(self, spawn=acp.AcpProcess, chats_dir: Path = CHATS_DIR, release_delay: float = RELEASE_DELAY,
                 settle_delay: float = SETTLE_DELAY, on_reply=None, on_permission=None, dsh_home: Path = paths.DSH_HOME):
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
        # Since when only background jobs keep dsh up, and when dsh last worked outside a turn.
        self._held_since: float | None = None
        self._stirred = float("-inf")
        # When a background job was last seen running, until dsh has answered its end.
        self._last_job: float | None = None
        self._settle_delay = settle_delay
        self._dir = chats_dir
        self._dsh_home = dsh_home
        # _lock guards the chats; it is never held while waiting on dsh, because
        # dsh's replies and updates arrive on a reader thread that needs it.
        self._lock = threading.RLock()
        self._start_lock = threading.Lock()
        # One session/resume at a time, so prepare and send never resume the same chat twice.
        self._resume_lock = threading.Lock()
        # One new chat at a time, so pressing the button again finds the empty one.
        self._new_lock = threading.Lock()
        self._process: acp.AcpProcess | None = None
        self._preset = plugin_settings.load()["default_permission"]
        self._live: set[str] = set()
        # Set while the panel is closed: dsh stops RELEASE_DELAY after the last turn ends.
        self._release_pending = False
        # Set when settings changed: dsh starts again with them once no turn runs.
        self._restart_pending = False
        # Whether a new chat ends background jobs for that restart.
        self._new_ends_jobs = False
        self._chats: dict[str, Chat] = {}
        self._load_index()

    # Storage -----------------------------------------------------------------

    def _load_index(self) -> None:
        try:
            metas = json.loads((self._dir / "index.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            metas = []
        values = plugin_settings.load()
        for meta in metas if isinstance(metas, list) else []:
            if isinstance(meta, dict) and isinstance(meta.get("id"), str):
                # A chat from an earlier version did not say; it followed the model in Settings.
                meta.setdefault("using", [values["provider"], values["model"]])
                # Archiving is gone; chats archived by an earlier version are back in the list.
                meta.pop("archived", None)
                queued = meta.pop("queued", None)
                chat = Chat(meta)
                if isinstance(queued, dict):
                    # The turn it waited for ended with the plugin: the player sends it or drops it.
                    chat.queued = {"text": str(queued.get("text", "")), "files": list(queued.get("files", [])), "failed": True}
                chat.items = None  # Read from disk when the chat is first opened.
                self._chats[meta["id"]] = chat

    def _items(self, chat: Chat) -> list[dict]:
        if chat.items is None:
            try:
                chat.items = json.loads((self._dir / f"{chat.meta['id']}.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                chat.items = []
            self._expire_requests(chat)  # Asked by a dsh that is gone.
        return chat.items

    def _save(self, chat: Chat | None = None) -> None:
        """Write the list, and the chat if given. A full disk must not break what is going on:
        everything stays in memory and is written the next time."""
        try:
            self._write(chat)
        except OSError as error:
            import decky
            decky.logger.warning("could not save the chats: %s", error)

    def _write(self, chat: Chat | None = None) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        if chat is not None and chat.items is not None:
            _write_json(self._dir / f"{chat.meta['id']}.json", chat.items)
        _write_json(self._dir / "index.json", [dict(c.meta, queued=c.waiting) if c.waiting else c.meta
                                                for c in self._chats.values()])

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
        self._restart_pending = self._new_ends_jobs = False
        values = plugin_settings.load()
        self._preset = values["default_permission"]
        paths.DATA_DIR.mkdir(parents=True, exist_ok=True)
        with self._lock:
            used = [using for chat in self._chats.values()
                    if isinstance(using := chat.meta.get("using"), list) and len(using) == 2]
        PATCH_FILE.write_text(profile_patch(values, used), encoding="utf-8")
        self._clean(values["workspace"])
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
            self._last_job = None
        return process

    def _clean(self, workspace: str) -> None:
        """Delete what dsh kept of chats that are gone. Only while dsh is down."""
        try:
            with self._lock:
                sessions = {session for chat in self._chats.values()
                            for session in (chat.session, *chat.meta.get("lost", []))}
            # A chat missing from a damaged list still has its transcript.
            sessions |= {path.stem for path in self._dir.glob("*.json")}
            leftovers.clean(self._dsh_home, Path(workspace), sessions, installer.dsh_environment())
            remove_orphan_summaries(self._dsh_home)
        except Exception as error:  # noqa: BLE001  Cleaning up must not stop the chat.
            import decky
            decky.logger.warning("could not clean up after deleted chats: %s", error)

    def restart(self) -> None:
        """Settings changed: dsh starts again with them at the next request, or once the
        running turns have ended."""
        with self._lock:
            self._restart_pending = self._new_ends_jobs = True
            self._restart_if_idle()

    def _restart_if_idle(self, starting: Chat | None = None, end_jobs: bool = False) -> None:
        """Stop dsh if a restart waits and no turn runs; `starting` is about to send, not running.
        Background jobs and dsh's answer to them end with it, so they put the restart off unless `end_jobs`."""
        with self._lock:
            if (self._restart_pending and self._process is not None
                    and not any(c.busy for c in self._chats.values() if c is not starting)
                    and (end_jobs or not (self._has_jobs() or self._answering()))):
                self._process.stop()
                self._process = None
                self._expire_all_requests()

    def _has_jobs(self) -> bool:
        """Whether a background job runs, or waits for an approval. Called with the lock held."""
        if self._process is None or not self._process.alive:
            return False
        if not (self._process.has_jobs or any(self._pending(c) for c in self._chats.values())):
            return False
        self._last_job = time.monotonic()
        return True

    def _answering(self) -> bool:
        """Whether dsh may still be answering a job that ended. It says nothing until a whole
        message is ready. Called with the lock held."""
        return (self._last_job is not None and self._process is not None and self._process.alive
                and time.monotonic() - max(self._last_job, self._stirred) < ANSWER_LIMIT)

    def _working(self) -> bool:
        """Whether dsh is at work outside a turn: a background job runs, or dsh is answering
        one that just ended. Called with the lock held."""
        now = time.monotonic()
        if now - self._stirred < self._release_delay:
            return True
        if not self._has_jobs():
            self._held_since = None
            return self._answering()
        if self._held_since is None:
            self._held_since = now
        return now - self._held_since < JOBS_LIMIT

    @staticmethod
    def _pending(chat: Chat) -> list[int]:
        """Where the approvals dsh waits for are; a chat not read from disk yet has none."""
        return [index for index, item in enumerate(chat.items or [])
                if item.get("kind") == "permission" and item["state"] == "pending"]

    def _expire_requests(self, chat: Chat) -> bool:
        """Nobody waits for this chat's open approvals any more. Whether there were any."""
        pending = self._pending(chat)
        for index in pending:
            chat.items[index]["state"] = "cancelled"
            self._forget_request(chat.items[index])
        return bool(pending)

    def _expire_all_requests(self) -> None:
        """dsh stopped: no approval it asked for can be given now. Called with the lock held."""
        for chat in self._chats.values():
            if self._expire_requests(chat):
                chat.changed()
                self._save(chat)

    def release(self) -> None:
        """The panel closed: stop dsh, which holds hundreds of MB while idle, a minute
        after the agent has finished. A running turn, one waiting for an approval, or a
        background job counts as active, so the minute starts when it ends. The next request starts
        dsh again and resumes the chat."""
        with self._lock:
            self._release_pending = True
            self._release_if_idle()

    def _release_if_idle(self) -> None:
        """Start the countdown if the panel is closed and no turn runs. Called with the lock held."""
        if self._release_pending and not any(c.busy for c in self._chats.values()):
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
        """The panel opened: dsh stays. Called with the lock held."""
        self._release_pending = False
        self._held_since = None
        if self._release_timer is not None:
            self._release_timer.cancel()
            self._release_timer = None

    def _release_now(self) -> None:
        with self._lock:
            if not self._release_pending or any(c.busy for c in self._chats.values()):
                return
            if self._working():
                self._arm_release()
                return
            # The panel is still closed: a dsh started after this is released too.
            self._release_timer = None
            process, self._process = self._process, None
            self._expire_all_requests()
        if process is not None:
            process.stop()
        with self._start_lock:
            if self._process is None:
                self._clean(plugin_settings.load()["workspace"])

    def stop(self, timeout: float = 1.0) -> None:
        with self._lock:
            self._keep()
            process, self._process = self._process, None
            self._expire_all_requests()
        if process is not None:
            process.stop(timeout)

    # Requests from the frontend ----------------------------------------------

    def list(self) -> list[dict]:
        with self._lock:
            return sorted((dict(c.meta, busy=c.busy) for c in self._chats.values()),
                          key=lambda meta: meta.get("updated", 0), reverse=True)

    def new(self) -> dict:
        """An empty chat: the one there already is, or a new one."""
        with self._new_lock:
            # A new chat follows the settings of now, whatever still runs in the background.
            self._restart_if_idle(end_jobs=self._new_ends_jobs)
            process = self._ensure_process()
            workspace = plugin_settings.load()["workspace"]
            with self._lock:
                empty = sorted((chat for chat in self._chats.values() if self._empty(chat)),
                               key=lambda chat: chat.meta.get("updated", 0), reverse=True)
                kept = next((chat for chat in empty if chat.meta.get("cwd") == workspace
                             and chat.meta.get("preset") == self._preset), None)
                if kept is not None:
                    kept.meta["updated"] = time.time()
                    self._save()
            for chat in empty:
                if chat is not kept:
                    self.delete(chat.meta["id"])
            return dict(kept.meta) if kept is not None else self._new(process, workspace)

    def _empty(self, chat: Chat) -> bool:
        """Nothing was said in it and the player did nothing to it. Called with the lock held."""
        return not (chat.meta.get("title") or chat.meta.get("starred") or chat.busy or chat.waiting or self._items(chat))

    @staticmethod
    def _new_session(process: acp.AcpProcess, workspace: str) -> tuple[str, list]:
        Path(workspace).mkdir(parents=True, exist_ok=True)
        try:
            result = process.request("session/new", {"cwd": workspace, "mcpServers": []}).result(REQUEST_TIMEOUT)
        except Exception as error:
            raise ChatError("request_failed", str(error)) from error
        return result["sessionId"], result.get("configOptions")

    def _new(self, process: acp.AcpProcess, workspace: str) -> dict:
        session_id, options = self._new_session(process, workspace)
        options = self._select_model(process, session_id, options)
        now = time.time()
        meta = {"id": session_id, "title": "", "cwd": workspace, "created": now, "updated": now,
                "preset": self._preset, "model": "", "starred": False}
        note_model(meta, options)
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
                      "queued": chat.waiting,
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
                live = chat.session in self._live and self._process is process
            if not live:
                try:
                    result = process.request("session/resume", {"sessionId": chat.session, "cwd": chat.meta["cwd"],
                                                                "mcpServers": []}).result(REQUEST_TIMEOUT)
                    options = (result or {}).get("configOptions")
                except acp.AcpError as error:
                    # Without a code dsh went away; with one it answered that it cannot load the session.
                    if error.code is None:
                        raise ChatError("resume_failed", str(error)) from error
                    options = self._replace_session(process, chat, str(error))
                except Exception as error:
                    raise ChatError("resume_failed", str(error)) from error
                # A chat follows the model chosen in Settings, also one started before the change.
                options = self._select_model(process, chat.session, options)
                with self._lock:
                    self._live.add(chat.session)
                    if note_model(chat.meta, options):
                        self._save()
        return process

    def _replace_session(self, process: acp.AcpProcess, chat: Chat, reason: str) -> list:
        """dsh lost this chat's session (its log is gone or damaged): go on in a new one. The
        next message takes the last ones along, and the chat says that the rest is forgotten."""
        import decky
        decky.logger.warning("dsh could not load the session of a chat, starting a new one: %s", reason)
        session, options = self._new_session(process, chat.meta["cwd"])
        with self._lock:
            chat.meta["lost"] = [*chat.meta.get("lost", []), chat.session]
            chat.meta["session"] = session
            chat.meta["preset"] = self._preset
            items = self._items(chat)
            if items:
                chat.meta["recap"] = True
                items.append({"kind": "notice", "code": "memory_lost", "text": ""})
                chat.changed(len(items) - 1)
            self._save(chat)
        return options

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
        and a dsh started later gets them from its patch. dsh knows only the models it started
        with, so one it does not offer needs a restart, once no turn or background job runs."""
        values = plugin_settings.load()
        with self._lock:
            process = self._process
            live = [(sid, self._options.get(sid)) for sid in self._live] if process is not None and process.alive else []
            if any(options and model_value(options, values["provider"], values["model"]) is None for _, options in live):
                self._restart_pending = True
                self._restart_if_idle()
                return
            if not live and values["provider"] != providers.DEEPSEEK:
                self._restart_pending = True  # No open chat tells what dsh offers; the next request restarts it.
        for session_id, options in live:
            if options:
                options = self._select_model(process, session_id, options)
                with self._lock:
                    chat = self._chat_of(session_id)
                    if chat is not None and note_model(chat.meta, options):
                        chat.version += 1
                        self._save()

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
        """Send a message, or hold it for the end of the running turn: dsh takes one at a time."""
        text = text.strip()
        files = [path for path in (files or []) if isinstance(path, str) and posixpath.isabs(path)]
        if not text and not files:
            raise ChatError("empty")
        with self._lock:
            chat = self._chat(session_id)
            if chat.busy:
                chat.hold(text, files)
                self._save()
                return {"version": chat.version}
            # The panel may have closed while the words were recognized, so a waiting release stays.
            self._restart_if_idle()
            chat.busy = True  # Held while dsh starts or resumes, so a second send waits.
            chat.started = time.time()
        return self._prompt(session_id, chat, text, files)

    def _prompt(self, session_id: str, chat: Chat, text: str, files: list[str]) -> dict:
        """Start a turn of a chat already marked busy. If that fails, the chat is as it was and
        no longer busy; the caller keeps the message."""
        kept = None
        try:
            process = self._ensure_live(session_id, chat)
            with self._lock:
                if chat.counted is None or chat.counted[0] != chat.session:
                    nothing = {"total": 0, "cached": 0}
                    chat.counted = (chat.session, token_totals(self._dsh_home, chat.session) or nothing)
                items = self._items(chat)
                earlier = recap(items) if chat.meta.get("recap") else ""
                kept = (len(items), chat.meta.get("title", ""))
                items.append({"kind": "user", "text": text, "files": [posixpath.basename(path) for path in files]})
                chat.sending = None
                if not chat.meta.get("title"):
                    chat.meta["title"] = (text.splitlines() or [posixpath.basename(files[0])])[0][:TITLE_LIMIT]
                chat.changed(len(items) - 1)
                self._write(chat)
                prompt = [{"type": "text", "text": part} for part in (earlier, text) if part]
                # The model opens a linked file with its own tools.
                prompt += [{"type": "resource_link", "uri": "file://" + quote(path), "name": posixpath.basename(path)}
                           for path in files]
                future = process.request("session/prompt", {"sessionId": chat.session, "prompt": prompt})
        except Exception:
            with self._lock:
                chat.busy = False
                if kept is not None:
                    del chat.items[kept[0]]
                    chat.meta["title"] = kept[1]
                    chat.changed()
                self._fail_queued(chat)
                self._save(chat)
                self._release_if_idle()
            raise
        future.add_done_callback(lambda done: self._finish(session_id, done))
        return {"version": chat.version}

    def _send_queued(self, session_id: str, chat: Chat, text: str, files: list[str]) -> None:
        try:
            self._restart_if_idle(chat)
            self._prompt(session_id, chat, text, files)
        except Exception as error:  # noqa: BLE001  Nobody waits for this; the chat shows it.
            import decky
            decky.logger.warning("could not send the queued message: %s", error)
            with self._lock:
                later, chat.queued, chat.sending = chat.queued, None, None
                chat.hold(text, files, failed=True)
                if later is not None:
                    chat.hold(later["text"], later["files"], failed=True)
                self._save()
                self._release_if_idle()

    @staticmethod
    def _fail_queued(chat: Chat) -> None:
        """The turn a message waited for did not end well: the player decides what to do with it."""
        if chat.queued is not None:
            chat.hold("", [], failed=True)

    def unqueue(self, session_id: str) -> dict | None:
        """Take back the held message, to drop it or send it again."""
        with self._lock:
            chat = self._chat(session_id)
            queued, chat.queued = chat.queued, None
            if queued is not None:
                chat.changed(len(self._items(chat)))
                self._save()
            return queued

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
                self._process.notify("session/cancel", {"sessionId": chat.session})

    def answer(self, session_id: str, request_id: str, allow: bool) -> None:
        with self._lock:
            chat = self._chat(session_id)
            for index, item in enumerate(self._items(chat)):
                if item.get("kind") == "permission" and item.get("request") == request_id and item["state"] == "pending":
                    state = "cancelled"
                    if self._process is not None and self._process.alive:
                        try:
                            self._process.respond(json.loads(request_id), {"outcome": {
                                "outcome": "selected", "optionId": "allow-once" if allow else "reject-once"}})
                            state = "allowed" if allow else "rejected"
                        except (OSError, ValueError):  # dsh just went away.
                            pass
                    item["state"] = state
                    self._forget_request(item)
                    chat.changed(index)
                    return
        raise ChatError("no_request")

    @staticmethod
    def _forget_request(item: dict) -> None:
        """An answered approval no longer needs the whole request."""
        item.pop("input", None)
        item.pop("cut", None)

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
            session = chat.session
            live = session in self._live
            self._live.discard(session)
            process = self._process
            (self._dir / f"{session_id}.json").unlink(missing_ok=True)
            self._save()
        if live and process is not None and process.alive:
            try:
                # dsh lets go of the session's files before they are removed.
                process.request("session/close", {"sessionId": session}).result(CLOSE_TIMEOUT)
            except Exception:  # noqa: BLE001  The chat is gone from the plugin either way.
                pass
        for lost in chat.meta.get("lost", []):
            remove_session_files(self._dsh_home, lost)
        remove_session_files(self._dsh_home, session)
        # dsh writes the closed session's summary a moment after answering; take that one too.
        again = threading.Timer(SUMMARY_DELAY, remove_session_files, (self._dsh_home, session))
        again.name = "dsh-forget"
        again.daemon = True
        again.start()

    def clear(self) -> None:
        """Forget every chat, with dsh's records and the screenshots of all of them."""
        with self._start_lock:
            with self._lock:
                if any(chat.busy for chat in self._chats.values()):
                    raise ChatError("chats_busy")
                process, self._process = self._process, None
                ids = list(self._chats)
                self._chats.clear()
                self._live = set()
            if process is not None:
                process.stop()
            for session_id in ids:
                (self._dir / f"{session_id}.json").unlink(missing_ok=True)
            with self._lock:
                self._save()  # After the files went, so there is room for it on a full disk.
            leftovers.clear(self._dsh_home, Path(plugin_settings.load()["workspace"]))

    def _chat(self, session_id: str) -> Chat:
        chat = self._chats.get(session_id)
        if chat is None:
            raise ChatError("unknown_chat")
        return chat

    def _chat_of(self, session: str) -> Chat | None:
        """The chat a dsh session belongs to."""
        return next((chat for chat in self._chats.values() if chat.session == session), None)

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
                chat.meta.pop("recap", None)
                # Every turn says how it ended; a normal end also says how long it took.
                reason = (future.result() or {}).get("stopReason", "end_turn")
                seconds = max(1, round(time.time() - chat.started)) if chat.started else 0
                items.append({"kind": "notice", "code": reason, "text": str(seconds) if reason == "end_turn" else ""})
            ending = items[-1]
            self._expire_requests(chat)
            chat.requests.clear()
            chat.changed()
            self._save(chat)
            if error is not None:
                self._fail_queued(chat)
            following = chat.queued if error is None else None
            if following is not None:
                # The chat stays busy, so the panel keeps following it.
                chat.queued, chat.sending = None, following
                chat.busy = True
                chat.started = time.time()
            idle = not any(c.busy for c in self._chats.values())
            if chat.restart_after and (following is not None or idle and not self._release_pending):
                self._restart_pending = True
            # Stop was pressed, which means the jobs too.
            stopped, chat.restart_after = chat.restart_after, False
            restart = self._restart_pending and idle
            self._has_jobs()  # Remembers a job the turn left, whose end dsh answers by itself.
            self._release_if_idle()
        threading.Thread(target=self._count_tokens, args=(chat, ending), name="dsh-tokens", daemon=True).start()
        # On threads of their own: this one reads dsh's output, which both wait for.
        if following is not None:
            threading.Thread(target=self._send_queued, args=(session_id, chat, following["text"], following["files"]),
                             name="dsh-queued", daemon=True).start()
        elif restart:
            threading.Thread(target=self._restart_if_idle, kwargs={"end_jobs": stopped}, name="dsh-restart",
                             daemon=True).start()
        if self._on_reply is not None:
            try:
                self._on_reply(title, reply, error is not None, session_id)
            except Exception:  # noqa: BLE001  A failed notification must not break the chat.
                pass

    def _count_tokens(self, chat: Chat, ending: dict) -> None:
        """Add what the turn used to the notice that ended it, once dsh has written it down."""
        until = time.monotonic() + TOKENS_TIMEOUT
        while time.monotonic() < until:
            with self._lock:
                if chat.counted is None or self._chats.get(chat.meta["id"]) is not chat:
                    return
                session, before = chat.counted
            now = token_totals(self._dsh_home, session)
            if now is not None and now["total"] > before["total"]:
                with self._lock:
                    if chat.counted != (session, before) or self._chats.get(chat.meta["id"]) is not chat:
                        return
                    chat.counted = (session, now)
                    ending["tokens"] = {key: max(0, now[key] - before[key]) for key in now}
                    index = next((i for i, item in enumerate(self._items(chat)) if item is ending), None)
                    if index is not None:
                        chat.changed(index)
                        self._save(chat)
                return
            time.sleep(0.1)

    def _on_notification(self, method: str, params: dict) -> None:
        if method != "session/update":
            return
        with self._lock:
            chat = self._chat_of(params.get("sessionId", ""))
            update = params.get("update") or {}
            if chat is None or not isinstance(update, dict):
                return
            if update.get("sessionUpdate") == "config_option_update":
                self._on_config(params.get("sessionId", ""), update)
                return
            index = self._apply(self._items(chat), chat, update)
            if index is not None:
                chat.changed(index)
                if not chat.busy and update.get("sessionUpdate") != "usage_update":
                    self._on_own_reply(chat)

    def _on_own_reply(self, chat: Chat) -> None:
        """dsh goes on by itself when a background job ends, and never says when it is done.
        Called with the lock held."""
        self._stirred = time.monotonic()
        if chat.settling is not None:
            chat.settling.cancel()
        chat.settling = threading.Timer(self._settle_delay, self._settle, (chat,))
        chat.settling.name = "dsh-settle"
        chat.settling.daemon = True
        chat.settling.start()

    def _settle(self, chat: Chat) -> None:
        """Save a reply dsh gave by itself, and announce it like any other."""
        with self._lock:
            session_id = chat.meta["id"]
            if chat.busy or self._chats.get(session_id) is not chat:
                return
            self._save(chat)
            last = (self._items(chat) or [{}])[-1]
            if last.get("kind") == "assistant" and not self._has_jobs():
                self._last_job = None
            title = chat.meta.get("title", "")
        if last.get("kind") == "assistant" and self._on_reply is not None:
            try:
                self._on_reply(title, last["text"], False, session_id)
            except Exception:  # noqa: BLE001  A failed notification must not break the chat.
                pass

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
            chat.requests[update.get("toolCallId")] = update.get("rawInput")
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
            chat = self._chat_of(params.get("sessionId", "")) if method == "session/request_permission" else None
            if chat is None:
                if process is not None:
                    if method == "session/request_permission":
                        process.respond(message_id, {"outcome": {"outcome": "selected", "optionId": "reject-once"}})
                    else:
                        process.respond(message_id, error={"code": -32601, "message": f"unsupported: {method}"})
                return
            call = params.get("toolCall") or {}
            tool = call.get("toolCallId")
            items = self._items(chat)
            item = {"kind": "permission", "request": json.dumps(message_id), "tool": tool, "state": "pending"}
            raw = chat.requests.get(tool) or call.get("rawInput")
            if raw:
                item["input"], item["cut"] = whole_input(raw)
            items.append(item)
            chat.changed(len(items) - 1)
            asked = next((item for item in items if item.get("kind") == "tool" and item.get("id") == tool), {})
            what = asked.get("input") or asked.get("title") or call.get("title") or ""
            title = chat.meta.get("title", "")
        if self._on_permission is not None:
            try:
                self._on_permission(title, str(what))
            except Exception:  # noqa: BLE001  A failed notification must not hold up the request.
                pass

    def _on_exit(self, code, stderr: str) -> None:
        with self._lock:
            # The plugin stopped this one itself; a chat may already be starting the next.
            if self._process is None or self._process.alive:
                return
            for chat in self._chats.values():
                if chat.busy:
                    chat.busy = False
                    self._items(chat).append({"kind": "notice", "code": "exited",
                                              "text": (stderr.splitlines() or [f"exit {code}"])[-1][:TEXT_LIMIT]})
                    chat.changed()
                    self._fail_queued(chat)
                    self._save(chat)
            self._live = set()
            self._expire_all_requests()


def _write_json(path: Path, value) -> None:
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    os.replace(temp, path)
