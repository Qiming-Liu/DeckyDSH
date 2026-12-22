import { FileSelectionType, openFilePicker, toaster } from "@decky/api";
import { Focusable, ModalRoot, Navigation, showModal, SidebarNavigation, Toggle } from "@decky/ui";
import { ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { AUTHOR_AVATAR } from "../data/avatar";
import {
  chatClear, clearActivity, getSettings, getStatus, listProviders, Permission, ProviderInfo, RuntimeStatus, saveSettings, Settings,
} from "../utils/backend";
import { errorText } from "../utils/chat";
import { getLanguage, PLUGIN_NAME, useT } from "../utils/i18n";
import { readmeUrl } from "../utils/readme";
import { openSetupForProvider, openSetupFromStart, settingsPageRoute } from "../utils/routes";
import { colors, FOCUS_CSS, FOOTER, mono, PAGE_CSS, STATUS_BAR } from "../utils/theme";
import { modelLabel, PermissionCards, Pill, ProviderIcon, ReasoningPicker } from "./common";
import {
  BilibiliIcon, CheckIcon, ChevronRightIcon, ChipIcon, GithubIcon, InfoIcon, PluginMark, PuzzleIcon, ShieldIcon, SlidersIcon,
} from "./icons";
import { CREAMDECK_LOGO, GCM_LOGO } from "../data/recommended";
import LogPanel from "./LogPanel";
import QrCode from "./QrCode";
import SkillsPage from "./SkillsPage";
import { Button, IconButton, Row, RowGroup, SectionTitle } from "./shell";

type T = ReturnType<typeof useT>;
type Change = (changes: Partial<Settings>) => void;

const AUTHOR = "ProSS及时行乐";
const BILIBILI_URL = "https://space.bilibili.com/23706122";
const REPOSITORY_URL = "https://github.com/Qiming-Liu/DeckyDSH";
const DSH_URL = "https://github.com/deepseek-ai/deepseek-harness";
const GCM_URL = "https://github.com/Qiming-Liu/Decky-Game-Cheats-Manager#deckygcm";
const CREAMDECK_URL = "https://github.com/Qiming-Liu/CreamDeck#creamdeck";
// A provider with more models than this shows the first few until asked for all.
const MODELS_SHOWN = 4;

// The speech model's languages (voice.LANGUAGES); "" follows Steam's language.
const VOICE_LANGUAGES = [
  ["", "voiceLangSteam"], ["auto", "voiceLangAuto"], ["zh", "voiceLangZh"], ["en", "voiceLangEn"],
  ["ja", "voiceLangJa"], ["ko", "voiceLangKo"], ["yue", "voiceLangYue"],
] as const;

function openExternal(url: string) {
  Navigation.NavigateToExternalWeb(url);
  Navigation.CloseSideMenus();
}

/**
 * The one full-screen page besides setup. Each setting lives on exactly one page:
 * everyday switches in General, the model and keys in Model, what the agent may
 * touch or know in Safety, and component state and help in About.
 */
export function SettingsPage() {
  const t = useT();
  const [settings, setSettings] = useState<Settings | null>(null);
  const [status, setStatus] = useState<RuntimeStatus | null>(null);

  useEffect(() => {
    void getSettings().then(setSettings);
    void getStatus().then(setStatus);
  }, []);

  // Marks the page's root so PAGE_CSS applies here and nowhere else. An
  // attribute, not a class: Steam rewrites the root's class list. Steam may
  // attach the sidebar title before the sidebar is in the document, so look a
  // few times.
  const marked = useRef(new Set<Element>());
  const titleRef = useCallback((title: HTMLDivElement | null) => {
    if (!title) return;
    let attempts = 0;
    const mark = () => {
      const root = title.isConnected ? title.closest(".PageListColumn")?.parentElement : undefined;
      if (root) { root.setAttribute("data-dsh-root", ""); marked.current.add(root); }
      else if (++attempts < 30) (title.ownerDocument.defaultView || window).setTimeout(mark, 50);
    };
    mark();
  }, []);
  useEffect(() => () => {
    marked.current.forEach(root => root.removeAttribute("data-dsh-root"));
    marked.current.clear();
  }, []);

  const change = async (changes: Partial<Settings>) => setSettings(await saveSettings(changes));

  const title = <div ref={titleRef} style={{ display: "flex", flexDirection: "column", gap: 4, minWidth: 0 }}>
    <span style={{ fontSize: 12, fontWeight: 400, color: colors.muted, letterSpacing: .5 }}>{PLUGIN_NAME}</span>
    <span style={{ fontSize: 20, fontWeight: 700, lineHeight: 1.25, color: colors.text }}>{t("settings")}</span>
  </div>;

  return <div style={{ paddingTop: STATUS_BAR, paddingBottom: FOOTER, height: "100%", boxSizing: "border-box" }}>
    <style>{FOCUS_CSS + PAGE_CSS}</style>
    <SidebarNavigation title={title as unknown as string} showTitle pages={[
      { route: settingsPageRoute("general"), title: t("settingsGeneral"), hideTitle: true, icon: <SlidersIcon />,
        content: settings ? <General t={t} settings={settings} onChange={change} /> : null },
      { route: settingsPageRoute("model"), title: t("settingsModel"), hideTitle: true, icon: <ChipIcon />,
        content: settings ? <ModelPage t={t} settings={settings} onChange={change} /> : null },
      { route: settingsPageRoute("safety"), title: t("settingsSafety"), hideTitle: true, icon: <ShieldIcon />,
        content: settings ? <SafetyPage t={t} settings={settings} onChange={change} /> : null },
      { route: settingsPageRoute("skills"), title: t("settingsSkills"), hideTitle: true, icon: <PuzzleIcon />, content: <SkillsPage t={t} /> },
      { route: settingsPageRoute("about"), title: t("settingsAbout"), hideTitle: true, icon: <InfoIcon />,
        content: <About t={t} status={status} /> },
    ]} />
  </div>;
}

/** Everyday switches: how talking feels and whether a finished reply pops up. */
function General({ t, settings, onChange }: { t: T; settings: Settings; onChange: Change }) {
  return <div style={{ padding: "0 8px 16px 0" }}>
    <SectionTitle first>{t("sectionVoiceInput")}</SectionTitle>
    <RowGroup>
      <Row title={t("settingLiveVoice")} description={t("settingLiveVoiceDesc")}>
        <Toggle value={settings.live_voice_text} onChange={value => onChange({ live_voice_text: value })} />
      </Row>
      <Row title={t("settingTextInput")} description={t("settingTextInputDesc")}>
        <Toggle value={settings.show_text_input} onChange={value => onChange({ show_text_input: value })} />
      </Row>
    </RowGroup>
    {/* Seven choices do not fit beside a row's title, so they wrap under it. */}
    <div style={{ display: "flex", flexDirection: "column", gap: 6, padding: "10px 14px 4px" }}>
      <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
        <span style={{ fontSize: 16, color: colors.text }}>{t("settingVoiceLanguage")}</span>
        <span style={{ fontSize: 12, color: colors.muted }}>{t("settingVoiceLanguageDesc")}</span>
      </div>
      <Focusable flow-children="horizontal" style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
        {VOICE_LANGUAGES.map(([code, label]) => <Button key={code} selected={settings.voice_language === code}
          style={{ height: 34 }} onClick={() => { if (settings.voice_language !== code) onChange({ voice_language: code }); }}>{t(label)}</Button>)}
      </Focusable>
    </div>

    <SectionTitle>{t("sectionNotify")}</SectionTitle>
    <RowGroup>
      <Row title={t("settingNotifyReply")} description={t("settingNotifyReplyDesc")}>
        <Toggle value={settings.notify_on_reply} onChange={value => onChange({ notify_on_reply: value })} />
      </Row>
    </RowGroup>

    <SectionTitle>{t("setupPageTitle")}</SectionTitle>
    <RowGroup>
      <Row title={t("setupAgain")} description={t("setupAgainDesc")}>
        <Button onClick={openSetupFromStart}>{t("settingSetupOpen")}</Button>
      </Row>
    </RowGroup>
  </div>;
}

/**
 * Settings > Model: what new chats use, then every keyed provider's models in one
 * list. Picking a model of another provider switches the provider with it.
 */
function ModelPage({ t, settings, onChange }: { t: T; settings: Settings; onChange: Change }) {
  const [providers, setProviders] = useState<ProviderInfo[]>([]);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [adding, setAdding] = useState(false);
  useEffect(() => { void listProviders().then(setProviders); }, []);

  const current = providers.find(entry => entry.id === settings.provider);
  const keyed = providers.filter(entry => entry.has_key);
  const others = providers.filter(entry => !entry.has_key);
  const currentVision = current?.models.find(model => model.id === settings.model)?.vision;

  return <div style={{ padding: "0 8px 16px 0" }}>
    <div style={{ display: "flex", alignItems: "center", gap: 14, padding: "12px 16px", borderRadius: 6, background: colors.card, marginBottom: 6 }}>
      <ProviderIcon id={settings.provider} name={current?.name} size={34} />
      <div style={{ flex: "1 1 auto", minWidth: 0, display: "flex", flexDirection: "column" }}>
        <span style={{ fontSize: 12, color: colors.muted }}>{t("modelInUse")}</span>
        <span style={{ fontSize: 18, fontWeight: 700, color: colors.text, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
          {current?.name ?? settings.provider} · {modelLabel(t, settings.provider, settings.model)}
        </span>
      </div>
      {currentVision !== undefined && <Pill tone={currentVision ? "ok" : undefined}>{currentVision ? t("visionYes") : t("modelNoVision")}</Pill>}
    </div>
    <div style={{ fontSize: 12, color: colors.muted, padding: "0 4px 6px" }}>{t("modelNow")}</div>
    <ReasoningPicker t={t} model={settings.model} value={settings.reasoning_effort} onChange={value => onChange({ reasoning_effort: value })} />
    {current && !current.has_key && <RowGroup>
      <Row title={t("noKeyTitle", { provider: current.name })} description={t("providerNoKeyDesc", { console: current.console })}>
        <Button selected onClick={() => openSetupForProvider(current.id)}>{t("providerAddKey")}</Button>
      </Row>
    </RowGroup>}

    {keyed.map(entry => {
      // Models that can see screenshots first; the one in use always shows.
      const sorted = [...entry.models].sort((a, b) => Number(b.vision) - Number(a.vision));
      if (entry.id === settings.provider && !sorted.some(model => model.id === settings.model)) sorted.unshift({ id: settings.model, vision: true });
      const open = expanded.has(entry.id) || sorted.length <= MODELS_SHOWN + 1;
      const shown = open ? sorted : sorted.filter((model, index) => index < MODELS_SHOWN || (entry.id === settings.provider && model.id === settings.model));
      return <div key={entry.id}>
        <SectionTitle>{entry.name}</SectionTitle>
        <RowGroup>
          <Row icon={<ProviderIcon id={entry.id} name={entry.name} size={24} />} title={t("providerKeySaved", { count: String(entry.models.length) })}>
            <Button onClick={() => openSetupForProvider(entry.id)}>{t("providerReplaceKey")}</Button>
          </Row>
          {shown.map(model => {
            const selected = entry.id === settings.provider && model.id === settings.model;
            return <Row key={model.id} title={modelLabel(t, entry.id, model.id)}
              icon={<span style={{ display: "inline-flex", width: 20, color: colors.accentText }}>{selected && <CheckIcon size={20} />}</span>}
              aside={<span style={{ paddingRight: 14 }}><Pill tone={model.vision ? "ok" : undefined}>{model.vision ? t("visionYes") : t("modelNoVision")}</Pill></span>}
              onActivate={() => { if (!selected) onChange({ provider: entry.id, model: model.id }); }} />;
          })}
          {!open && <Row title={t("modelShowAll", { count: String(sorted.length) })} icon={<span style={{ display: "inline-flex", width: 20 }} />}
            aside={<span style={{ paddingRight: 14, display: "inline-flex" }}><ChevronRightIcon size={14} color={colors.muted} /></span>}
            onActivate={() => setExpanded(previous => new Set(previous).add(entry.id))} />}
        </RowGroup>
      </div>;
    })}

    {others.length > 0 && <>
      <SectionTitle>{t("sectionOtherProviders")}</SectionTitle>
      <RowGroup>
        {adding ? others.map(entry => <Row key={entry.id} icon={<ProviderIcon id={entry.id} name={entry.name} size={24} />} title={entry.name} description={entry.console}>
          <Button onClick={() => openSetupForProvider(entry.id)}>{t("providerAddKey")}</Button>
        </Row>) : <Row icon={<span style={{ display: "inline-flex", gap: 2 }}>{others.slice(0, 3).map(entry => <ProviderIcon key={entry.id} id={entry.id} name={entry.name} size={14} />)}</span>}
          title={t("providerAdd")} description={others.map(entry => entry.name).join(" · ")} onActivate={() => setAdding(true)}
          aside={<span style={{ paddingRight: 14, display: "inline-flex" }}><ChevronRightIcon size={14} color={colors.muted} /></span>} />}
      </RowGroup>
    </>}
  </div>;
}

/** Settings > Safety: what the agent may do, where it may write and what it remembers. */
function SafetyPage({ t, settings, onChange }: { t: T; settings: Settings; onChange: Change }) {
  // Picking "don't ask" counts only once the risk is confirmed under the cards.
  const [pending, setPending] = useState<Permission | null>(null);
  const value = pending ?? settings.default_permission;
  const accepted = settings.risk_accepted && settings.default_permission === "danger-full-access";
  const choose = (preset: Permission) => {
    if (preset === "danger-full-access" && !settings.risk_accepted) { setPending(preset); return; }
    setPending(null);
    onChange(preset === "workspace-write" ? { default_permission: preset, risk_accepted: false } : { default_permission: preset });
  };
  const accept = (yes: boolean) => {
    setPending(null);
    onChange(yes ? { default_permission: "danger-full-access", risk_accepted: true } : { default_permission: "workspace-write", risk_accepted: false });
  };
  const clear = async () => {
    await clearActivity();
    toaster.toast({ title: PLUGIN_NAME, body: t("activityCleared") });
  };
  const clearChats = async () => {
    const result = await chatClear();
    toaster.toast({ title: PLUGIN_NAME, body: result.ok ? t("clearChatsDone") : errorText(t, result), critical: !result.ok });
  };

  return <div style={{ padding: "0 8px 16px 0" }}>
    <SectionTitle first>{t("sectionApproval")}</SectionTitle>
    <PermissionCards t={t} value={value} accepted={accepted} onChange={choose} onAccept={accept} compact />
    <div style={{ fontSize: 12, color: colors.muted, padding: "6px 4px 0" }}>{t("permissionNextChat")}</div>

    <SectionTitle>{t("sectionFiles")}</SectionTitle>
    <RowGroup>
      <Row title={t("workspace")} description={<span style={mono}>{settings.workspace}</span>}
        aside={<span style={{ paddingRight: 14 }}><Pill>{t("workspaceAskOnly")}</Pill></span>} />
    </RowGroup>
    <WritableFolders t={t} settings={settings} onChange={onChange} />

    <SectionTitle>{t("sectionPrivacy")}</SectionTitle>
    <RowGroup>
      <Row title={t("settingActivity")} description={t("settingActivityDesc")}>
        {settings.record_activity && <Button onClick={() => { void clear(); }}>{t("activityClear")}</Button>}
        <Toggle value={settings.record_activity} onChange={value => onChange({ record_activity: value })} />
      </Row>
      <Row title={t("clearChats")} description={t("clearChatsDesc")}>
        <Button onClick={() => showModal(<ClearChatsModal t={t} onConfirm={() => { void clearChats(); }} />)}>{t("clearChatsAll")}</Button>
      </Row>
    </RowGroup>
  </div>;
}

function ClearChatsModal({ t, onConfirm, closeModal }: { t: T; onConfirm: () => void; closeModal?: () => void }) {
  return <ModalRoot closeModal={closeModal} className="dsh-dialog">
    <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      <div style={{ fontSize: 22, fontWeight: 700, color: colors.text }}>{t("clearChatsTitle")}</div>
      <div style={{ fontSize: 14, color: colors.muted }}>{t("clearChatsBody")}</div>
      <Focusable flow-children="row" style={{ display: "flex", gap: 8, justifyContent: "flex-end", paddingTop: 4 }}>
        <Button onClick={closeModal}>{t("cancel")}</Button>
        <Button style={{ background: colors.danger }} onClick={() => { onConfirm(); closeModal?.(); }}>{t("clearChatsAll")}</Button>
      </Focusable>
    </div>
  </ModalRoot>;
}

/**
 * Folders besides the workspace that "Ask me first" writes in without asking, such as
 * a game folder on the SD card. They change dsh's sandbox, so dsh starts again.
 */
function WritableFolders({ t, settings, onChange }: { t: T; settings: Settings; onChange: (changes: Partial<Settings>) => Promise<void> | void }) {
  const save = async (folders: string[]) => {
    try {
      await onChange({ writable_dirs: folders });
    } catch (error) {
      toaster.toast({ title: PLUGIN_NAME, body: t("writableFailed", { detail: error instanceof Error ? error.message : "" }), critical: true });
    }
  };
  const add = async () => {
    let folder: string;
    try {
      const picked = await openFilePicker(FileSelectionType.FOLDER, settings.workspace, false, true);
      folder = picked.realpath || picked.path;
    } catch { return; }
    if (folder && !settings.writable_dirs.includes(folder)) await save([...settings.writable_dirs, folder]);
  };
  return <>
    <SectionTitle>{t("writableTitle")}</SectionTitle>
    <div style={{ fontSize: 12, color: colors.muted, padding: "0 4px 6px" }}>{t("writableDesc")}</div>
    <RowGroup>
      {settings.writable_dirs.map(folder => <Row key={folder} title={<span style={mono}>{folder}</span>}>
        <Button onClick={() => { void save(settings.writable_dirs.filter(entry => entry !== folder)); }}>{t("writableRemove")}</Button>
      </Row>)}
      <Row title={t("writableAdd")}>
        <Button onClick={() => { void add(); }}>{t("writableAdd")}</Button>
      </Row>
    </RowGroup>
  </>;
}

function feedbackUrl(version: string, system: string) {
  const body = [`**Version:** ${version || "?"}`, `**System:** ${system || "?"}`, "", "**What happened:**", "", ""].join("\n");
  return `${REPOSITORY_URL}/issues/new?body=${encodeURIComponent(body)}`;
}

function FeedbackModal({ t, url, closeModal }: { t: T; url: string; closeModal?: () => void }) {
  return <ModalRoot closeModal={closeModal} className="dsh-dialog">
    <div style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: 14 }}>
      <div style={{ fontSize: 22, fontWeight: 700, color: colors.text }}>{t("feedbackIssue")}</div>
      <QrCode text={url} label={t("feedbackQr")} size={220} />
      <div style={{ fontSize: 13, color: colors.muted }}>{t("feedbackScan")} · {t("feedbackHint")}</div>
      <Focusable flow-children="row" style={{ display: "flex", gap: 8, paddingTop: 4 }}>
        <Button onClick={() => { openExternal(url); closeModal?.(); }}>{t("openInBrowser")}</Button>
        <Button selected style={{ padding: "0 22px" }} onClick={closeModal}>{t("close")}</Button>
      </Focusable>
    </div>
  </ModalRoot>;
}

const Logo = ({ src }: { src: string }) => <img src={src} alt="" width={36} height={36} style={{ display: "block", borderRadius: 6 }} />;

function LinkRow({ title, description, note, icon, url }: { title: string; description?: string; note?: string; icon?: ReactNode; url: string }) {
  return <Row icon={icon} title={title} description={description} onActivate={() => openExternal(url)} aside={<>
    {note && <span style={{ flex: "0 0 auto", fontSize: 12, color: colors.muted }}>{note}</span>}
    <ChevronRightIcon size={14} color={colors.muted} />
  </>} />;
}

function About({ t, status }: { t: T; status: RuntimeStatus | null }) {
  const version = status?.plugin_version ?? "";
  const feedback = feedbackUrl(version, status?.platform ?? "");
  // Two columns as one row, so right from the author links reaches the log.
  // data-dsh-about lets PAGE_CSS turn off the pane's scrolling on this page only.
  return <Focusable data-dsh-about="" flow-children="row" style={{ padding: "0 8px 16px 0", display: "grid", gridTemplateColumns: "minmax(0, 1fr) minmax(0, 1fr)", gap: 24, alignItems: "start" }}>
    <Focusable flow-children="column" style={{ display: "flex", flexDirection: "column", minWidth: 0 }}>
      <Focusable flow-children="row" aria-label={AUTHOR} style={{ padding: "8px 12px", borderRadius: 4, background: "rgba(0,0,0,.28)", display: "flex", alignItems: "center", gap: 12 }}>
        <img src={AUTHOR_AVATAR} alt="" width={44} height={44} style={{ flex: "0 0 44px", borderRadius: 22, objectFit: "cover", background: colors.button }} />
        <div style={{ flex: "1 1 auto", minWidth: 0, fontSize: 18, fontWeight: 700, color: colors.text, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{AUTHOR}</div>
        {getLanguage() !== "en" && <IconButton label={t("bilibili")} onClick={() => openExternal(BILIBILI_URL)}><BilibiliIcon size={16} /></IconButton>}
        <IconButton label="GitHub" onClick={() => openExternal(readmeUrl(REPOSITORY_URL, getLanguage()))}><GithubIcon size={16} /></IconButton>
      </Focusable>

      <RowGroup>
        <Row icon={<PluginMark />} title={PLUGIN_NAME} description={t("deckyPlugin")}
          aside={version && <span aria-label={t("aboutVersion")} style={{ fontSize: 12, color: colors.muted }}>v{version}</span>} />
        <Row title={t("feedback")} description={t("feedbackHint")}>
          <Button onClick={() => showModal(<FeedbackModal t={t} url={feedback} />)}><GithubIcon size={16} />{t("feedbackIssue")}</Button>
        </Row>
      </RowGroup>

      <SectionTitle top={6}>{t("thanks")}</SectionTitle>
      <RowGroup>
        <LinkRow title="DeepSeek Harness" note="deepseek-ai" url={DSH_URL} />
      </RowGroup>

      <SectionTitle top={6}>{t("recommended")}</SectionTitle>
      <RowGroup>
        <LinkRow title="DeckyGCM" description={t("gcmHint")} note={t("deckyPlugin")} url={GCM_URL} icon={<Logo src={GCM_LOGO} />} />
        <LinkRow title="CreamDeck" description={t("creamDeckHint")} note={t("deckyPlugin")} url={CREAMDECK_URL} icon={<Logo src={CREAMDECK_LOGO} />} />
      </RowGroup>
    </Focusable>

    {/* The log gets the whole right half, down to the button hints. */}
    <Focusable flow-children="column" style={{ display: "flex", flexDirection: "column", minWidth: 0 }}>
      <SectionTitle first>{t("log")}</SectionTitle>
      <LogPanel height="calc(100vh - 200px)" />
    </Focusable>
  </Focusable>;
}
