import { DialogButton, Focusable } from "@decky/ui";
import { CSSProperties, memo, useState } from "react";
import { ChatItem } from "../../utils/backend";
import { Block, capitalize, Tool } from "../../utils/chat";
import { tokenCount } from "../../utils/format";
import { useT } from "../../utils/i18n";
import { colors, mono } from "../../utils/theme";
import Markdown from "../Markdown";
import { Glyph, Icon } from "./widgets";

type T = ReturnType<typeof useT>;

type Work = Extract<Block, { type: "work" }>;
type WorkProps = { t: T; block: Work; live: boolean; open: boolean; onToggle: (index: number) => void };

const sameItems = <V,>(a: V[], b: V[]) => a.length === b.length && a.every((value, index) => value === b[index]);

/**
 * A folded run of commands and thoughts; closed until the player opens it, even while it runs.
 * blocks() builds new block objects on every snapshot, so the block counts as unchanged
 * while its tools are the same objects and its thoughts the same text.
 */
export const WorkBlock = memo(function WorkBlock({ t, block, live, open, onToggle }: WorkProps) {
  const failed = block.tools.some(tool => tool.status === "failed");
  const label = block.tools.length ? t("chatRanCommands", { count: String(block.tools.length) }) : t("chatThought");
  return <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
    <DialogButton className="dsh-btn" onClick={() => onToggle(block.index)}
      style={{ width: "auto", minWidth: 0, alignSelf: "flex-start", height: 26, padding: "0 6px", background: "transparent", color: failed ? colors.danger : colors.muted, fontSize: 13, display: "flex", alignItems: "center", gap: 6 }}>
      <Icon size={14}><path d="m4 7 5 5-5 5M12 19h8" /></Icon>{live ? `${label} …` : label}
      <Icon size={13}>{open ? <path d="m6 9 6 6 6-6" /> : <path d="m9 6 6 6-6 6" />}</Icon>
    </DialogButton>
    {open && <div style={{ display: "flex", flexDirection: "column", gap: 3, paddingLeft: 6 }}>
      {block.thoughts.map((text, index) => <div key={`t${index}`} style={{ fontSize: 12, color: colors.dim, whiteSpace: "pre-wrap", overflowWrap: "anywhere", maxHeight: live ? undefined : 54, overflow: "hidden" }}>{text}</div>)}
      {block.tools.map(tool => <ToolRow key={tool.id} t={t} tool={tool} />)}
    </div>}
  </div>;
}, (before, after) => before.t === after.t && before.live === after.live && before.open === after.open
  && before.onToggle === after.onToggle && before.block.index === after.block.index
  && sameItems(before.block.tools, after.block.tools) && sameItems(before.block.thoughts, after.block.thoughts));

/** One command; A shows or hides what it printed. A failed one starts open, since its output says why. */
function ToolRow({ t, tool }: { t: T; tool: Tool }) {
  const running = tool.status !== "completed" && tool.status !== "failed";
  const failed = tool.status === "failed";
  const [shown, setShown] = useState<boolean | null>(null);
  const open = shown ?? failed;
  const output = tool.output.trim();
  const style: CSSProperties = { ...mono, fontSize: 12, color: colors.muted, display: "flex", gap: 6, overflowWrap: "anywhere" };
  return <>
    <Focusable className="dsh-msg" onActivate={() => setShown(!open)} onClick={() => setShown(!open)} style={style}>
      <span style={{ color: failed ? colors.danger : running ? colors.warning : colors.success, flexShrink: 0 }}>{running ? "…" : failed ? "✗" : "✓"}</span>
      <span style={{ flex: 1, minWidth: 0 }}><span style={{ color: colors.soft }}>{tool.title}</span> {tool.input}</span>
      {!running && <Icon size={12}>{open ? <path d="m6 9 6 6 6-6" /> : <path d="m9 6 6 6-6 6" />}</Icon>}
    </Focusable>
    {open && !running && <pre style={{ ...mono, fontSize: 11, lineHeight: 1.4, margin: "0 0 2px 14px", padding: "4px 6px", borderRadius: 3, background: "rgba(0,0,0,.35)", color: failed ? "#ff9b9b" : colors.muted, whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{output || t("chatToolOutputNone")}</pre>}
  </>;
}

// An approval longer than this is worth reading from its start, which is above the buttons.
const LONG_REQUEST = 400;

/**
 * One message, approval or notice in the chat. `tool` is the command an approval is for;
 * with `talking`, Y and X belong to the recording, so an approval does not show them.
 * Re-rendered only when its own item changes: unchanged items keep their objects across polls.
 */
export const Item = memo(function Item({ t, item, tool, talking, onAnswer }: { t: T; item: ChatItem; tool?: Tool; talking?: boolean; onAnswer: (request: string, allow: boolean) => void }) {
  switch (item.kind) {
    case "user":
      return <Focusable className="dsh-msg" onActivate={() => undefined} style={{ alignSelf: "flex-end", maxWidth: "88%", background: "rgba(26,159,255,.18)", border: "1px solid rgba(124,196,255,.25)", borderRadius: 10, padding: "6px 10px", whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
        {item.text}
        {item.files?.length ? <div style={{ fontSize: 12, color: colors.accentText }}>{item.files.join(" · ")}</div> : null}
      </Focusable>;
    case "assistant":
      return <div style={{ fontSize: 14, lineHeight: 1.6 }}><Markdown text={item.text} focusable /></div>;
    case "permission": {
      if (item.state !== "pending") {
        const label = item.state === "allowed" ? t("chatAllowed") : item.state === "rejected" ? t("chatRejected") : t("chatExpired");
        return <div style={{ fontSize: 12, color: colors.muted }}>{t("chatApprove")} · {label}</div>;
      }
      const request = item.input || tool?.input || tool?.title;
      return <div style={{ border: "1px solid rgba(245,185,66,.45)", background: "rgba(245,185,66,.08)", borderRadius: 4, padding: "8px 10px", display: "flex", flexDirection: "column", gap: 6 }}>
        <div style={{ color: colors.warning, fontWeight: 700, display: "flex", alignItems: "center", gap: 6 }}>
          <Icon size={15}><path d="M8 13V5a1.5 1.5 0 0 1 3 0v6M11 11V4a1.5 1.5 0 0 1 3 0v7M14 11V5.5a1.5 1.5 0 0 1 3 0V14a7 7 0 0 1-7 7h-.5A6.5 6.5 0 0 1 4 15.5V11a1.5 1.5 0 0 1 3 0v3" /></Icon>
          {t("chatApprove")}
        </div>
        {request && <code style={{ ...mono, fontSize: 12, background: "rgba(0,0,0,.35)", borderRadius: 3, padding: "4px 6px", color: colors.soft, whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{request}</code>}
        {!!item.cut && <div style={{ fontSize: 12, color: colors.warning }}>{t("chatApproveCut", { count: String(item.cut) })}</div>}
        {request && request.length > LONG_REQUEST && <div style={{ fontSize: 12, color: colors.warning }}>{t("chatApproveLong")}</div>}
        <Focusable flow-children="horizontal" style={{ display: "flex", gap: 6 }}>
          <DialogButton className="dsh-btn" style={{ flex: 1, minWidth: 0, height: 34, padding: 0, background: colors.soft, color: "#0e141b", display: "flex", alignItems: "center", justifyContent: "center", gap: 6 }} onClick={() => onAnswer(item.request, true)}>{!talking && <Glyph letter="Y" dark size={16} />}{t("chatAllow")}</DialogButton>
          <DialogButton className="dsh-btn" style={{ flex: 1, minWidth: 0, height: 34, padding: 0, background: colors.button, color: colors.text, display: "flex", alignItems: "center", justifyContent: "center", gap: 6 }} onClick={() => onAnswer(item.request, false)}>{!talking && <Glyph letter="X" size={16} />}{t("chatReject")}</DialogButton>
        </Focusable>
      </div>;
    }
    case "notice": {
      const key = `chatNotice${capitalize(item.code)}` as Parameters<T>[0];
      const text = t(key, { detail: item.text });
      const tone = item.code === "error" || item.code === "exited" ? colors.danger : item.code === "end_turn" ? colors.dim : colors.muted;
      const unit = t("tenThousand");
      const tokens = item.tokens && t("chatTokens", { total: tokenCount(item.tokens.total, unit), cached: tokenCount(item.tokens.cached, unit) });
      return <div style={{ fontSize: 12, color: tone, overflowWrap: "anywhere" }}>{text === key ? item.code : text}{tokens && <span style={{ color: colors.dim }}> · {tokens}</span>}</div>;
    }
    default:
      return null;
  }
});
