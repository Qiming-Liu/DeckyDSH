import { Focusable, ModalRoot, Navigation, showModal, SidebarNavigation, Toggle } from "@decky/ui";
import { ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { AUTHOR_AVATAR } from "../data/avatar";
import { defaultModel, DEEPSEEK, getSettings, getStatus, listProviders, Permission, ProviderInfo, RuntimeStatus, saveSettings, Settings } from "../utils/backend";
import { getLanguage, PLUGIN_NAME, useT } from "../utils/i18n";
import { readmeUrl } from "../utils/readme";
import { openSetupForProvider, openSetupFromStart, SETUP_ROUTE } from "../utils/routes";
import { colors, FOCUS_CSS, FOOTER, mono, PAGE_CSS, STATUS_BAR } from "../utils/theme";
import {
  BanIcon, BellIcon, BilibiliIcon, CheckIcon, ChevronRightIcon, ChipIcon, ClockIcon, FolderIcon, GithubIcon, HandIcon, InfoIcon, KeyboardIcon, KeyIcon,
  EyeIcon, PluginMark, PuzzleIcon, RestartIcon, ShieldIcon, SlidersIcon, WaveIcon,
} from "./icons";
import { CREAMDECK_LOGO, GCM_LOGO } from "../data/recommended";
import LogPanel from "./LogPanel";
import QrCode from "./QrCode";
import SkillsPage from "./SkillsPage";
import { Button, IconButton, Row, RowGroup, SectionTitle } from "./shell";

type T = ReturnType<typeof useT>;

const AUTHOR = "ProSS及时行乐";
const BILIBILI_URL = "https://space.bilibili.com/23706122";
const REPOSITORY_URL = "https://github.com/Qiming-Liu/DeckyDSH";
const DSH_URL = "https://github.com/deepseek-ai/deepseek-harness";
const GCM_URL = "https://github.com/Qiming-Liu/Decky-Game-Cheats-Manager#deckygcm";
const CREAMDECK_URL = "https://github.com/Qiming-Liu/CreamDeck#creamdeck";

function openExternal(url: string) {
  Navigation.NavigateToExternalWeb(url);
  Navigation.CloseSideMenus();
}

/** The one full-screen page besides setup: every setting the plugin has. */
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
      { identifier: "general", title: t("settingsGeneral"), hideTitle: true, icon: <SlidersIcon />,
        content: settings ? <General t={t} settings={settings} onChange={change} /> : null },
      { identifier: "model", title: t("settingsModel"), hideTitle: true, icon: <ChipIcon />,
        content: settings ? <ModelPage t={t} settings={settings} onChange={change} /> : null },
      { identifier: "skills", title: t("settingsSkills"), hideTitle: true, icon: <PuzzleIcon />, content: <SkillsPage t={t} /> },
      { identifier: "about", title: t("settingsAbout"), hideTitle: true, icon: <InfoIcon />, content: <About t={t} status={status} /> },
    ]} />
  </div>;
}

function General({ t, settings, onChange }: { t: T; settings: Settings; onChange: (changes: Partial<Settings>) => void }) {
  const choose = (preset: Permission) => {
    // Skipping every approval needs the same acknowledgement as in setup.
    if (preset === "danger-full-access" && !settings.risk_accepted) { Navigation.Navigate(SETUP_ROUTE); return; }
    onChange({ default_permission: preset });
  };
  const option = (preset: Permission, label: string, icon: ReactNode) =>
    <Button selected={settings.default_permission === preset} onClick={() => choose(preset)}>{icon}{label}</Button>;
  return <div style={{ padding: "0 8px 16px 0" }}>
    <SectionTitle first>{t("sectionInput")}</SectionTitle>
    <RowGroup>
      <Row icon={<KeyboardIcon />} title={t("settingTextInput")} description={t("settingTextInputDesc")}>
        <Toggle value={settings.show_text_input} onChange={value => onChange({ show_text_input: value })} />
      </Row>
      <Row icon={<WaveIcon />} title={t("settingLiveVoice")} description={t("settingLiveVoiceDesc")}>
        <Toggle value={settings.live_voice_text} onChange={value => onChange({ live_voice_text: value })} />
      </Row>
      <Row icon={<BellIcon />} title={t("settingNotifyReply")} description={t("settingNotifyReplyDesc")}>
        <Toggle value={settings.notify_on_reply} onChange={value => onChange({ notify_on_reply: value })} />
      </Row>
    </RowGroup>

    <SectionTitle>{t("sectionApproval")}</SectionTitle>
    <RowGroup>
      <Row icon={<ShieldIcon />} title={t("settingApproval")}>
        {option("workspace-write", t("permissionLabelAsk"), <HandIcon size={16} />)}
        {option("danger-full-access", t("permissionLabelFull"), <BanIcon size={16} />)}
      </Row>
    </RowGroup>

    <SectionTitle>{t("sectionData")}</SectionTitle>
    <RowGroup>
      {/* The key, runtime and speech recognition are all changed by going through setup again. */}
      <Row icon={<RestartIcon />} title={t("settingSetup")} description={t("settingSetupDesc")}>
        <Button onClick={openSetupFromStart}>{t("settingSetupOpen")}</Button>
      </Row>
      <Row icon={<FolderIcon />} title={t("workspace")} description={<span style={mono}>{settings.workspace}</span>} />
      <Row icon={<ClockIcon />} title={t("settingActivity")} description={t("settingActivityDesc")}>
        <Toggle value={settings.record_activity} onChange={value => onChange({ record_activity: value })} />
      </Row>
    </RowGroup>
  </div>;
}

/** Settings > Model: which provider new chats use, which of its models, and each provider's key. */
function ModelPage({ t, settings, onChange }: { t: T; settings: Settings; onChange: (changes: Partial<Settings>) => void }) {
  const [providers, setProviders] = useState<ProviderInfo[]>([]);
  useEffect(() => { void listProviders().then(setProviders); }, []);
  const current = providers.find(entry => entry.id === settings.provider);
  const label = (model: string) => settings.provider === DEEPSEEK ? t(model === "deepseek-flash" ? "modelFlash" : "modelPro") : model;
  // Models that can't look at screenshots stay out of the list unless asked for; the one in use always shows.
  const models = (current?.models ?? []).filter(model => model.vision || settings.show_no_vision || model.id === settings.model);
  if (current && !current.models.some(model => model.id === settings.model)) models.unshift({ id: settings.model, vision: true });
  const use = async (provider: string) => {
    const model = await defaultModel(provider);
    if (model) onChange({ provider, model });
  };

  return <div style={{ padding: "0 8px 16px 0" }}>
    <SectionTitle first>{t("sectionModel")}</SectionTitle>
    <RowGroup>
      <Row icon={<ChipIcon />} title={t("settingModel")} description={t("settingModelDesc", { provider: current?.name ?? "" })} />
      {/* A plain list rather than a dropdown, so picking a model opens no menu over the page. */}
      {models.map(model => {
        const selected = model.id === settings.model;
        return <Row key={model.id} title={label(model.id)} description={model.vision ? undefined : t("modelNoVision")}
          icon={<span style={{ display: "inline-flex", width: 20, color: colors.accentText }}>{selected && <CheckIcon size={20} />}</span>}
          onActivate={() => { if (!selected) onChange({ model: model.id }); }} />;
      })}
      <Row icon={<EyeIcon />} title={t("settingNoVision")} description={t("settingNoVisionDesc")}>
        <Toggle value={settings.show_no_vision} onChange={value => onChange({ show_no_vision: value })} />
      </Row>
    </RowGroup>

    <SectionTitle>{t("sectionProvider")}</SectionTitle>
    <RowGroup>
      {providers.map(entry => {
        const inUse = entry.id === settings.provider;
        return <Row key={entry.id} icon={<KeyIcon />} title={entry.name}
          description={entry.has_key ? t("providerKeySaved", { count: String(entry.models.length) }) : t("providerNoKey", { console: entry.console })}>
          {entry.has_key && <Button selected={inUse} disabled={inUse} onClick={() => { void use(entry.id); }}>
            {inUse ? t("providerInUse") : t("providerUse")}</Button>}
          <Button onClick={() => openSetupForProvider(entry.id)}>{entry.has_key ? t("providerReplaceKey") : t("providerAddKey")}</Button>
        </Row>;
      })}
    </RowGroup>
  </div>;
}

/** A new GitLab issue with the details a report needs already filled in. */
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
