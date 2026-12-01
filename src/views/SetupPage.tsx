import { DialogButton, Focusable, Navigation, QuickAccessTab, TextField } from "@decky/ui";
import { CSSProperties, ReactNode, useEffect, useRef, useState } from "react";
import {
  addApiKey, DEEPSEEK, getInstallState, getSettings, getStatus, InstallState, KeyCheck, keyHandoffStart, keyHandoffState,
  KeyHandoffState, keyHandoffStop, listProviders, Permission, ProviderInfo, RuntimeStatus, saveSettings, Settings, startInstall,
  voiceInstallStart, voiceInstallState,
} from "../utils/backend";
import { megabytes } from "../utils/format";
import { getLanguage, PLUGIN_NAME, useT } from "../utils/i18n";
import { takeSetupProvider, takeSetupStartOver } from "../utils/routes";
import { statusChanged } from "../utils/statusSignal";
import { buttonStyle, colors, FOCUS_CSS, FOOTER, mono, STATUS_BAR } from "../utils/theme";
import { Actions, modelLabel, PermissionCards, ProviderIcon } from "./common";
import { CheckIcon, ChevronRightIcon, PhoneIcon } from "./icons";
import QrCode from "./QrCode";
import { Row, RowGroup } from "./shell";

type Step = "key" | "approval" | "done";
type T = ReturnType<typeof useT>;
const STEPS: Step[] = ["key", "approval", "done"];
const RUNNING = new Set(["downloading", "verifying", "unpacking", "testing"]);
const POLL_MS = 1000;
// bIsPassword alone leaves the key readable on screen; the input type hides it.
const PASSWORD = { type: "password" } as object;

/** Voice is the only input, so it is required wherever this CPU can run it. */
const voiceReady = (status: RuntimeStatus) => status.voice_installed || !status.voice_supported;
const componentsReady = (status: RuntimeStatus) => status.installed && voiceReady(status);

/**
 * The full-screen first-run wizard. The runtime and speech recognition download in
 * the background from the moment it opens, so the steps are only the two choices a
 * player makes (which model, how actions are approved) and the end.
 */
export default function SetupPage() {
  const t = useT();
  const [status, setStatus] = useState<RuntimeStatus | null>(null);
  const [step, setStep] = useState<Step>("key");
  const [furthest, setFurthest] = useState(0);
  // Settings opens setup at the key even when everything is done.
  const [startOver] = useState(takeSetupStartOver);

  const go = (next: Step) => {
    setStep(next);
    setFurthest(current => Math.max(current, STEPS.indexOf(next)));
  };
  const refresh = async () => {
    const next = await getStatus();
    setStatus(next);
    return next;
  };
  useEffect(() => { void refresh().then(next => go(startOver || !next.has_api_key ? "key" : "approval")); }, []);
  // However setup is left, the Quick Access panel reads the status again.
  useEffect(() => statusChanged, []);
  const downloads = useDownloads(status, () => { void refresh(); });

  return <div style={{
    height: "100%", boxSizing: "border-box", paddingTop: STATUS_BAR, display: "flex",
    background: "linear-gradient(180deg, #0e141b 0%, #151c24 100%)", color: colors.text,
  }}>
    <style>{FOCUS_CSS}</style>
    <StepRail t={t} step={step} furthest={furthest} status={status} downloads={downloads} onSelect={go} />
    <div style={{ flex: 1, minWidth: 0, padding: `26px 36px ${FOOTER + 14}px`, display: "flex", flexDirection: "column", gap: 16, overflowY: "auto" }}>
      {!status ? <div>{t("checking")}</div>
        : step === "key" ? <KeyStep t={t} onNext={async () => { await refresh(); go("approval"); }} />
        : step === "approval" ? <ApprovalStep t={t} onBack={() => go("key")} onNext={() => go("done")} />
        : <DoneStep t={t} status={status} downloads={downloads} onBack={() => go("approval")} />}
    </div>
  </div>;
}

type Kind = "runtime" | "voice";

interface Downloads {
  runtime: InstallState | null;
  voice: InstallState | null;
  retry: (kind: Kind) => void;
}

/**
 * Starts the runtime download as the wizard opens and speech recognition after it,
 * and follows both. Each starts by itself once; after an error or a pause the
 * player retries from the download card.
 */
function useDownloads(status: RuntimeStatus | null, onFinished: () => void): Downloads {
  const [runtime, setRuntime] = useState<InstallState | null>(null);
  const [voice, setVoice] = useState<InstallState | null>(null);
  const started = useRef({ runtime: false, voice: false });
  const supported = !!status?.supported;
  const voiceSupported = !!status?.voice_supported;

  useEffect(() => {
    if (!supported) return;
    let live = true;
    const tick = async () => {
      const [nextRuntime, nextVoice] = await Promise.all([getInstallState(), voiceSupported ? voiceInstallState() : Promise.resolve(null)]);
      if (live) { setRuntime(nextRuntime); setVoice(nextVoice); }
    };
    void tick();
    const timer = setInterval(() => { void tick(); }, POLL_MS);
    return () => { live = false; clearInterval(timer); };
  }, [supported, voiceSupported]);

  useEffect(() => {
    if (!status || !runtime) return;
    if (!status.installed && runtime.phase === "idle" && !started.current.runtime) {
      started.current.runtime = true;
      void startInstall().then(setRuntime);
      return;
    }
    // Speech recognition waits for the runtime, so the bigger download finishes first.
    if (RUNNING.has(runtime.phase) || !voice || !status.voice_supported || status.voice_installed) return;
    if (voice.phase === "idle" && !started.current.voice) {
      started.current.voice = true;
      void voiceInstallStart().then(setVoice);
    }
  }, [status, runtime?.phase, voice?.phase]);

  // A finished download changes what the status says is installed.
  useEffect(() => { if (runtime?.phase === "done") onFinished(); }, [runtime?.phase]);
  useEffect(() => { if (voice?.phase === "done") onFinished(); }, [voice?.phase]);

  const retry = (kind: Kind) => {
    if (kind === "runtime") void startInstall().then(setRuntime);
    else void voiceInstallStart().then(setVoice);
  };
  return { runtime, voice, retry };
}

/** One download's state in words, with how far it got. */
function downloadText(t: T, kind: Kind, state: InstallState | null, installed: boolean, size: number) {
  const done = megabytes(state?.done ?? 0);
  const total = megabytes(state?.total || size);
  if (!state || (installed && !RUNNING.has(state.phase) && state.phase !== "error")) return installed ? t("phaseDone") : t("dlQueued");
  switch (state.phase) {
    case "idle": return t("dlQueued");
    case "downloading": return `${done} / ${total}`;
    case "verifying": return t("phaseVerifying");
    case "unpacking": return t("phaseUnpacking");
    case "testing": return t(kind === "voice" ? "voicePhaseTesting" : "phaseTesting");
    case "done": return t("phaseDone");
    case "cancelled": return t("phaseCancelled", { done, total });
    // Unpacking needs room for the archive and what comes out of it.
    default: return kind === "voice" && state.error === "smoke" ? t("voiceErrorSmoke")
      : t(`error${capitalize(state.error ?? "unexpected")}` as Parameters<T>[0], { size: megabytes(size * (kind === "voice" ? 2 : 3)) });
  }
}

function capitalize(text: string) { return text.charAt(0).toUpperCase() + text.slice(1); }

/** A download's name, state and bar; a failed or paused one offers Retry. */
function DownloadRow({ t, kind, label, state, installed, size, onRetry, large }: {
  t: T; kind: Kind; label: string; state: InstallState | null; installed: boolean; size: number; onRetry: () => void; large?: boolean;
}) {
  const failed = state?.phase === "error" || state?.phase === "cancelled";
  const finished = (installed && !failed && !RUNNING.has(state?.phase ?? "")) || state?.phase === "done";
  const percent = finished ? 100 : state?.total ? Math.min(100, Math.round(state.done / state.total * 100)) : 0;
  return <div style={{ display: "flex", flexDirection: "column", gap: 5 }}>
    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: 8, fontSize: large ? 16 : 13, color: colors.soft }}>
      <span>{label}</span>
      <span style={{ ...mono, fontSize: large ? 13 : 11, color: failed ? colors.danger : finished ? colors.success : colors.muted, textAlign: "right" }}>
        {downloadText(t, kind, state, installed, size)}
      </span>
    </div>
    <div style={{ height: large ? 6 : 4, borderRadius: 3, background: "rgba(255,255,255,.08)", overflow: "hidden" }}>
      <div style={{ width: `${percent}%`, height: "100%", background: failed ? colors.danger : finished ? colors.success : colors.accent }} />
    </div>
    {failed && <DialogButton className="dsh-btn" onClick={onRetry}
      style={{ ...buttonStyle(), height: 30, fontSize: 13, padding: "0 12px", alignSelf: "flex-start" }}>{t("retry")}</DialogButton>}
  </div>;
}

/** The runtime and, where this CPU runs it, speech recognition. */
function DownloadRows({ t, status, downloads, large }: { t: T; status: RuntimeStatus; downloads: Downloads; large?: boolean }) {
  return <>
    <DownloadRow t={t} kind="runtime" label={t("doneRuntime")} state={downloads.runtime} installed={status.installed}
      size={status.download_size ?? 0} onRetry={() => downloads.retry("runtime")} large={large} />
    {status.voice_supported && <DownloadRow t={t} kind="voice" label={t("settingVoice")} state={downloads.voice} installed={status.voice_installed}
      size={status.voice_download_size ?? 0} onRetry={() => downloads.retry("voice")} large={large} />}
  </>;
}

/**
 * The steps on the left and, under them, the downloads. Finished steps and the
 * furthest one reached can be opened again.
 */
function StepRail({ t, step, furthest, status, downloads, onSelect }: {
  t: T; step: Step; furthest: number; status: RuntimeStatus | null; downloads: Downloads; onSelect: (step: Step) => void;
}) {
  const labels: Record<Step, string> = { key: t("stepModel"), approval: t("stepApproval"), done: t("stepDone") };
  const current = STEPS.indexOf(step);
  const ready = !!status && componentsReady(status);
  return <Focusable flow-children="column" style={{ width: 280, flexShrink: 0, background: "rgba(0,0,0,.18)", padding: `22px 0 ${FOOTER + 14}px`, display: "flex", flexDirection: "column", boxSizing: "border-box" }}>
    <div style={{ padding: "0 28px", fontSize: 13, color: colors.muted }}>{PLUGIN_NAME}</div>
    <div style={{ padding: "0 28px 18px", marginTop: 2, fontSize: 24, fontWeight: 700 }}>{t("setupPageTitle")}</div>
    {STEPS.map((id, index) => {
      const active = index === current;
      const done = id === "key" ? !!status?.has_api_key : id === "done" ? ready && furthest >= index : index < furthest;
      const open = index <= furthest;
      return <DialogButton key={id} className="dsh-row" disabled={!open} focusable={open} onClick={() => onSelect(id)} style={{
        width: "100%", minWidth: 0, height: 50, padding: 0, borderRadius: 0, textAlign: "left",
        display: "flex", alignItems: "center", gap: 14, fontSize: 18,
        paddingLeft: active ? 25 : 28, borderLeft: active ? `3px solid ${colors.accent}` : "none",
        background: active ? "linear-gradient(90deg, rgba(26,159,255,.3), rgba(26,159,255,0))" : "transparent",
        color: active || done ? colors.text : colors.muted, opacity: 1,
      }}>
        <span style={{
          width: 28, height: 28, borderRadius: "50%", boxSizing: "border-box", flex: "0 0 auto",
          display: "flex", alignItems: "center", justifyContent: "center", fontSize: 14, fontWeight: 700,
          border: `2px solid ${done || active ? colors.accent : colors.dim}`,
          background: done ? colors.accent : "transparent", color: done ? "#0e141b" : active ? colors.accentText : colors.muted,
        }}>{done ? <CheckIcon size={15} /> : index + 1}</span>{labels[id]}
      </DialogButton>;
    })}
    {/* The last step shows the downloads itself while they run. */}
    {status && !(step === "done" && !ready) && <Focusable flow-children="column" style={{
      margin: "auto 16px 0", padding: "12px 14px", borderRadius: 6, background: "rgba(0,0,0,.28)", display: "flex", flexDirection: "column", gap: 10,
    }}>
      <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12, color: colors.muted }}>
        <span>{t("dlTitle")}</span>{!ready && <span>{t("dlNoWait")}</span>}
      </div>
      <DownloadRows t={t} status={status} downloads={downloads} />
    </Focusable>}
  </Focusable>;
}

const h1: CSSProperties = { margin: 0, fontSize: 28, fontWeight: 700 };
const lead: CSSProperties = { margin: 0, color: colors.muted, maxWidth: 760, fontSize: 15 };
const card: CSSProperties = {
  maxWidth: 900, boxSizing: "border-box", background: colors.card, border: "1px solid rgba(124,196,255,.2)", borderRadius: 6, padding: "18px 20px",
};

function Button({ primary, onClick, disabled, children }: { primary?: boolean; onClick: () => void; disabled?: boolean; children: ReactNode }) {
  return <DialogButton className="dsh-btn" style={buttonStyle(primary)} disabled={disabled} onClick={onClick}>{children}</DialogButton>;
}

/** Step 1: get a key onto the device, by phone first; another provider and typing are a press away. */
function KeyStep({ t, onNext }: { t: T; onNext: () => void }) {
  const [list, setList] = useState<ProviderInfo[]>([]);
  const [provider, setProvider] = useState(DEEPSEEK);
  const [mode, setMode] = useState<"phone" | "providers" | "manual">("phone");
  const [phoneOff, setPhoneOff] = useState(false);
  // Settings > Model opens this step with the provider whose key is being added.
  const [chosen] = useState(takeSetupProvider);

  useEffect(() => {
    void Promise.all([listProviders(), getSettings()]).then(([providers, values]) => {
      setList(providers);
      setProvider(chosen ?? values.provider);
    });
  }, []);
  const info = list.find(entry => entry.id === provider);
  const name = info?.name ?? "DeepSeek";
  const consoleUrl = info?.console ?? "platform.deepseek.com";

  if (mode === "providers") return <ProviderList t={t} list={list} provider={provider}
    onPick={id => { setProvider(id); setMode("phone"); }} onBack={() => setMode("phone")} />;
  if (mode === "manual" || phoneOff) return <ManualKey t={t} provider={provider} name={name} consoleUrl={consoleUrl} info={info}
    onSaved={onNext} onBack={phoneOff ? undefined : () => setMode("phone")} onProviders={() => setMode("providers")} onLater={onNext} />;

  return <>
    <h1 style={h1}>{t("keyPhoneTitle", { provider: name })}</h1>
    <p style={lead}>{t("keyLead")}</p>
    <PhoneHandoff t={t} provider={provider} onSaved={onNext} onUnavailable={() => setPhoneOff(true)} />
    <div style={{ fontSize: 14, color: colors.muted }}>
      {info?.has_key ? t("keySaved") : t("keyCreate", { console: consoleUrl })}
    </div>
    <Actions>
      <Button onClick={() => setMode("providers")}>{t("keyChangeProvider")}</Button>
      <Button onClick={() => setMode("manual")}>{t("keyTypeIt")}</Button>
      <Button onClick={onNext}>{t("keyLater")}</Button>
    </Actions>
  </>;
}

const HANDOFF_POLL_MS = 1000;

/** A QR code a phone on the same network scans to send the key here, so nobody types it on the handheld. */
function PhoneHandoff({ t, provider, onSaved, onUnavailable }: { t: T; provider: string; onSaved: () => void; onUnavailable: () => void }) {
  const [state, setState] = useState<KeyHandoffState | null>(null);

  useEffect(() => () => { void keyHandoffStop(); }, []);
  // The phone page asks for the chosen provider's key; a running server just switches provider.
  useEffect(() => {
    let live = true;
    void keyHandoffStart(getLanguage(), provider).then(next => { if (live) setState(next); });
    return () => { live = false; };
  }, [provider]);
  const waiting = state?.phase === "waiting";
  useEffect(() => {
    if (!waiting) return;
    const timer = setInterval(() => { void keyHandoffState().then(setState); }, HANDOFF_POLL_MS);
    return () => clearInterval(timer);
  }, [waiting]);
  useEffect(() => { if (state?.phase === "saved") onSaved(); }, [state?.phase]);
  // Without a local network the phone can't reach this device: typing is the only way.
  const unavailable = !!state && (state.phase === "unavailable" || state.phase === "off" || !state.url);
  useEffect(() => { if (unavailable) onUnavailable(); }, [unavailable]);

  if (!state || unavailable) return <div style={{ ...card, color: colors.muted }}>{t("checking")}</div>;
  const line = (index: number, text: string) => <div style={{ display: "flex", alignItems: "baseline", gap: 12, color: colors.soft, fontSize: 16 }}>
    <span style={{ width: 22, height: 22, flex: "0 0 22px", borderRadius: "50%", background: colors.button, display: "inline-flex", alignItems: "center", justifyContent: "center", fontSize: 12, color: colors.text }}>{index}</span>
    {text}
  </div>;
  return <div style={{ ...card, display: "flex", alignItems: "center", gap: 26 }}>
    <QrCode text={state.url!} label={t("phoneQr")} size={180} />
    <div style={{ flex: 1, minWidth: 0, display: "flex", flexDirection: "column", gap: 12 }}>
      {line(1, t("phoneStep1"))}
      {line(2, t("phoneStep2"))}
      {line(3, t("phoneStep3"))}
      <div style={{ display: "flex", alignItems: "center", gap: 10, fontSize: 15, color: colors.accentText, paddingTop: 2 }}>
        <PhoneIcon size={18} />{t("phoneWaiting")}
      </div>
      <div style={{ ...mono, fontSize: 12, color: colors.dim, overflowWrap: "anywhere" }}>{state.url}</div>
    </div>
  </div>;
}

/** The providers as a list: the four most used, the rest one press further. */
function ProviderList({ t, list, provider, onPick, onBack }: {
  t: T; list: ProviderInfo[]; provider: string; onPick: (id: string) => void; onBack: () => void;
}) {
  const [all, setAll] = useState(false);
  const chosenIndex = list.findIndex(entry => entry.id === provider);
  const shown = all || chosenIndex >= 4 ? list : list.slice(0, 4);
  const rest = list.slice(4);
  return <>
    <h1 style={h1}>{t("providerPickTitle")}</h1>
    <p style={lead}>{t("providerPickLead")}</p>
    <div style={{ maxWidth: 900 }}>
      <RowGroup>
        {shown.map(entry => <Row key={entry.id} title={entry.name} onActivate={() => onPick(entry.id)}
          description={entry.id === DEEPSEEK ? t("providerRecommended") : entry.has_key ? t("keySavedShort") : entry.console}
          icon={<ProviderIcon id={entry.id} name={entry.name} />}
          aside={entry.id === provider && <span style={{ paddingRight: 14, display: "inline-flex", color: colors.accentText }}><CheckIcon size={20} /></span>} />)}
        {shown.length < list.length && <Row title={t("providerMore")} description={rest.map(entry => entry.name).join(" · ")}
          icon={<span style={{ display: "inline-flex", gap: 2 }}>{rest.slice(0, 3).map(entry => <ProviderIcon key={entry.id} id={entry.id} name={entry.name} size={14} />)}</span>}
          onActivate={() => setAll(true)}
          aside={<ChevronRightIcon size={14} color={colors.muted} />} />}
      </RowGroup>
    </div>
    <Actions><Button onClick={onBack}>{t("keyBackToPhone")}</Button></Actions>
  </>;
}

/** Typing the key with the on-screen keyboard; also the only way without a local network. */
function ManualKey({ t, provider, name, consoleUrl, info, onSaved, onBack, onProviders, onLater }: {
  t: T; provider: string; name: string; consoleUrl: string; info?: ProviderInfo;
  onSaved: () => void; onBack?: () => void; onProviders: () => void; onLater: () => void;
}) {
  const [key, setKey] = useState("");
  const [result, setResult] = useState<KeyCheck | "checking" | null>(null);
  useEffect(() => { setResult(null); }, [provider]);

  const submit = async () => {
    setResult("checking");
    const check = await addApiKey(key, provider);
    setResult(check);
    if (check === "ok") onSaved();
  };
  const message = result === "checking" ? t("keyChecking") : result === "ok" ? t("keyOk")
    : result === "invalid" ? t("keyInvalid", { provider: name }) : result === "network" ? t("keyNetwork", { provider: name })
    : result === "no_models" ? t("keyNoModels", { provider: name })
    : info?.has_key ? t("keySaved") : t("keyCreate", { console: consoleUrl });
  const color = result === "ok" ? colors.success : result === "invalid" || result === "network" || result === "no_models" ? colors.danger : colors.muted;

  return <>
    <h1 style={h1}>{t("keyManualTitle", { provider: name })}</h1>
    <p style={lead}>{onBack ? t("keyLead") : t("phoneUnavailable")}</p>
    <div className="dsh-key-field" style={{ maxWidth: 900, display: "flex", flexDirection: "column", gap: 8 }}>
      {/* Steam's field adds a bottom margin that leaves a gap above the message. */}
      <style>{".dsh-key-field .DialogInputLabelGroup { margin-bottom: 0 !important; }"}</style>
      <TextField label={t("keyLabel")} bIsPassword spellCheck={false} {...PASSWORD} value={key}
        onChange={event => { setKey(event.currentTarget.value); setResult(null); }} />
      <div style={{ fontSize: 15, color }}>{message}</div>
    </div>
    <Actions>
      <Button onClick={onProviders}>{t("keyChangeProvider")}</Button>
      {onBack && <Button onClick={onBack}>{t("keyBackToPhone")}</Button>}
      <Button onClick={onLater}>{t("keyLater")}</Button>
      <Button primary disabled={!key.trim() || result === "checking"} onClick={() => { void submit(); }}>{t("keyCheck")}</Button>
    </Actions>
  </>;
}

/** Step 2: the approval preset new chats start with; running without asking is recommended and preselected, behind the risk confirmation. */
function ApprovalStep({ t, onBack, onNext }: { t: T; onBack: () => void; onNext: () => void }) {
  const [values, setValues] = useState<Settings | null>(null);
  const [permission, setPermission] = useState<Permission>("danger-full-access");
  const [accepted, setAccepted] = useState(false);

  useEffect(() => {
    void getSettings().then(loaded => {
      setValues(loaded);
      setAccepted(loaded.risk_accepted);
      if (loaded.risk_accepted) setPermission(loaded.default_permission);
    });
  }, []);

  const save = async () => {
    await saveSettings({ default_permission: permission, risk_accepted: permission === "danger-full-access" && accepted });
    onNext();
  };
  return <>
    <h1 style={h1}>{t("approvalTitle")}</h1>
    <p style={lead}>{t("approvalLead")}</p>
    <div style={{ maxWidth: 900 }}>
      <PermissionCards t={t} value={permission} accepted={accepted} onChange={setPermission} onAccept={setAccepted} />
    </div>
    <div style={{ maxWidth: 820, fontSize: 13, color: colors.muted }}>
      {t("approvalNote")}
    </div>
    <Actions>
      <Button onClick={onBack}>{t("back")}</Button>
      <Button primary disabled={!values || (permission === "danger-full-access" && !accepted)} onClick={() => { void save(); }}>{t("next")}</Button>
    </Actions>
  </>;
}

/** Step 3: what is still downloading, or what was set up and how to start talking. */
function DoneStep({ t, status, downloads, onBack }: { t: T; status: RuntimeStatus; downloads: Downloads; onBack: () => void }) {
  const [values, setValues] = useState<Settings | null>(null);
  const [providers, setProviders] = useState<ProviderInfo[]>([]);
  useEffect(() => {
    void getSettings().then(setValues);
    void listProviders().then(setProviders);
  }, []);
  const providerName = (id: string) => providers.find(entry => entry.id === id)?.name ?? id;
  const full = values?.default_permission === "danger-full-access";
  const ready = componentsReady(status);

  const summary = <div style={{ maxWidth: 900 }}>
    <RowGroup>
      <Row title={t("doneModel")} aside={<Value ok={status.has_api_key}>
        {status.has_api_key && values ? `${providerName(values.provider)} · ${modelLabel(t, values.provider, values.model)}` : t("notSet")}
      </Value>} />
      {ready && <Row title={t("doneRuntime")} aside={<Value ok>{status.dsh}</Value>} />}
      {ready && status.voice_supported && <Row title={t("settingVoice")} aside={<Value ok>{t("phaseDone")}</Value>} />}
      {values && <Row title={t("donePermission")} aside={<Value ok={!full} warn={full}>{full ? t("approvalFull") : t("approvalAsk")}</Value>} />}
    </RowGroup>
  </div>;

  if (!ready) return <>
    <h1 style={h1}>{t("waitTitle")}</h1>
    <p style={lead}>{t("waitLead")}</p>
    <div style={{ ...card, display: "flex", flexDirection: "column", gap: 16 }}>
      <DownloadRows t={t} status={status} downloads={downloads} large />
    </div>
    {summary}
    <Actions>
      <Button onClick={onBack}>{t("back")}</Button>
      <Button primary onClick={() => Navigation.NavigateBack()}>{t("backToGame")}</Button>
    </Actions>
  </>;

  return <>
    <h1 style={h1}>{t("doneTitle")}</h1>
    <div style={{ maxWidth: 900, boxSizing: "border-box", display: "flex", alignItems: "center", gap: 18, padding: "18px 20px", borderRadius: 6, background: "linear-gradient(90deg, rgba(26,159,255,.18), rgba(26,159,255,.04))" }}>
      <span style={{ width: 52, height: 52, flex: "0 0 52px", borderRadius: "50%", background: colors.soft, color: "#0e141b", display: "flex", alignItems: "center", justifyContent: "center", fontSize: 24, fontWeight: 800 }}>Y</span>
      <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
        <span style={{ fontSize: 19, fontWeight: 700 }}>{t("doneTry")}</span>
        <span style={{ fontSize: 14, color: colors.muted }}>{t("doneTryHint")}</span>
      </div>
    </div>
    {summary}
    <div style={{ fontSize: 14, color: status.has_api_key ? colors.muted : colors.warning }}>{status.has_api_key ? t("doneChangeLater") : t("noKeyLater")}</div>
    <Actions>
      <Button primary onClick={() => { statusChanged(); Navigation.NavigateBack(); Navigation.OpenQuickAccessMenu(QuickAccessTab.Decky); }}>{t("startUsing")}</Button>
    </Actions>
  </>;
}

function Value({ ok, warn, children }: { ok?: boolean; warn?: boolean; children: ReactNode }) {
  return <span style={{ ...mono, flex: "0 0 auto", paddingRight: 14, fontSize: 14, color: warn ? colors.warning : ok ? colors.success : colors.warning }}>{children}</span>;
}
