import { callable } from "@decky/api";

/** Mirrors Plugin.get_status() in main.py. */
export interface RuntimeStatus {
  dsh: string;
  platform: string;
  supported: boolean;
  reason: "unsupported_cpu" | "old_glibc" | null;
  glibc: string | null;
  required_glibc: string;
  download_size: number | null;
  installed: boolean;
  has_api_key: boolean;
  voice_supported: boolean;
  voice_installed: boolean;
  voice_download_size: number | null;
  plugin_version: string;
}

export type InstallPhase = "idle" | "downloading" | "verifying" | "unpacking" | "testing" | "done" | "cancelled" | "error";
export type InstallError = "unsupported_cpu" | "disk_space" | "network" | "checksum" | "extract" | "smoke" | "unexpected";

/** Mirrors installer.Installer.snapshot(). */
export interface InstallState {
  phase: InstallPhase;
  done: number;
  total: number;
  error: InstallError | null;
}

export type KeyCheck = "ok" | "invalid" | "network" | "no_models";
export type Permission = "read-only" | "workspace-write" | "danger-full-access";

/** Mirrors settings.DEFAULTS. */
export interface Settings {
  default_permission: Permission;
  workspace: string;
  risk_accepted: boolean;
  /** Show the words while still recording; off waits until X is pressed again. */
  live_voice_text: boolean;
  /** Keep a record of recent games, Steam pages, downloads and device state for the agent. */
  record_activity: boolean;
  /** Shipped skills the player turned off in Settings > Skills. */
  disabled_skills: string[];
  /** The provider and model new chats start with. */
  provider: string;
  model: string;
  /** Show a toast when a reply is done while the panel is closed. */
  notify_on_reply: boolean;
  /** Show a text box under the chat for typing with the on-screen keyboard. */
  show_text_input: boolean;
  /** What the player speaks, as a speech model language code; "" follows Steam's language. */
  voice_language: string;
  /** The reasoning effort chats use; "" keeps the provider's default. */
  reasoning_effort: string;
  /** Folders besides the workspace that "Ask me first" writes in without asking. */
  writable_dirs: string[];
}

/** Mirrors main.Plugin.list_providers(): a provider a key can be added for. */
export interface ProviderInfo {
  id: string;
  name: string;
  /** Where to make a key, as a bare host and path. */
  console: string;
  has_key: boolean;
  /** Chat models from the last key check; empty without a key. */
  models: { id: string; vision: boolean }[];
}
export const DEEPSEEK = "deepseek";
export const listProviders = callable<[], ProviderInfo[]>("list_providers");
/** The model a keyed provider starts on when picked, or null when it has none. */
export const defaultModel = callable<[provider: string], string | null>("default_model");

/** Mirrors agent_context.list_skills(): a shipped skill or one added on the device. */
export interface SkillInfo {
  id: string;
  name: string;
  description: string;
  source: "bundled" | "user";
  enabled: boolean;
}
export const skillsList = callable<[], SkillInfo[]>("skills_list");
export const skillsSetEnabled = callable<[id: string, source: string, enabled: boolean], SkillInfo[]>("skills_set_enabled");
/** The screen as a PNG in the workspace; resolves to its path. */
export const takeScreenshot = callable<[], ChatResult<string>>("take_screenshot");
export const skillsDelete = callable<[id: string], SkillInfo[]>("skills_delete");
/** Copies a folder holding a SKILL.md into the player's skills; `error` is a SkillError code. */
export const skillsAdd = callable<[folder: string], ChatResult<SkillInfo[]>>("skills_add");

/** The reasoning efforts the current model offers; empty until a chat has opened. */
export interface ReasoningOptions { options: { value: string; name: string }[]; current: string | null }
export const reasoningOptions = callable<[], ReasoningOptions>("reasoning_options");

export const getStatus = callable<[], RuntimeStatus>("get_status");
export const startInstall = callable<[], InstallState>("start_install");
export const cancelInstall = callable<[], void>("cancel_install");
export const getInstallState = callable<[], InstallState>("get_install_state");
/** Checks a key and, when it works, saves it and switches new chats to that provider. */
export const addApiKey = callable<[key: string, provider: string], KeyCheck>("use_api_key");

/** The phone hand-off: a page on the local network that takes the key from a phone. */
export interface KeyHandoffState {
  phase: "off" | "waiting" | "saved" | "unavailable";
  url: string | null;
}
export const keyHandoffStart = callable<[language: string, provider: string], KeyHandoffState>("key_handoff_start");
export const keyHandoffState = callable<[], KeyHandoffState>("key_handoff_state");
export const keyHandoffStop = callable<[], void>("key_handoff_stop");
export const getSettings = callable<[], Settings>("get_settings");
/** The installed test build whose notice is still to be shown, or "" (also for a release). */
export const testNotice = callable<[], string>("test_notice");
export const acknowledgeTestNotice = callable<[], void>("acknowledge_test_notice");
export const saveSettings = callable<[changes: Partial<Settings>], Settings>("save_settings");
/** Forgets the recent-activity record; recording goes on while the setting is on. */
export const clearActivity = callable<[], void>("clear_activity");

/** Chat RPCs answer `{ok, value}` or a refusal the frontend translates. */
export type ChatResult<T> = { ok: true; value: T } | { ok: false; error: string; detail: string };

export interface ChatMeta {
  id: string;
  title: string;
  cwd: string;
  created: number;
  updated: number;
  busy?: boolean;
  starred?: boolean;
  preset?: Permission;
  model?: string;
}

/** One entry of a chat transcript; mirrors the items in py_modules/chat.py. */
export type ChatItem =
  | { kind: "user"; text: string; files?: string[] }
  | { kind: "assistant" | "thought"; id: string | null; text: string }
  | { kind: "tool"; id: string; title: string; input: string; status: string; output: string; background?: boolean }
  /** `input` is the whole request while it waits for an answer; `cut` is how many characters it lacks. */
  | { kind: "permission"; request: string; tool: string | null; state: "pending" | "allowed" | "rejected" | "cancelled"; input?: string; cut?: number }
  /** `tokens` is what the turn this notice ended used. */
  | { kind: "notice"; code: string; text: string; tokens?: { total: number; cached: number } };

export type ChatSnapshot =
  | { version: number; unchanged: true }
  // With `from`, `items` holds only the items from that index on; the ones before it
  // are unchanged since the version the poll sent.
  | { version: number; unchanged?: false; busy: boolean; title: string; items: ChatItem[]; from?: number; usage: { used: number; size: number } | null; model: string; preset: Permission; starred: boolean;
      /** When the running turn was sent, in seconds since the epoch; null while idle. */
      started: number | null;
      /** What was added during the running turn, sent when it ends; `failed` when it could not be. */
      queued: QueuedMessage | null };

export interface QueuedMessage { text: string; files: string[]; failed: boolean }

export const chatList = callable<[], ChatResult<ChatMeta[]>>("chat_list");
export const chatNew = callable<[], ChatResult<ChatMeta>>("chat_new");
export const chatSnapshot = callable<[sessionId: string, version: number], ChatResult<ChatSnapshot>>("chat_snapshot");
/** Starts dsh and loads the chat in the background, so the first send has nothing to wait for. */
export const chatPrepare = callable<[sessionId: string], ChatResult<null>>("chat_prepare");
/** Sends a message; while a turn runs it is queued for the end of it. */
export const chatSend = callable<[sessionId: string, text: string, files: string[]], ChatResult<{ version: number }>>("chat_send");
/** Takes back the queued message, to drop it or send it again. */
export const chatUnqueue = callable<[sessionId: string], ChatResult<QueuedMessage | null>>("chat_unqueue");
export const chatUpdate = callable<[sessionId: string, changes: { title?: string; starred?: boolean }], ChatResult<ChatMeta>>("chat_update");
export const chatDelete = callable<[sessionId: string], ChatResult<null>>("chat_delete");
/** Deletes every chat, dsh's records of them and their screenshots. */
export const chatClear = callable<[], ChatResult<null>>("chat_clear");
/** The panel closed: stops dsh now, or after the running turn, to free its memory. */
export const chatRelease = callable<[], ChatResult<null>>("chat_release");
export const chatCancel = callable<[sessionId: string], ChatResult<null>>("chat_cancel");
export const chatAnswer = callable<[sessionId: string, requestId: string, allow: boolean], ChatResult<null>>("chat_answer");

/** Mirrors main.Plugin.voice_status(). */
export interface VoiceStatus {
  supported: boolean;
  installed: boolean;
  download_size: number | null;
  recording: boolean;
}

/** Longest recording; the backend stops the recorder itself at the same limit (voice.MAX_SECONDS). */
export const VOICE_MAX_SECONDS = 120;
export const voiceStatus = callable<[], VoiceStatus>("voice_status");
export const voiceInstallStart = callable<[], InstallState>("voice_install_start");
export const voiceInstallCancel = callable<[], void>("voice_install_cancel");
export const voiceInstallState = callable<[], InstallState>("voice_install_state");
/** Voice RPCs answer like the chat ones; `error` is a VoiceError code. */
/** `language` is a SenseVoice language code ("zh", "en", "auto"...): what the player is expected to speak. */
export const voiceStart = callable<[language: string], ChatResult<null>>("voice_start");
/** Ends the recording and resolves to what was said ("" for silence). */
export const voiceStop = callable<[], ChatResult<string>>("voice_stop");
/** What has been said so far, while still recording ("" before any speech). */
export const voicePreview = callable<[], ChatResult<string>>("voice_preview");
export const voiceCancel = callable<[], void>("voice_cancel");
/** Loudness of the last 2.4 s while recording, oldest first, each 0..1. */
export const voiceLevels = callable<[], number[]>("voice_levels");

export interface LogLine { time: string; level: string; message: string }
/** The newest log entries, oldest first. */
export const getLog = callable<[limit?: number], LogLine[]>("get_log");
export const clearLog = callable<[], void>("clear_log");
/** Where the export folder picker opens: ~/Downloads, or home without it. */
export const getLogExportDirectory = callable<[], string>("get_log_export_directory");
/** Writes the whole log into `directory` and resolves to the file, with ~ for home. */
export const exportLog = callable<[directory: string], string>("export_log");
