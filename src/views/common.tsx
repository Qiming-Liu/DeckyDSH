import { DialogButton, Focusable, ToggleField } from "@decky/ui";
import { ReactNode, useEffect, useState } from "react";
import { DEEPSEEK, Permission, reasoningOptions, ReasoningOptions } from "../utils/backend";
import { useT } from "../utils/i18n";
import { colors } from "../utils/theme";

// Pieces that setup and Settings share, so a choice looks the same in both.

type T = ReturnType<typeof useT>;

/** A model's name as players see it: DeepSeek's two get their product names. */
export function modelLabel(t: T, provider: string, model: string) {
  if (provider !== DEEPSEEK) return model;
  return t(model === "deepseek-flash" ? "modelFlash" : "modelPro");
}

// Each provider's tile: a letter on its own colour, so the list scans by shape before reading.
const PROVIDER_TILES: Record<string, { letter: string; background: string; color?: string }> = {
  deepseek: { letter: "D", background: "#4d6bfe" },
  openai: { letter: "O", background: "#10a37f" },
  anthropic: { letter: "A", background: "#d97757" },
  google: { letter: "G", background: "#4285f4" },
  openrouter: { letter: "R", background: "#6467f2" },
  "moonshotai-cn": { letter: "K", background: "#2f3640" },
  moonshotai: { letter: "K", background: "#2f3640" },
  xai: { letter: "X", background: "#e8e8e8", color: "#0e141b" },
  mistral: { letter: "M", background: "#fa520f" },
};

/** A provider's tile, or a neutral one with its initial for a provider not listed above. */
export function ProviderIcon({ id, name, size = 30 }: { id: string; name?: string; size?: number }) {
  const tile = PROVIDER_TILES[id] ?? { letter: (name ?? id).charAt(0).toUpperCase(), background: colors.button };
  return <span aria-hidden="true" style={{
    width: size, height: size, flex: `0 0 ${size}px`, borderRadius: size / 4, background: tile.background, color: tile.color ?? "#fff",
    display: "inline-flex", alignItems: "center", justifyContent: "center", fontSize: size * 0.5, fontWeight: 800, lineHeight: 1,
  }}>{tile.letter}</span>;
}

/** A small status label; `tone` adds the matching colour, the words carry the meaning. */
export function Pill({ tone, children }: { tone?: "ok" | "warn"; children: ReactNode }) {
  const color = tone === "ok" ? colors.success : tone === "warn" ? colors.warning : colors.muted;
  const background = tone === "ok" ? "rgba(142,224,111,.14)" : tone === "warn" ? "rgba(245,185,66,.14)" : "rgba(255,255,255,.08)";
  return <span style={{ flex: "0 0 auto", fontSize: 12, padding: "1px 8px", borderRadius: 9, whiteSpace: "nowrap", color, background }}>{children}</span>;
}

/**
 * The two approval presets as cards side by side. Picking "don't ask" shows the
 * risk confirmation under the cards; the caller decides when the choice counts.
 */
export function PermissionCards({ t, value, accepted, onChange, onAccept, compact }: {
  t: T; value: Permission; accepted: boolean; onChange: (value: Permission) => void; onAccept: (accepted: boolean) => void; compact?: boolean;
}) {
  const card = (id: Permission, title: string, points: string[]) => {
    const selected = value === id;
    const risky = id === "danger-full-access";
    const tint = risky ? colors.warning : colors.accent;
    return <DialogButton key={id} className="dsh-row" onClick={() => onChange(id)} style={{
      flex: "1 1 0", minWidth: 0, minHeight: compact ? 0 : 132, padding: compact ? "12px 16px" : "16px 18px", textAlign: "left",
      display: "flex", flexDirection: "column", alignItems: "stretch", justifyContent: "flex-start", gap: 8, borderRadius: 6,
      border: `1px solid ${selected ? tint : risky ? "rgba(245,185,66,.25)" : colors.line}`,
      background: selected ? (risky ? "rgba(245,185,66,.08)" : "rgba(26,159,255,.1)") : colors.row,
    }}>
      <span style={{ display: "flex", alignItems: "center", gap: 10, fontSize: compact ? 16 : 18, fontWeight: 700, color: risky ? colors.warning : colors.text }}>
        <span style={{
          width: 18, height: 18, flex: "0 0 auto", borderRadius: "50%", boxSizing: "border-box",
          border: `2px solid ${selected ? tint : colors.dim}`, display: "inline-flex", alignItems: "center", justifyContent: "center",
        }}>{selected && <span style={{ width: 8, height: 8, borderRadius: "50%", background: tint }} />}</span>
        {title}
      </span>
      <span style={{ display: "flex", flexDirection: "column", gap: 2, paddingLeft: 28, fontSize: 13, fontWeight: 400, color: colors.muted }}>
        {(compact ? points.slice(0, 1) : points).map(point => <span key={point}>{point}</span>)}
      </span>
    </DialogButton>;
  };
  return <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
    <Focusable flow-children="horizontal" style={{ display: "flex", gap: 12 }}>
      {card("read-only", t("approvalRead"), [t("approvalReadPoint1"), t("approvalReadPoint2")])}
      {card("workspace-write", t("approvalAsk"), [t("approvalAskPoint1"), t("approvalAskPoint2")])}
      {card("danger-full-access", t("approvalFull"), [t("approvalFullPoint1"), t("approvalFullPoint2")])}
    </Focusable>
    {value === "danger-full-access" && <ToggleField label={t("riskConfirm")} checked={accepted} onChange={onAccept} bottomSeparator="none" />}
  </div>;
}

/** The buttons at the end of a page, above Steam's button hints; `hint` sits on the left. */
export function Actions({ hint, children }: { hint?: ReactNode; children: ReactNode }) {
  return <Focusable flow-children="horizontal" style={{
    marginTop: "auto", paddingTop: 12, borderTop: `1px solid ${colors.line}`,
    display: "flex", alignItems: "center", justifyContent: "flex-end", gap: 10,
  }}>
    {hint && <span style={{ marginRight: "auto", fontSize: 14, color: colors.muted }}>{hint}</span>}
    {children}
  </Focusable>;
}

const EFFORT_NAMES: Record<string, Parameters<T>[0]> = {
  "": "reasoningDefault", off: "reasoningOff", minimal: "reasoningOff", low: "reasoningLow",
  medium: "reasoningMedium", high: "reasoningHigh", max: "reasoningMax", xhigh: "reasoningMax",
};

/**
 * The reasoning efforts the model in use offers, as buttons (no menu over the page).
 * dsh reports them for an open chat; the list is read again when the model changes.
 */
export function ReasoningPicker({ t, model, value, onChange }: { t: T; model: string; value: string; onChange: (value: string) => void }) {
  const [offered, setOffered] = useState<ReasoningOptions | null>(null);
  useEffect(() => {
    let live = true;
    // The switch to a new model reaches dsh first; ask once it has answered.
    const timer = setTimeout(() => { void reasoningOptions().then(next => { if (live) setOffered(next); }).catch(() => undefined); }, 400);
    return () => { live = false; clearTimeout(timer); };
  }, [model]);
  const options = offered?.options ?? [];
  const chosen = options.some(option => option.value === value) ? value : offered?.current ?? "";
  return <div style={{ display: "flex", flexDirection: "column", gap: 6, padding: "4px 4px 8px" }}>
    <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
      <span style={{ fontSize: 16, color: colors.text }}>{t("reasoningTitle")}</span>
      <span style={{ fontSize: 12, color: colors.muted }}>
        {!offered || offered.current === null && !options.length ? t(offered ? "reasoningNone" : "reasoningUnknown") : t("reasoningDesc")}
      </span>
    </div>
    {options.length > 0 && <Focusable flow-children="horizontal" style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
      {options.map(option => {
        const selected = option.value === chosen;
        const name = EFFORT_NAMES[option.value];
        return <DialogButton key={option.value} className="dsh-btn" onClick={() => { if (!selected) onChange(option.value); }} style={{
          width: "auto", minWidth: 0, height: 34, padding: "0 16px", fontSize: 14,
          background: selected ? colors.soft : colors.button, color: selected ? "#0e141b" : colors.text,
        }}>{name ? t(name) : option.name}</DialogButton>;
      })}
    </Focusable>}
  </div>;
}
