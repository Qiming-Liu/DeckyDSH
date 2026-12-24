// Pure helpers for the chat panel. Type-only imports keep this file loadable by the
// frontend tests, which run it without Decky.
import type { ChatItem, ChatResult, ChatSnapshot } from "./backend";
import type { useT } from "./i18n";

type T = ReturnType<typeof useT>;
export type Tool = Extract<ChatItem, { kind: "tool" }>;

export function capitalize(text: string) { return text.charAt(0).toUpperCase() + text.slice(1); }

/** A backend refusal in the player's language, or its detail when no text exists for its code. */
export function errorText(t: T, result: Extract<ChatResult<unknown>, { ok: false }>, prefix = "chatError") {
  const key = `${prefix}${capitalize(result.error)}` as Parameters<T>[0];
  const text = t(key, { detail: result.detail });
  return text === key ? result.detail : text;
}

/** A request that failed outright (Decky's connection, an error the backend did not expect), as a refusal. */
export function refused(error: unknown): Extract<ChatResult<unknown>, { ok: false }> {
  return { ok: false, error: "failed", detail: error instanceof Error ? error.message : String(error) };
}

export function minutes(seconds: number) { return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`; }

export function basename(path: string) { return path.split("/").pop() || path; }

/** How full the model's context is, as "42%"; empty while dsh has not said. */
export function contextUsed(usage: Extract<ChatSnapshot, { busy: boolean }>["usage"] | undefined) {
  return usage && usage.size > 0 ? `${Math.round(usage.used / usage.size * 100)}%` : "";
}

export type Block =
  | { type: "item"; index: number; item: ChatItem }
  | { type: "work"; index: number; tools: Tool[]; thoughts: string[]; last: boolean };

/** Runs of tool calls and thoughts fold into one "ran N commands" line, as in the design. */
export function blocks(items: ChatItem[]): Block[] {
  const result: Block[] = [];
  items.forEach((item, index) => {
    if (item.kind === "tool" || item.kind === "thought") {
      const previous = result[result.length - 1];
      const work = previous?.type === "work" ? previous : { type: "work" as const, index, tools: [], thoughts: [], last: false };
      if (work !== previous) result.push(work);
      if (item.kind === "tool") work.tools.push(item); else work.thoughts.push(item.text);
    } else {
      result.push({ type: "item", index, item });
    }
  });
  const lastWork = [...result].reverse().find(block => block.type === "work");
  if (lastWork?.type === "work") lastWork.last = result[result.length - 1] === lastWork
    || result.slice(result.indexOf(lastWork) + 1).every(block => block.type === "item" && block.item.kind === "permission");
  return result;
}

export async function copyText(text: string) {
  try { await navigator.clipboard.writeText(text); return; } catch { /* Fall back below. */ }
  const area = document.createElement("textarea");
  area.value = text;
  document.body.appendChild(area);
  area.select();
  document.execCommand("copy");
  area.remove();
}
