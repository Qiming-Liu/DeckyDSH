import { DialogButton, Focusable, TextField } from "@decky/ui";
import { CSSProperties, ReactNode, useEffect, useState } from "react";
import { voiceLevels } from "../../utils/backend";
import { minutes } from "../../utils/chat";
import { useT } from "../../utils/i18n";
import { colors, mono } from "../../utils/theme";

type T = ReturnType<typeof useT>;

export const LEVEL_BARS = 24;

export const ICONS = {
  eye: <><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z" /><circle cx="12" cy="12" r="3" /></>,
  clock: <><circle cx="12" cy="12" r="9" /><path d="M12 7v5l3 2" /></>,
  book: <><path d="M5 4h11a3 3 0 0 1 3 3v13H8a3 3 0 0 1-3-3z" /><path d="M5 17a3 3 0 0 1 3-3h11" /></>,
  copy: <><rect x="8" y="8" width="12" height="12" rx="2" /><path d="M16 8V5a1 1 0 0 0-1-1H5a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h3" /></>,
  star: <path d="M12 3l2.6 5.4 5.9.8-4.3 4.1 1 5.9L12 16.4 6.8 19.2l1-5.9L3.5 9.2l5.9-.8z" />,
  pencil: <path d="M4 20h4L19 9l-4-4L4 16z" />,
  archive: <><rect x="3" y="4" width="18" height="5" rx="1" /><path d="M5 9v10h14V9M10 13h4" /></>,
  trash: <path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13" />,
  hand: <path d="M8 13V5a1.5 1.5 0 0 1 3 0v6M11 11V4a1.5 1.5 0 0 1 3 0v7M14 11V5.5a1.5 1.5 0 0 1 3 0V14a7 7 0 0 1-7 7h-.5A6.5 6.5 0 0 1 4 15.5V11a1.5 1.5 0 0 1 3 0v3" />,
  ban: <><circle cx="12" cy="12" r="9" /><path d="m5.6 5.6 12.8 12.8" /></>,
  file: <><path d="M6 3h8l4 4v14H6z" /><path d="M14 3v4h4" /></>,
  camera: <><rect x="3" y="6" width="18" height="14" rx="2" /><circle cx="12" cy="13" r="3.5" /><path d="M8 6l1.5-2h5L16 6" /></>,
  plug: <path d="M9 2v5M15 2v5M6 7h12v4a6 6 0 0 1-12 0zM12 17v5" />,
  mic: <><rect x="9" y="3" width="6" height="11" rx="3" /><path d="M5 11a7 7 0 0 0 14 0M12 18v3" /></>,
};

export function Icon({ size = 18, color, children }: { size?: number; color?: string; children: ReactNode }) {
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke={color ?? "currentColor"} strokeWidth="2.2"
    strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" style={{ flexShrink: 0 }}>{children}</svg>;
}

export function IconButton({ label, onClick, height = 32, color, children }: { label: string; onClick: (target: EventTarget | null) => void; height?: number; color?: string; children: ReactNode }) {
  return <DialogButton className="dsh-btn" aria-label={label} onClick={event => onClick(event.currentTarget)}
    style={{ width: 32, minWidth: 32, height, padding: 0, background: "transparent", color: color ?? colors.soft, display: "flex", alignItems: "center", justifyContent: "center", flexShrink: 0 }}>
    <Icon size={17}>{children}</Icon>
  </DialogButton>;
}

/** Seconds since `since`; re-renders only itself once a second, not the chat around it. */
function useSeconds(since: number | null): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (since === null) return;
    setNow(Date.now());
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [since]);
  return since === null ? 0 : Math.max(0, Math.floor((now - since) / 1000));
}

/** A running m:ss clock since `since`. */
export function Elapsed({ since }: { since: number | null }) {
  return <>{minutes(useSeconds(since))}</>;
}

const LEVELS_MS = 120;

/**
 * The recording bar while recording: it asks for the microphone's loudness itself,
 * again only after each answer, so the chat does not re-render eight times a second.
 */
export function LiveWaveform({ since, label }: { since: number | null; label: string }) {
  const seconds = useSeconds(since);
  const [levels, setLevels] = useState<number[]>([]);
  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const poll = async () => {
      const next = await voiceLevels().catch(() => null);
      if (!active) return;
      if (next) setLevels(next);
      timer = setTimeout(() => { void poll(); }, LEVELS_MS);
    };
    void poll();
    return () => { active = false; clearTimeout(timer); };
  }, []);
  return <Waveform levels={levels} time={minutes(seconds)} label={label} />;
}

/** The red recording bar: the time, then white bars for the microphone's loudness, newest on the right. */
export function Waveform({ levels, time, label }: { levels: number[]; time: string; label: string }) {
  const bars = levels.length ? levels : Array<number>(LEVEL_BARS).fill(0);
  return <div role="status" aria-label={`${label} ${time}`} style={{ flex: 1, minWidth: 0, height: 40, boxSizing: "border-box", borderRadius: 20, background: colors.danger, padding: "0 12px", display: "flex", alignItems: "center", gap: 8, overflow: "hidden" }}>
    <span style={{ ...mono, flexShrink: 0, fontSize: 12, fontWeight: 700, color: "#fff" }}>{time}</span>
    <svg aria-hidden="true" viewBox={`0 0 ${bars.length * 4} 24`} preserveAspectRatio="none" style={{ flex: 1, minWidth: 0, height: 24 }}>
      {bars.map((level, index) => {
        const height = Math.max(2, level * 24);
        return <rect key={index} x={index * 4 + 1} y={(24 - height) / 2} width={2} height={height} rx={1} fill="#fff" />;
      })}
    </svg>
  </div>;
}

/** A controller button as Steam draws it: a light disc with the letter. */
export function Glyph({ letter, dark, size = 15 }: { letter: string; dark?: boolean; size?: number }) {
  return <span aria-hidden="true" style={{ width: size, height: size, borderRadius: "50%", flexShrink: 0, display: "inline-flex", alignItems: "center", justifyContent: "center", fontSize: Math.round(size * 0.6), fontWeight: 700, background: dark ? "#0e141b" : "#dcdedf", color: dark ? "#dcdedf" : "#0e141b" }}>{letter}</span>;
}

export function RoundButton({ label, background, color, disabled, size = 40, onClick, children }: { label: string; background: string; color: string; disabled?: boolean; size?: number; onClick: () => void; children: ReactNode }) {
  return <DialogButton className="dsh-round" aria-label={label} disabled={disabled} onClick={onClick}
    style={{ width: size, minWidth: size, height: size, padding: 0, borderRadius: "50%", background, color, opacity: disabled ? 0.5 : 1, display: "flex", alignItems: "center", justifyContent: "center", flexShrink: 0 }}>
    <Icon size={16}>{children}</Icon>
  </DialogButton>;
}

// Steam's showModal draws nothing when called from the Quick Access window, so
// confirmations and renaming are drawn inside the panel, like the menus.
/** `ok` replaces the confirm label; with `alert`, OK is the only button. */
export type PanelDialogSpec = { title: string; body?: string; input?: string; danger?: boolean; ok?: string; alert?: boolean; onClose: (ok: boolean, value: string) => void };

/** A confirmation (or the rename field) over the panel; B or Cancel closes it. */
export function PanelDialog({ t, spec }: { t: T; spec: PanelDialogSpec }) {
  const [value, setValue] = useState(spec.input ?? "");
  const button: CSSProperties = { flex: 1, minWidth: 0, height: 36, padding: 0, fontSize: 14, fontWeight: 700 };
  return <>
    <div onClick={() => spec.onClose(false, value)} style={{ position: "absolute", inset: 0, zIndex: 19, background: "rgba(0,0,0,.55)" }} />
    <Focusable onCancelButton={() => spec.onClose(false, value)} role="dialog" aria-label={spec.title}
      style={{ position: "absolute", left: 14, right: 14, top: "28%", zIndex: 20, background: "#1f2126", border: "1px solid rgba(255,255,255,.1)", borderRadius: 6, boxShadow: "0 16px 40px rgba(0,0,0,.6)", padding: "14px 14px 12px", display: "flex", flexDirection: "column", gap: 10 }}>
      <div style={{ fontSize: 16, fontWeight: 700, color: colors.text }}>{spec.title}</div>
      {spec.body && <div style={{ fontSize: 13, lineHeight: 1.45, color: colors.muted }}>{spec.body}</div>}
      {spec.input !== undefined && <TextField value={value} onChange={event => setValue(event.currentTarget.value)} />}
      <Focusable flow-children="horizontal" style={{ display: "flex", gap: 8 }}>
        {!spec.alert && <DialogButton className="dsh-btn" onClick={() => spec.onClose(false, value)} style={{ ...button, background: colors.button, color: colors.text }}>{t("cancel")}</DialogButton>}
        <DialogButton className="dsh-btn" {...(spec.input === undefined ? { autoFocus: true, preferredFocus: true } : {})} onClick={() => spec.onClose(true, value)}
          style={{ ...button, background: spec.danger ? colors.danger : colors.soft, color: spec.danger ? colors.text : "#0e141b" }}>{spec.ok ?? t("confirm")}</DialogButton>
      </Focusable>
    </Focusable>
  </>;
}

/** `note` is a short accent-coloured word on the right, e.g. "running". */
export type MenuEntry = "-" | { label: string; desc?: string; note?: string; icon?: ReactNode; selected?: boolean; disabled?: boolean; danger?: boolean; onSelect?: () => void };

/**
 * A menu drawn inside the panel, as in the design. Steam's own context menus
 * open in Big Picture's window and close the Quick Access menu.
 */
export function Popover({ entries, position, onClose }: { entries: MenuEntry[]; position: CSSProperties; onClose: () => void }) {
  let first = true;
  return <>
    <div onClick={onClose} style={{ position: "absolute", inset: 0, zIndex: 9 }} />
    <Focusable onCancelButton={onClose} style={{ position: "absolute", left: 14, right: 14, ...position, zIndex: 10, background: "#1f2126", border: "1px solid rgba(255,255,255,.08)", borderRadius: 4, boxShadow: "0 16px 40px rgba(0,0,0,.6)", padding: 4, display: "flex", flexDirection: "column", maxHeight: "70%", overflowY: "auto" }}>
      {entries.map((entry, index) => {
        if (entry === "-") return <div key={index} style={{ height: 1, background: "rgba(255,255,255,.08)", margin: "3px 0" }} />;
        const focus = first && !entry.disabled;
        if (focus) first = false;
        return <DialogButton key={index} className="dsh-item" disabled={entry.disabled} focusable={!entry.disabled}
          {...(focus ? { autoFocus: true, preferredFocus: true } : {})}
          onClick={() => { onClose(); entry.onSelect?.(); }}
          style={{ width: "100%", minWidth: 0, minHeight: 34, padding: "4px 8px", background: "transparent", textAlign: "left", display: "flex", alignItems: "center", gap: 8, fontSize: 14, opacity: entry.disabled ? 0.45 : 1, color: entry.danger ? "#ff9b9b" : entry.note ? colors.accentText : colors.text }}>
          {entry.icon && <Icon size={16}>{entry.icon}</Icon>}
          <span style={{ flex: 1, minWidth: 0, display: "flex", flexDirection: "column" }}>
            <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{entry.label}</span>
            {entry.desc && <span style={{ fontSize: 11, color: colors.muted, whiteSpace: "normal" }}>{entry.desc}</span>}
          </span>
          {entry.note && <span style={{ flexShrink: 0, display: "flex", alignItems: "center", gap: 5, fontSize: 11 }}>
            <span aria-hidden="true" style={{ width: 7, height: 7, borderRadius: "50%", background: colors.accent }} />{entry.note}
          </span>}
          {entry.selected && <Icon size={15} color={colors.accent}><path d="m5 12 5 5 9-10" /></Icon>}
        </DialogButton>;
      })}
    </Focusable>
  </>;
}
