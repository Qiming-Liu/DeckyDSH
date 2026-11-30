import { DialogButton, Focusable } from "@decky/ui";
import { CSSProperties } from "react";
import { ChatItem } from "../../utils/backend";
import { Block, capitalize, Tool } from "../../utils/chat";
import { useT } from "../../utils/i18n";
import { colors, mono } from "../../utils/theme";
import Markdown from "../Markdown";
import { Glyph, Icon } from "./widgets";

type T = ReturnType<typeof useT>;

/** A folded run of commands and thoughts; closed until the player opens it, even while it runs. */
export function WorkBlock({ t, block, live, open, onToggle }: { t: T; block: Extract<Block, { type: "work" }>; live: boolean; open: boolean; onToggle: () => void }) {
  const failed = block.tools.some(tool => tool.status === "failed");
  const label = block.tools.length ? t("chatRanCommands", { count: String(block.tools.length) }) : t("chatThought");
  return <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
    <DialogButton className="dsh-btn" onClick={onToggle}
      style={{ width: "auto", minWidth: 0, alignSelf: "flex-start", height: 26, padding: "0 6px", background: "transparent", color: failed ? colors.danger : colors.muted, fontSize: 13, display: "flex", alignItems: "center", gap: 6 }}>
      <Icon size={14}><path d="m4 7 5 5-5 5M12 19h8" /></Icon>{live ? `${label} …` : label}
      <Icon size={13}>{open ? <path d="m6 9 6 6 6-6" /> : <path d="m9 6 6 6-6 6" />}</Icon>
    </DialogButton>
    {open && <div style={{ display: "flex", flexDirection: "column", gap: 3, paddingLeft: 6 }}>
      {block.thoughts.map((text, index) => <div key={`t${index}`} style={{ fontSize: 12, color: colors.dim, whiteSpace: "pre-wrap", overflowWrap: "anywhere", maxHeight: live ? undefined : 54, overflow: "hidden" }}>{text}</div>)}
      {block.tools.map(tool => <ToolRow key={tool.id} tool={tool} />)}
    </div>}
  </div>;
}

function ToolRow({ tool }: { tool: Tool }) {
  const running = tool.status !== "completed" && tool.status !== "failed";
  const style: CSSProperties = { ...mono, fontSize: 12, color: colors.muted, display: "flex", gap: 6, overflowWrap: "anywhere" };
  return <Focusable className="dsh-msg" onActivate={() => undefined} style={style}>
    <span style={{ color: tool.status === "failed" ? colors.danger : running ? colors.warning : colors.success, flexShrink: 0 }}>{running ? "…" : tool.status === "failed" ? "✗" : "✓"}</span>
    <span><span style={{ color: colors.soft }}>{tool.title}</span> {tool.input}</span>
  </Focusable>;
}

/** One message, approval or notice in the chat. */
export function Item({ t, item, items, onAnswer }: { t: T; item: ChatItem; items: ChatItem[]; onAnswer: (allow: boolean) => void }) {
  switch (item.kind) {
    case "user":
      return <Focusable className="dsh-msg" onActivate={() => undefined} style={{ alignSelf: "flex-end", maxWidth: "88%", background: "rgba(26,159,255,.18)", border: "1px solid rgba(124,196,255,.25)", borderRadius: 10, padding: "6px 10px", whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
        {item.text}
        {item.files?.length ? <div style={{ fontSize: 12, color: colors.accentText }}>{item.files.join(" · ")}</div> : null}
      </Focusable>;
    case "assistant":
      return <div style={{ fontSize: 14, lineHeight: 1.6 }}><Markdown text={item.text} focusable /></div>;
    case "permission": {
      const tool = items.find((entry): entry is Tool => entry.kind === "tool" && entry.id === item.tool);
      if (item.state !== "pending") {
        const label = item.state === "allowed" ? t("chatAllowed") : item.state === "rejected" ? t("chatRejected") : t("chatExpired");
        return <div style={{ fontSize: 12, color: colors.muted }}>{t("chatApprove")} · {label}</div>;
      }
      return <div style={{ border: "1px solid rgba(245,185,66,.45)", background: "rgba(245,185,66,.08)", borderRadius: 4, padding: "8px 10px", display: "flex", flexDirection: "column", gap: 6 }}>
        <div style={{ color: colors.warning, fontWeight: 700, display: "flex", alignItems: "center", gap: 6 }}>
          <Icon size={15}><path d="M8 13V5a1.5 1.5 0 0 1 3 0v6M11 11V4a1.5 1.5 0 0 1 3 0v7M14 11V5.5a1.5 1.5 0 0 1 3 0V14a7 7 0 0 1-7 7h-.5A6.5 6.5 0 0 1 4 15.5V11a1.5 1.5 0 0 1 3 0v3" /></Icon>
          {t("chatApprove")}
        </div>
        {tool && <code style={{ ...mono, fontSize: 12, background: "rgba(0,0,0,.35)", borderRadius: 3, padding: "4px 6px", color: colors.soft, overflowWrap: "anywhere" }}>{tool.input || tool.title}</code>}
        <Focusable flow-children="horizontal" style={{ display: "flex", gap: 6 }}>
          <DialogButton className="dsh-btn" style={{ flex: 1, minWidth: 0, height: 34, padding: 0, background: colors.soft, color: "#0e141b", display: "flex", alignItems: "center", justifyContent: "center", gap: 6 }} onClick={() => onAnswer(true)}><Glyph letter="X" dark size={16} />{t("chatAllow")}</DialogButton>
          <DialogButton className="dsh-btn" style={{ flex: 1, minWidth: 0, height: 34, padding: 0, background: colors.button, color: colors.text, display: "flex", alignItems: "center", justifyContent: "center", gap: 6 }} onClick={() => onAnswer(false)}><Glyph letter="Y" size={16} />{t("chatReject")}</DialogButton>
        </Focusable>
      </div>;
    }
    case "notice": {
      const key = `chatNotice${capitalize(item.code)}` as Parameters<T>[0];
      const text = t(key, { detail: item.text });
      return <div style={{ fontSize: 12, color: item.code === "error" || item.code === "exited" ? colors.danger : colors.muted, overflowWrap: "anywhere" }}>{text === key ? item.code : text}</div>;
    }
    default:
      return null;
  }
}
