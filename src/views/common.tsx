import { DialogButton, Focusable, ToggleField } from "@decky/ui";
import type { ReactNode } from "react";
import { DEEPSEEK, Permission } from "../utils/backend";
import { useT } from "../utils/i18n";
import { colors } from "../utils/theme";

// Pieces that setup and Settings share, so a choice looks the same in both.

type T = ReturnType<typeof useT>;

/** A model's name as players see it: DeepSeek's two get their product names. */
export function modelLabel(t: T, provider: string, model: string) {
  if (provider !== DEEPSEEK) return model;
  return t(model === "deepseek-flash" ? "modelFlash" : "modelPro");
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
  const card = (id: Permission, title: string, points: string[], tag?: string) => {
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
        {tag && <span style={{ fontSize: 12, padding: "1px 8px", borderRadius: 9, background: colors.accent, color: "#0e141b" }}>{tag}</span>}
      </span>
      <span style={{ display: "flex", flexDirection: "column", gap: 2, paddingLeft: 28, fontSize: 13, fontWeight: 400, color: colors.muted }}>
        {(compact ? points.slice(0, 1) : points).map(point => <span key={point}>{point}</span>)}
      </span>
    </DialogButton>;
  };
  return <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
    <Focusable flow-children="horizontal" style={{ display: "flex", gap: 12 }}>
      {card("workspace-write", t("approvalAsk"), [t("approvalAskPoint1"), t("approvalAskPoint2")], t("tagRecommended"))}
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
