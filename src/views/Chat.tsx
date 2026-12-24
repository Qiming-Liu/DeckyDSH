import { FileSelectionType, openFilePicker, toaster } from "@decky/api";
import { DialogButton, Focusable, GamepadButton, Navigation, QuickAccessTab, quickAccessMenuClasses, TextField } from "@decky/ui";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  chatAnswer, chatCancel, chatDelete, chatList, chatNew, ChatItem, ChatMeta, chatPrepare, chatRelease, chatSend,
  ChatSnapshot, chatSnapshot, chatUnqueue, chatUpdate, getSettings, Permission, saveSettings, Settings, takeScreenshot,
  testNotice, acknowledgeTestNotice,
} from "../utils/backend";
import { basename, blocks, contextUsed, copyText, errorText, refused, Tool } from "../utils/chat";
import { onWantedChat, takeWantedChat } from "../utils/openChat";
import { setPanelVisible } from "../utils/panel";
import { PLUGIN_NAME, useT } from "../utils/i18n";
import { openSettingsAt, SETTINGS_ROUTE } from "../utils/routes";
import { colors, mono } from "../utils/theme";
import { Item, WorkBlock } from "./chat/Messages";
import { usePanelSize } from "./chat/usePanelSize";
import { useVoice } from "./chat/useVoice";
import { Elapsed, Glyph, Icon, IconButton, ICONS, LiveWaveform, MenuEntry, PanelDialog, PanelDialogSpec, Popover, RoundButton } from "./chat/widgets";

type Full = Extract<ChatSnapshot, { busy: boolean }>;
const POLL_BUSY_MS = 400;
// dsh also writes by itself, once a background job ends.
const POLL_IDLE_MS = 3000;
const NOTICE_MS = 3500;
// Y and X do nothing this long once an approval waits for them: the press may have been meant for something else.
const ANSWER_DELAY_MS = 1000;
// Decky pads the top of a panel; the chat title sits right under the plugin name instead.
const TITLE_PULL = 12;

// Steam hides its focus colour under inline backgrounds, so every control
// that sets one has a focus rule here. Sizes are compact: Big Picture is often
// scaled up, and the space is better spent on text.
const CSS = `
.dsh-btn.gpfocus, .dsh-item.gpfocus { background: #dcdedf !important; color: #0e141b !important; }
.dsh-round.gpfocus, .dsh-pill.gpfocus { box-shadow: 0 0 0 2px #1a9fff !important; }
.dsh-msg.gpfocus { background: rgba(255,255,255,.06); border-radius: 4px; }
.dsh-list { overflow-y: auto !important; scrollbar-width: none; }
.dsh-list::-webkit-scrollbar { display: none !important; }
.dsh-composer .DialogInput, .dsh-composer input { background: transparent !important; border: none !important; box-shadow: none !important; padding: 0 2px !important; height: 28px !important; min-height: 0 !important; font-size: 14px !important; }
.dsh-composer .gamepaddialog_Field_S-_La, .dsh-composer [class*="Field"] { padding: 0 !important; margin: 0 !important; }
`;

// Decky's Quick Access title casts a shadow over whatever sits under it; the
// chat title sits right there, so the shadow goes while the chat is open.
const TITLE_CSS = quickAccessMenuClasses?.Title ? `.${quickAccessMenuClasses.Title} { box-shadow: none !important; }` : "";

// Taking a screenshot waits this long for the Quick Access menu to slide away.
const SHOT_DELAY_MS = 700;
// What an empty chat offers to ask.
const EXAMPLES = ["chatExample1", "chatExample2", "chatExample3", "chatExample4"] as const;
// What the next message carries, kept while the panel is closed: for a screenshot,
// or because the player went back to the game with words half typed. A message dsh did
// not take stays too; its chat is null when none could be started.
type Failed = { chat: string | null; text: string; files: string[] };
// Set by the panel on screen, which shows a draft that arrives after it opened.
let showDraft: ((text: string) => void) | null = null;
const kept: { files: string[]; draft: string; failed: Failed | null } = { files: [], draft: "", failed: null };

/** The Quick Access chat, laid out like the design: fixed header and composer, scrolling messages. */
export default function Chat({ noKey }: { noKey?: boolean }) {
  const t = useT();
  const [chats, setChats] = useState<ChatMeta[]>([]);
  const [current, setCurrent] = useState<string | null>(null);
  const [snapshot, setSnapshot] = useState<Full | null>(null);
  // Kept outside the component too: taking a screenshot closes the Quick Access menu.
  const [files, setFilesState] = useState<string[]>(() => kept.files);
  const setFiles = (next: string[] | ((previous: string[]) => string[])) => setFilesState(previous => {
    kept.files = typeof next === "function" ? next(previous) : next;
    return kept.files;
  });
  const [error, setError] = useState<string | null>(null);
  // Voice problems ("didn't catch that") show briefly above the talk button, not in the chat.
  const [notice, setNotice] = useState<string | null>(null);
  // A chat is being started, which takes a few seconds while dsh starts.
  const [starting, setStarting] = useState(false);
  const newChat = useRef<Promise<string | null> | null>(null);
  // What was just said, shown until dsh has it in the chat.
  const [sending, setSending] = useState<string | null>(null);
  // A message dsh did not take (it could not start, the network was down): kept to send again.
  const [failed, setFailedState] = useState<Failed | null>(() => kept.failed);
  const setFailed = (next: Failed | null) => { kept.failed = next; setFailedState(next); };
  const [settings, setSettings] = useState<Settings | null>(null);
  const [draft, setDraftState] = useState(() => kept.draft);
  const setDraft = (text: string) => { kept.draft = text; showDraft?.(text); };
  useEffect(() => { showDraft = setDraftState; return () => { showDraft = null; }; }, []);
  const [open, setOpen] = useState<Record<number, boolean>>({});
  const [busySince, setBusySince] = useState<number | null>(null);
  const [menu, setMenu] = useState<"session" | "history" | "permission" | "add" | null>(null);
  const composer = useRef<HTMLDivElement>(null);
  const [dialog, setDialog] = useState<PanelDialogSpec | null>(null);
  const ask = (title: string, body: string, danger = false) => new Promise<boolean>(resolve => {
    setDialog({ title, body, danger, onClose: ok => { setDialog(null); resolve(ok); } });
  });
  const version = useRef(0);
  // The chat on screen and its snapshot, for merging partial snapshots in refresh().
  const currentRef = useRef<string | null>(null);
  currentRef.current = current;
  const shownRef = useRef<{ id: string; snapshot: Full } | null>(null);
  const root = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLDivElement>(null);
  // Steam draws its own scrollbar with arrow buttons and hides it when idle, so the panel draws one that is always there.
  const [bar, setBar] = useState<{ top: number; size: number } | null>(null);
  const updateBar = () => {
    const element = list.current;
    if (!element) return;
    const { scrollTop, scrollHeight, clientHeight } = element;
    setBar(scrollHeight > clientHeight + 1
      ? { size: clientHeight / scrollHeight * 100, top: scrollTop / scrollHeight * 100 }
      : null);
  };

  const { height, pull } = usePanelSize(root);

  const loadList = async () => {
    const result = await chatList();
    if (result.ok) setChats(result.value);
    return result.ok ? result.value : [];
  };

  const refresh = async (id: string, force = false): Promise<void> => {
    const result = await chatSnapshot(id, force ? 0 : version.current);
    if (!result.ok) {
      // Settings can delete every chat while the panel is only hidden.
      if (result.error === "unknown_chat" && id === currentRef.current) { setCurrent(null); showFirstOrNew(await loadList(), id); return; }
      setError(errorText(t, result));
      return;
    }
    const value = result.value;
    // An answer for a chat no longer on screen changes nothing.
    if (value.unchanged || id !== currentRef.current) return;
    let next: Full = value;
    if (value.from !== undefined) {
      const shown = shownRef.current;
      // Partial answers build on the snapshot on screen; without a matching one, ask for all.
      if (!shown || shown.id !== id || value.from > shown.snapshot.items.length) return refresh(id, true);
      // Unchanged items keep their objects, so their components skip re-rendering.
      next = { ...value, items: shown.snapshot.items.slice(0, value.from).concat(value.items) };
    }
    version.current = value.version;
    shownRef.current = { id, snapshot: next };
    setSnapshot(next);
  };

  // With no chat to show, a new one opens straight away, ready for the first word.
  const showFirstOrNew = (list: ChatMeta[], except?: string) => {
    const first = list.find(chat => chat.id !== except);
    if (first) setCurrent(first.id);
    else void startChat();
  };

  // A test build says so once, the first time the panel opens after it is installed.
  useEffect(() => {
    void testNotice().then(build => {
      if (!build) return;
      setDialog({ title: t("testBuildTitle", { version: build }), body: t("testBuildNotice"), ok: t("testBuildOk"), alert: true,
        onClose: () => { setDialog(null); void acknowledgeTestNotice().catch(() => undefined); } });
    }).catch(() => undefined);
  }, []);

  useEffect(() => {
    void getSettings().then(setSettings);
    // A reply notification that opened the panel names the chat to show.
    const wanted = takeWantedChat();
    void loadList().then(list => {
      if (wanted && list.some(chat => chat.id === wanted)) setCurrent(wanted);
      else showFirstOrNew(list);
    });
    // In a game the panel is only hidden, so the notification reaches it while mounted.
    return onWantedChat(() => { const id = takeWantedChat(); if (id) setCurrent(id); });
  }, []);

  useEffect(() => {
    version.current = 0;
    shownRef.current = null;
    setSnapshot(null);
    setOpen({});
    setSending(null);
    if (current) {
      void refresh(current, true);
      // dsh starts and loads this chat while the player is still talking; a failure
      // here shows up when sending instead. The chat may have changed: dsh can have lost it.
      void chatPrepare(current).then(() => refresh(current)).catch(() => undefined);
    }
  }, [current]);

  useEffect(() => {
    // The running clock ticks in <Elapsed>, so the chat does not re-render every second.
    // The backend says when the turn was sent, so the clock goes on after the panel was closed.
    if (!snapshot?.busy) { setBusySince(null); return; }
    const started = snapshot.started ? snapshot.started * 1000 : null;
    setBusySince(previous => started ?? previous ?? Date.now());
  }, [snapshot?.busy, snapshot?.started]);

  useEffect(() => {
    if (!notice) return;
    const timer = setTimeout(() => setNotice(null), NOTICE_MS);
    return () => clearTimeout(timer);
  }, [notice]);

  // dsh holds hundreds of MB while idle, so it stops a minute after the panel closes
  // and the agent has finished, and starts again when the panel opens. Outside a game
  // Quick Access unmounts the panel; in a game it may only hide its window, which is
  // not the window this code runs in.
  useEffect(() => {
    const page = root.current?.ownerDocument;
    if (!page) return;
    setPanelVisible(!page.hidden);
    const onVisibility = () => {
      setPanelVisible(!page.hidden);
      if (page.hidden) {
        void leave();
        void chatRelease().catch(() => undefined);
      } else {
        comeBack();
        if (current) void chatPrepare(current).catch(() => undefined);
      }
    };
    page.addEventListener("visibilitychange", onVisibility);
    return () => page.removeEventListener("visibilitychange", onVisibility);
  }, [current]);
  useEffect(() => () => { setPanelVisible(false); void chatRelease().catch(() => undefined); }, []);

  useEffect(() => {
    if (!current || !snapshot) return;
    const timer = setInterval(() => {
      if (snapshot.busy || !root.current?.ownerDocument.hidden) void refresh(current);
    }, snapshot.busy ? POLL_BUSY_MS : POLL_IDLE_MS);
    return () => clearInterval(timer);
  }, [current, snapshot?.busy]);

  // Scroll the message list only: scrollIntoView would also scroll Decky's panel under its title.
  useEffect(() => {
    if (list.current) list.current.scrollTop = list.current.scrollHeight;
    updateBar();
  }, [snapshot?.version, height, error, sending, failed, starting]);

  const openNew = async () => {
    setError(null);
    const result = await chatNew().catch(refused);
    if (!result.ok) { setError(errorText(t, result)); return null; }
    await loadList().catch(() => undefined);
    setCurrent(result.value.id);
    return result.value.id;
  };
  // Pressing again while one starts waits for that one.
  const startChat = () => {
    if (!newChat.current) {
      setStarting(true);
      newChat.current = openNew().finally(() => { newChat.current = null; setStarting(false); });
    }
    return newChat.current;
  };

  const send = async (spoken: string) => {
    if (!spoken && !files.length) return;
    await sendNow(spoken, files);
  };
  const sendNow = async (text: string, files: string[]) => {
    setError(null);
    // Shown at once; dsh may still be starting or loading the chat.
    setSending(text);
    // What was said or typed is kept on a failure, so it costs one press, not saying it again.
    const keep = (chat: string | null) => {
      const before = kept.failed?.chat === chat ? kept.failed : null;
      setSending(null);
      setFiles([]);
      setFailed({ chat, text: [before?.text, text].filter(Boolean).join("\n\n"), files: [...new Set([...(before?.files ?? []), ...files])] });
    };
    const id = current ?? await startChat();
    if (!id) { keep(null); return; }
    const result = await chatSend(id, text, files).catch(refused);
    if (!result.ok) {
      keep(id);
      // The player may have switched chats while dsh was starting.
      if (currentRef.current === id) setError(errorText(t, result));
      return;
    }
    setFiles([]);
    await refresh(id, true).catch(() => undefined);
    setSending(null);
    void loadList();
  };

  const choosePreset = async (preset: Permission) => {
    const values = settings ?? await getSettings();
    if (preset === "danger-full-access" && !values.risk_accepted
      && !await ask(t("riskConfirmTitle"), t("safetyWarning"), true)) return;
    const saved = await saveSettings({ default_permission: preset, risk_accepted: values.risk_accepted || preset === "danger-full-access" });
    setSettings(saved);
    if (current && snapshot && !snapshot.items.length && !snapshot.busy) {
      // An empty chat has nothing to keep: start it again with the new mode.
      await chatDelete(current);
      await startChat();
      // dsh changes modes only between turns.
      if ((await loadList()).some(chat => chat.busy)) toaster.toast({ title: PLUGIN_NAME, body: t("permissionAfterTurn") });
    } else if (current) {
      toaster.toast({ title: PLUGIN_NAME, body: t("permissionNextChat") });
    }
  };

  const meta = chats.find(chat => chat.id === current);
  const busy = snapshot?.busy ?? false;
  const queued = snapshot?.queued ?? null;
  // Not sent: refused at once, or its turn came and dsh could not take it.
  const unsent = failed && (failed.chat ?? current) === current ? failed : queued?.failed ? queued : null;
  const unqueue = async () => {
    if (!current) return null;
    const result = await chatUnqueue(current);
    if (!result.ok) { setError(errorText(t, result)); return null; }
    await refresh(current, true);
    return result.value;
  };
  const takeUnsent = async () => {
    if (unsent !== failed) return unqueue();
    setFailed(null);
    return failed;
  };
  const preset: Permission = snapshot?.preset ?? settings?.default_permission ?? "workspace-write";
  const full = preset === "danger-full-access";

  const close = () => setMenu(null);

  const sessionItems = (): MenuEntry[] => {
    if (!current) return [];
    const id = current;
    return [
      { label: t("menuSchedule"), icon: ICONS.clock, disabled: true },
      { label: t("menuSkill"), icon: ICONS.book, disabled: true },
      "-",
      { label: t("menuCopyId"), icon: ICONS.copy, onSelect: () => { void copyText(id).then(() => toaster.toast({ title: PLUGIN_NAME, body: t("copied") })); } },
      "-",
      { label: meta?.starred ? t("menuUnstar") : t("menuStar"), icon: ICONS.star, onSelect: () => { void chatUpdate(id, { starred: !meta?.starred }).then(loadList); } },
      { label: t("menuRename"), icon: ICONS.pencil, onSelect: () => {
        setDialog({ title: t("renameTitle"), input: meta?.title ?? "", onClose: (ok, value) => {
          setDialog(null);
          if (ok && value.trim()) void chatUpdate(id, { title: value.trim() }).then(loadList);
        } });
      } },
      "-",
      { label: t("menuDelete"), icon: ICONS.trash, danger: true, onSelect: () => {
        void ask(t("deleteTitle"), t("deleteBody"), true).then(async ok => {
          if (!ok) return;
          const result = await chatDelete(id);
          if (!result.ok) { setError(errorText(t, result)); return; }
          showFirstOrNew(await loadList(), id);
        });
      } },
    ];
  };

  const historyItems = (): MenuEntry[] => {
    const others = chats.filter(chat => chat.id !== current)
      .sort((a, b) => Number(!!b.starred) - Number(!!a.starred));
    return others.length
      // A chat whose turn is still running stands out, so it is easy to go back to.
      ? others.map(chat => ({ label: (chat.starred ? "★ " : "") + (chat.title || t("chatUntitled")), note: chat.busy ? t("chatRunningNow") : undefined, onSelect: () => setCurrent(chat.id) }))
      : [{ label: t("chatNoHistory"), disabled: true }];
  };

  const permissionItems = (): MenuEntry[] => [
    { label: t("approvalRead"), icon: ICONS.eye, selected: preset === "read-only", onSelect: () => { void choosePreset("read-only"); } },
    { label: t("permissionLabelAsk"), icon: ICONS.hand, selected: preset === "workspace-write", onSelect: () => { void choosePreset("workspace-write"); } },
    { label: t("permissionLabelFull"), icon: ICONS.ban, selected: full, onSelect: () => { void choosePreset("danger-full-access"); } },
  ];

  const addItems = (): MenuEntry[] => [
    { label: t("addFile"), icon: ICONS.file, onSelect: () => {
      void openFilePicker(FileSelectionType.FILE, settings?.workspace ?? "/home").then(picked => {
        if (picked?.realpath) setFiles(previous => [...new Set([...previous, picked.realpath])]);
      }).catch(() => undefined);
    } },
    { label: t("addScreenshot"), icon: ICONS.camera, onSelect: () => { void screenshot(); } },
    "-",
    // Skills are turned on and off in Settings; the agent picks the one a request needs.
    { label: t("addSkill"), icon: ICONS.book, onSelect: () => openSettingsAt("skills") },
  ];
  // The panel closes so the game is in the picture, then opens again with the shot attached.
  const screenshot = async () => {
    Navigation.CloseSideMenus();
    await new Promise(resolve => setTimeout(resolve, SHOT_DELAY_MS));
    const result = await takeScreenshot();
    if (result.ok) setFiles(previous => [...new Set([...previous, result.value])]);
    Navigation.OpenQuickAccessMenu(QuickAccessTab.Decky);
    if (!result.ok) setNotice(t("addScreenshotFailed"));
  };
  // Menus from the button row open right above it, however tall the composer is.
  const menuBottom = () => {
    const box = root.current?.getBoundingClientRect();
    const top = composer.current?.getBoundingClientRect().top;
    return box && top !== undefined ? box.bottom - top + 4 : 84;
  };

  const { voice, heard, recordSince, talk, discard, leave, comeBack } = useVoice({
    t, liveText: settings?.live_voice_text ?? true, language: settings?.voice_language ?? "", blocked: sending !== null, send, notify: setNotice,
    keep: words => setDraft([kept.draft, words].filter(Boolean).join(" ")),
  });
  const pending = snapshot?.items.find((item): item is Extract<ChatItem, { kind: "permission" }> =>
    item.kind === "permission" && item.state === "pending");
  // Until what was said is on its way, Y and X belong to the recording.
  const talking = voice !== "idle";
  const answerable = pending && !talking ? pending.request : null;
  const waits = useRef<{ request: string | null; since: number }>({ request: null, since: 0 });
  if (waits.current.request !== answerable) waits.current = { request: answerable, since: Date.now() };
  const answer = (allow: boolean) => {
    if (Date.now() - waits.current.since < ANSWER_DELAY_MS) return;
    if (current && pending) void chatAnswer(current, pending.request, allow).then(() => refresh(current));
  };
  const stop = () => { if (current) void chatCancel(current); };
  const page = (direction: number) => {
    const element = list.current;
    if (element) element.scrollTop += direction * element.clientHeight * 0.85;
  };
  // Y sends what was said, answers yes, or talks (also while a turn runs, to add more);
  // X drops a recording, answers no, stops a running turn, or starts a chat. B stays Steam's Back, so a running turn never
  // traps the player in the panel.
  const listening = voice === "recording";
  const yAction = answerable ? () => answer(true) : () => { void talk(); };
  const xAction = talking ? discard : answerable ? () => answer(false) : busy ? stop : () => { void startChat(); };
  const yLabel = answerable ? t("chatAllow") : listening ? t("voiceSend") : busy ? t("chatAddMore") : t("voiceTalk");
  const xLabel = talking ? t("cancel") : answerable ? t("chatReject") : busy ? t("chatStop") : t("padNewChat");
  // Stable callbacks and memoized blocks let unchanged messages skip re-rendering.
  const refreshRef = useRef(refresh);
  refreshRef.current = refresh;
  const onAnswer = useCallback((request: string, allow: boolean) => {
    const id = currentRef.current;
    if (id) void chatAnswer(id, request, allow).then(() => refreshRef.current(id));
  }, []);
  const onToggle = useCallback((index: number) => setOpen(previous => ({ ...previous, [index]: !(previous[index] ?? false) })), []);
  const items = snapshot?.items;
  const shownBlocks = useMemo(() => items ? blocks(items) : [], [items]);
  const tools = useMemo(() => new Map((items ?? []).filter((item): item is Tool => item.kind === "tool").map(tool => [tool.id, tool])), [items]);
  // A chat reports usage only after its first turn; until then it is empty, not unknown.
  const used = contextUsed(snapshot?.usage) || (snapshot ? "0%" : "");

  return <Focusable ref={root} onSecondaryButton={xAction} onSecondaryActionDescription={xLabel}
    onOptionsButton={yAction} onOptionsActionDescription={yLabel}
    onMenuButton={() => setMenu(current ? "session" : null)} onMenuActionDescription={t("padMenu")}
    onButtonDown={event => {
      if (event.detail.button === GamepadButton.TRIGGER_LEFT) page(-1);
      else if (event.detail.button === GamepadButton.TRIGGER_RIGHT) page(1);
    }}
    style={{ position: "relative", height: height ?? undefined, marginTop: -TITLE_PULL, marginBottom: -pull, boxSizing: "border-box", padding: "0 14px", display: "flex", flexDirection: "column", gap: 6, fontSize: 14, lineHeight: 1.5, color: colors.text }}>
    <style>{CSS + TITLE_CSS}</style>

    <Focusable flow-children="horizontal" style={{ flexShrink: 0, display: "flex", alignItems: "center", gap: 2 }}>
      <DialogButton className="dsh-btn" onClick={() => setMenu(current ? "session" : null)}
        style={{ flex: 1, minWidth: 0, height: 32, padding: "0 4px", background: "transparent", display: "flex", alignItems: "center", gap: 4, fontSize: 15, fontWeight: 500, textAlign: "left" }}>
        <span style={{ minWidth: 0, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{meta?.starred ? "★ " : ""}{meta?.title || t("chatUntitled")}</span>
        <Icon size={14} color={colors.muted}><path d="m6 9 6 6 6-6" /></Icon>
      </DialogButton>
      <IconButton label={t("chatNew")} onClick={() => { void startChat(); }}><path d="M12 5v14M5 12h14" /></IconButton>
      <IconButton label={t("chatHistory")} onClick={() => { void loadList(); setMenu("history"); }}><path d="M3 12a9 9 0 1 0 3-6.7L3 8" /><path d="M3 3v5h5M12 7v5l3 2" /></IconButton>
      <IconButton label={t("settings")} onClick={() => { Navigation.Navigate(SETTINGS_ROUTE); Navigation.CloseSideMenus(); }}>
        <path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12" /><circle cx="16" cy="6" r="2" /><circle cx="10" cy="12" r="2" /><circle cx="18" cy="18" r="2" />
      </IconButton>
    </Focusable>

    {/* The conversation sits in its own frame, so where it starts and ends is clear. */}
    <div style={{ flex: 1, minHeight: 0, position: "relative", border: "1px solid rgba(255,255,255,.1)", borderRadius: 6, background: "rgba(0,0,0,.18)", padding: "6px 12px 6px 8px" }}>
      <div aria-hidden="true" style={{ position: "absolute", top: 6, bottom: 6, right: 3, width: 4, borderRadius: 2, background: "rgba(255,255,255,.06)" }}>
        {bar && <div style={{ position: "absolute", left: 0, right: 0, top: `${bar.top}%`, height: `${bar.size}%`, borderRadius: 2, background: "rgba(255,255,255,.45)" }} />}
      </div>
      <Focusable ref={list} className="dsh-list" onScroll={updateBar} style={{ height: "100%", display: "flex", flexDirection: "column", gap: 8 }}>
        {noKey && <div style={{ border: "1px solid rgba(245,185,66,.45)", background: "rgba(245,185,66,.08)", borderRadius: 4, padding: "8px 10px", display: "flex", flexDirection: "column", gap: 6 }}>
          <div style={{ fontSize: 13, color: colors.warning }}>{t("chatNoKey")}</div>
          <DialogButton className="dsh-btn" onClick={() => openSettingsAt("model")}
            style={{ width: "auto", minWidth: 0, height: 30, padding: "0 12px", fontSize: 13, alignSelf: "flex-start", background: colors.button }}>{t("chatNoKeyOpen")}</DialogButton>
        </div>}
        {!snapshot || snapshot.items.length === 0
          ? sending === null && !unsent && <>
            <div style={{ color: colors.muted, fontSize: 13 }}>{t(starting ? "chatStarting" : "chatEmpty")}</div>
            {/* One press asks; each is something a shipped skill answers. */}
            {snapshot && !busy && EXAMPLES.map(key => <DialogButton key={key} className="dsh-btn" onClick={() => { void send(t(key)); }}
              style={{ width: "100%", minWidth: 0, height: "auto", minHeight: 32, padding: "5px 10px", fontSize: 13, lineHeight: 1.35, textAlign: "left", whiteSpace: "normal", background: "rgba(255,255,255,.06)", color: colors.soft, flexShrink: 0 }}>{t(key)}</DialogButton>)}
          </>
          : shownBlocks.map(block => block.type === "work"
            ? <WorkBlock key={block.index} t={t} block={block} live={busy && block.last}
              open={open[block.index] ?? false} onToggle={onToggle} />
            : <Item key={block.index} t={t} item={block.item}
              tool={block.item.kind === "permission" && block.item.tool ? tools.get(block.item.tool) : undefined}
              talking={block.item.kind === "permission" && talking} onAnswer={onAnswer} />)}
        {sending !== null && <>
          <div style={{ alignSelf: "flex-end", maxWidth: "88%", background: "rgba(26,159,255,.18)", border: "1px solid rgba(124,196,255,.25)", borderRadius: 10, padding: "6px 10px", whiteSpace: "pre-wrap", overflowWrap: "anywhere", opacity: .7 }}>{sending}</div>
          <div style={{ color: colors.accentText, fontSize: 13 }}>{t("chatSending")}</div>
        </>}
        {starting && sending === null && snapshot && snapshot.items.length > 0 && <div style={{ color: colors.accentText, fontSize: 13 }}>{t("chatStarting")}</div>}
        {busy && sending === null && <div style={{ color: colors.accentText, fontSize: 13 }}>{t("chatThinking")}</div>}
        {queued && !queued.failed && <Focusable flow-children="horizontal" style={{ alignSelf: "flex-end", maxWidth: "88%", display: "flex", alignItems: "flex-start", gap: 6 }}>
          <div style={{ minWidth: 0, display: "flex", flexDirection: "column", alignItems: "flex-end", gap: 2 }}>
            <div style={{ background: "rgba(26,159,255,.1)", border: "1px dashed rgba(124,196,255,.35)", borderRadius: 10, padding: "6px 10px", whiteSpace: "pre-wrap", overflowWrap: "anywhere", opacity: .8 }}>
              {queued.text || queued.files.map(basename).join(", ")}
            </div>
            <div style={{ color: colors.muted, fontSize: 12 }}>{t("chatQueued")}</div>
          </div>
          <RoundButton label={t("chatQueuedCancel")} background={colors.button} color={colors.text} size={26} onClick={() => { void unqueue(); }}>
            <path d="M6 6l12 12M18 6 6 18" />
          </RoundButton>
        </Focusable>}
        {unsent && <Focusable flow-children="horizontal" style={{ alignSelf: "flex-end", maxWidth: "94%", display: "flex", alignItems: "flex-start", gap: 6 }}>
          <div style={{ minWidth: 0, display: "flex", flexDirection: "column", alignItems: "flex-end", gap: 2 }}>
            <div style={{ background: "rgba(227,91,91,.1)", border: "1px dashed rgba(227,91,91,.55)", borderRadius: 10, padding: "6px 10px", whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
              {unsent.text || unsent.files.map(basename).join(", ")}
            </div>
            <div style={{ color: colors.danger, fontSize: 12 }}>{t("chatFailed")}</div>
          </div>
          <RoundButton label={t("retry")} background={colors.soft} color="#0e141b" size={26} disabled={sending !== null || busy}
            onClick={() => { void takeUnsent().then(message => { if (message) return sendNow(message.text, message.files); }); }}>
            <path d="M20 12a8 8 0 1 1-2.6-5.9M20 4v5h-5" />
          </RoundButton>
          <RoundButton label={t("chatFailedDrop")} background={colors.button} color={colors.text} size={26} onClick={() => { setError(null); void takeUnsent(); }}>
            <path d="M6 6l12 12M18 6 6 18" />
          </RoundButton>
        </Focusable>}
        {error && <div style={{ color: colors.danger, fontSize: 13 }}>{error}</div>}
      </Focusable>
    </div>

    <div ref={composer} className="dsh-composer" style={{ position: "relative", flexShrink: 0, display: "flex", flexDirection: "column", gap: 4 }}>
      {notice && <div role="alert" style={{ position: "absolute", left: 0, right: 0, bottom: 48, zIndex: 5, display: "flex", justifyContent: "center", pointerEvents: "none" }}>
        <div style={{ position: "relative", maxWidth: "90%", background: "#3d4450", color: colors.text, fontSize: 13, lineHeight: 1.4, padding: "6px 12px", borderRadius: 6, boxShadow: "0 6px 18px rgba(0,0,0,.5)", textAlign: "center", overflowWrap: "anywhere" }}>
          {notice}
          <span style={{ position: "absolute", left: "50%", bottom: -5, width: 10, height: 10, background: "#3d4450", transform: "translateX(-50%) rotate(45deg)" }} />
        </div>
      </div>}
      {files.length > 0 && <Focusable flow-children="horizontal" style={{ display: "flex", flexWrap: "wrap", gap: 4 }}>
        {files.map(path => <DialogButton key={path} className="dsh-btn" aria-label={t("removeFile", { name: basename(path) })}
          onClick={() => setFiles(previous => previous.filter(entry => entry !== path))}
          style={{ width: "auto", minWidth: 0, height: 24, padding: "0 8px", fontSize: 12, background: colors.button }}>{basename(path)} ✕</DialogButton>)}
      </Focusable>}
      {/* Typing is opt-in (Settings > Show text input); voice stays on the row below. Words
          kept from a recording the closed panel ended show here either way. */}
      {(settings?.show_text_input || draft) && !listening && <Focusable flow-children="horizontal" style={{ display: "flex", alignItems: "center", gap: 4 }}>
        <div style={{ flex: 1, minWidth: 0 }}>
          <TextField {...{ placeholder: t("chatPlaceholder") }} value={draft} onChange={event => setDraft(event.currentTarget.value)} />
        </div>
        <RoundButton label={t("chatSend")} background={colors.soft} color="#0e141b" size={28}
          disabled={sending !== null || (!draft.trim() && !files.length)}
          onClick={() => { const text = draft.trim(); setDraft(""); void send(text); }}>
          <path d="M12 19V5M6 11l6-6 6 6" />
        </RoundButton>
        {!settings?.show_text_input && <RoundButton label={t("chatFailedDrop")} background={colors.button} color={colors.text} size={28} onClick={() => setDraft("")}>
          <path d="M6 6l12 12M18 6 6 18" />
        </RoundButton>}
      </Focusable>}
      {voice !== "idle" && heard && <div aria-live="polite" style={{ border: "1px dashed rgba(255,255,255,.18)", borderRadius: 4, padding: "4px 8px", fontSize: 13, lineHeight: 1.45, maxHeight: 80, overflowY: "auto", color: colors.muted, whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{heard}</div>}
      <Focusable flow-children="horizontal" style={{ display: "flex", alignItems: "center", gap: 4 }}>
        {/* The two small buttons sit close together, apart from the talk button; while
            recording they make room for the red bar. */}
        <div style={{ display: listening ? "none" : "flex", flexShrink: 0 }}>
          <IconButton label={t("add")} onClick={() => setMenu("add")} height={40}><path d="M12 5v14M5 12h14" /></IconButton>
          <IconButton label={full ? t("permissionLabelFull") : preset === "read-only" ? t("approvalRead") : t("permissionLabelAsk")} onClick={() => setMenu("permission")} height={40} color={full ? colors.warning : colors.soft}>
            {full ? ICONS.ban : preset === "read-only" ? ICONS.eye : ICONS.hand}
          </IconButton>
        </div>
        {listening
            // Recording: a red bar with the live waveform, a round ✕ (X) to drop it, Send (Y).
          ? <div style={{ flex: 1, minWidth: 0, display: "flex", alignItems: "center", gap: 6 }}>
              <LiveWaveform since={recordSince} label={t("voiceRecording")} />
              <RoundButton label={t("cancel")} background={colors.button} color={colors.text} size={36} onClick={discard}>
                <path d="M6 6l12 12M18 6 6 18" />
              </RoundButton>
              <DialogButton className="dsh-pill" onClick={() => { void talk(); }}
                style={{ flex: "0 0 auto", width: "auto", minWidth: 0, height: 40, padding: "0 12px", borderRadius: 20, background: colors.soft, color: "#0e141b", fontSize: 14, fontWeight: 700, display: "flex", alignItems: "center", gap: 5, whiteSpace: "nowrap" }}>
                <Glyph letter="Y" dark size={18} />{t("voiceSend")}
              </DialogButton>
            </div>
          : busy
            ? <div role="status" style={{ flex: 1, minWidth: 0, height: 40, boxSizing: "border-box", borderRadius: 20, background: "rgba(255,255,255,.06)", padding: "0 5px 0 12px", display: "flex", alignItems: "center", gap: 6, fontSize: 13, color: colors.muted }}>
            <span style={{ flex: 1, minWidth: 0, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>{pending ? t("chatWaiting") : t("chatRunning")} · <Elapsed since={busySince} /></span>
            {!pending && <span style={{ flexShrink: 0, display: "flex", alignItems: "center", gap: 3, fontSize: 11, color: colors.soft }}><Glyph letter="Y" /> {t("chatAddMore")}</span>}
            {/* One red button is both the X hint and the stop control; while an approval waits, X answers it instead. */}
            <DialogButton className="dsh-pill" aria-label={t("chatStop")} onClick={stop}
              style={{ flex: "0 0 auto", width: "auto", minWidth: 0, height: 30, padding: "0 10px 0 6px", borderRadius: 15, background: colors.danger, color: colors.text, fontSize: 12, fontWeight: 700, display: "flex", alignItems: "center", gap: 4, whiteSpace: "nowrap" }}>
              {pending ? <Icon size={14}><rect x="6" y="6" width="12" height="12" rx="2" fill="currentColor" stroke="none" /></Icon> : <Glyph letter="X" size={16} />}
              {t("chatStop")}
            </DialogButton>
          </div>
            : <DialogButton className="dsh-pill" disabled={voice === "recognizing" || sending !== null} onClick={() => { void talk(); }}
              style={{ flex: "0 0 auto", width: "auto", minWidth: 0, height: 40, padding: "0 18px", borderRadius: 20, background: colors.soft, color: "#0e141b", fontSize: 14, fontWeight: 700, opacity: voice === "recognizing" || sending !== null ? 0.7 : 1, display: "flex", alignItems: "center", justifyContent: "center", gap: 6, whiteSpace: "nowrap" }}>
              {voice === "recognizing" ? t("voiceRecognizing") : sending !== null ? t("chatSending")
                : <>{t("voiceBefore")}<Glyph letter="Y" dark size={18} />{t("voiceAfter")}</>}
              <Icon size={17}>{ICONS.mic}</Icon>
            </DialogButton>}
        {/* Only how full the context is sits on the button row; the model is set in settings. */}
        {used && !listening && <div style={{ ...mono, flex: busy ? "0 0 auto" : 1, minWidth: 0, display: "flex", justifyContent: "flex-end", fontSize: 11, lineHeight: 1.3, color: colors.dim, whiteSpace: "nowrap" }}>
          {used}
        </div>}
      </Focusable>
    </div>
    {menu && <Popover entries={menu === "session" ? sessionItems() : menu === "history" ? historyItems() : menu === "permission" ? permissionItems() : addItems()}
      position={menu === "session" || menu === "history" ? { top: 36 } : { bottom: menuBottom() }} onClose={close} />}
    {dialog && <PanelDialog t={t} spec={dialog} />}
  </Focusable>;
}
