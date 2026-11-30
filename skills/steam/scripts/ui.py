#!/usr/bin/env python3
"""Read and drive Steam's Game Mode interface the way the player would.

Runs JavaScript in Steam's SharedJSContext (through steamclient.py's
client) against the Big Picture / Game Mode main window's page: what page and
dialog are open, which buttons and toggles are on screen, and clicking them,
going to a page, going back, typing into a field.

Usage: ui.py screen | click <text> | go <where> | back | type <text>
Output is JSON on stdout; errors go to stderr with exit code 1.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import steamclient  # noqa: E402

# The Game Mode main window, its history (react-router) and the open dialog, if any.
# Items are visible things the player can act on, innermost first, with their state.
PRELUDE = r"""
const ws = SteamUIStore?.WindowStore;
const main = ws?.GamepadUIMainWindowInstance ?? ws?.SteamUIWindows?.[0];
const win = main?.BrowserWindow ?? main?.m_BrowserWindow;
if (!win) throw new Error("Steam's Game Mode window was not found; is Steam in Game Mode or Big Picture?");
const doc = win.document;
const history = main.m_history;
// Shown on the page, though maybe scrolled out of view (see offscreen).
const visible = el => {
  const r = el.getBoundingClientRect();
  if (r.width < 2 || r.height < 2) return false;
  const style = win.getComputedStyle(el);
  return style.visibility !== "hidden" && style.display !== "none" && Number(style.opacity) > 0.05;
};
const offscreen = el => {
  const r = el.getBoundingClientRect();
  return r.bottom < 0 || r.right < 0 || r.top > win.innerHeight || r.left > win.innerWidth;
};
const dialogs = () => [...doc.querySelectorAll(".ModalOverlayContent.active, [role=dialog]")].filter(visible);
const scope = () => dialogs().at(-1) ?? doc.body;
const labelledBy = el => (el.getAttribute("aria-labelledby") ?? "").split(/\s+/)
  .map(id => id && doc.getElementById(id)?.innerText).filter(Boolean).join(" ");
// A toggle without a label of its own takes the first line of the row it sits in.
const rowLabel = el => {
  if (!/^(checkbox|switch)$/.test(el.getAttribute("role") ?? "")) return "";
  for (let node = el.parentElement, depth = 0; node && depth < 5; node = node.parentElement, depth++) {
    const buttons = new Set([...node.querySelectorAll("button, [role=button]")].map(b => (b.innerText ?? "").trim()));
    const first = (node.innerText ?? "").split("\n").map(s => s.trim()).find(s => s && !buttons.has(s));
    if (first) return first;
  }
  return "";
};
const label = el => (el.getAttribute("aria-label") || labelledBy(el) || el.innerText || el.value || el.getAttribute("placeholder")
  || rowLabel(el) || "").replace(/\s+/g, " ").trim();
const SELECTOR = "button, [role=button], [role=link], [role=checkbox], [role=switch], [role=tab], [role=option], a[href], input, select, textarea, .Focusable, [tabindex]";
const items = () => {
  const all = [...scope().querySelectorAll(SELECTOR)].filter(el => visible(el) && label(el));
  // Keep the innermost clickables; rows and panels that hold other clickables are containers.
  const kept = all.filter(el => !all.some(other => other !== el && el.contains(other)));
  return kept.map(el => {
    const toggle = el.querySelector("[role=switch], [role=checkbox], .gamepaddialog_Toggle_9Ql-o") ?? el;
    const checked = toggle.getAttribute("aria-checked") ?? (toggle.className?.includes?.("_On") ? "true" : null);
    return {el, text: label(el).slice(0, 80),
      kind: el.tagName === "INPUT" || el.tagName === "TEXTAREA" ? "field" : (el.getAttribute("role") || el.tagName.toLowerCase()),
      on: checked === null ? undefined : checked === "true",
      focused: el === doc.activeElement || el.classList.contains("gpfocus") || undefined,
      offscreen: offscreen(el) || undefined,
      disabled: el.disabled || el.getAttribute("aria-disabled") === "true" || undefined};
  });
};
const state = () => {
  const dialog = dialogs().at(-1);
  const text = (dialog ?? doc.querySelector("[role=main], .MainBrowserContainer, #root") ?? doc.body).innerText ?? "";
  return {page: history?.location?.pathname ?? null,
    dialog: dialog ? text.replace(/\s+\n/g, "\n").trim().slice(0, 1500) : null,
    page_text: dialog ? undefined : text.replace(/\n{2,}/g, "\n").trim().slice(0, 2500),
    items: items().slice(0, 80).map(({el, ...rest}) => rest)};
};
const settle = () => new Promise(resolve => setTimeout(resolve, 700));
"""


def js_screen() -> str:
    return PRELUDE + "return state();"


def js_click(text: str, index: int | None, exact: bool) -> str:
    return PRELUDE + f"""
const want = {json.dumps(text.lower())};
const found = items().filter(i => {'i.text.toLowerCase() === want' if exact else 'i.text.toLowerCase().includes(want)'});
if (!found.length) throw new Error("Nothing on screen matches " + {json.dumps(text)} + "; run screen to see what is there");
const index = {json.dumps(index)};
if (found.length > 1 && index === null && !found.some(i => i.text.toLowerCase() === want))
  return {{ambiguous: found.map((i, n) => ({{index: n, text: i.text, kind: i.kind}}))}};
const pick = index !== null ? found[index] : (found.find(i => i.text.toLowerCase() === want) ?? found[0]);
if (!pick) throw new Error("No match with index " + index);
if (pick.disabled) throw new Error("That control is disabled: " + pick.text);
pick.el.scrollIntoView?.({{block: "center"}});
pick.el.focus?.();
pick.el.click();
await settle();
return {{clicked: pick.text, ...state()}};
"""


PAGES = {
    "home": "/library/home",
    "library": "/library",
    "downloads": "/downloads",
    "settings": "/settings",
    "friends": "/friends",
    "media": "/media",
    "store": "/steamweb",
}


def route(where: list[str]) -> str:
    first = where[0].lower()
    if first.startswith("/"):
        return where[0]
    if first in ("game", "app") and len(where) > 1:
        return f"/library/app/{int(where[1])}"
    if first == "properties" and len(where) > 1:
        return f"/app/{int(where[1])}/properties"
    if first == "settings" and len(where) > 1:
        return f"/settings/{where[1].lower()}"
    if first in PAGES:
        return PAGES[first]
    raise SystemExit(f"error: unknown place {' '.join(where)!r}; use one of {', '.join(PAGES)}, game <appid>, "
                     "properties <appid>, settings <section> or a /path")


def js_go(path: str) -> str:
    return PRELUDE + f"""
if (!history?.push) throw new Error("Steam's navigation is not available");
history.push({json.dumps(path)});
await settle();
return state();
"""


def js_back() -> str:
    return PRELUDE + """
const dialog = dialogs().at(-1);
if (dialog) {
  const cancel = items().map(i => i.el).find(el => /^(cancel|close|back|no|取消|关闭|返回|否)$/i.test(label(el)));
  if (!cancel) throw new Error("This dialog has no Cancel or Close button; click one of its items instead");
  cancel.click();
} else {
  history.goBack();
}
await settle();
return state();
"""


def js_type(text: str, field: str | None, submit: bool) -> str:
    return PRELUDE + f"""
const fields = items().filter(i => i.kind === "field");
const wanted = {json.dumps(field.lower() if field else None)};
let target = wanted ? fields.find(i => i.text.toLowerCase().includes(wanted))?.el
  : (doc.activeElement?.matches?.("input, textarea") ? doc.activeElement : fields[0]?.el);
if (!target) throw new Error("No text field on screen" + (wanted ? " matching " + wanted : ""));
target.focus();
const proto = target.tagName === "TEXTAREA" ? win.HTMLTextAreaElement.prototype : win.HTMLInputElement.prototype;
Object.getOwnPropertyDescriptor(proto, "value").set.call(target, {json.dumps(text)});
target.dispatchEvent(new win.Event("input", {{bubbles: true}}));
target.dispatchEvent(new win.Event("change", {{bubbles: true}}));
if ({json.dumps(submit)}) {{
  for (const type of ["keydown", "keyup"])
    target.dispatchEvent(new win.KeyboardEvent(type, {{key: "Enter", code: "Enter", keyCode: 13, bubbles: true}}));
}}
await settle();
return {{typed: {json.dumps(text)}, ...state()}};
"""


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Read and drive Steam's Game Mode interface.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("screen", help="the page and dialog on screen, their text and the buttons, toggles and fields")
    click = sub.add_parser("click", help="click the button, toggle, tab or list item showing this text")
    click.add_argument("text")
    click.add_argument("--index", type=int, help="which match, when several items show the text")
    click.add_argument("--exact", action="store_true", help="match the whole text, not part of it")
    go = sub.add_parser("go", help="open a page: home, library, downloads, settings [section], store, "
                                   "friends, media, game <appid>, properties <appid>, or a /path")
    go.add_argument("where", nargs="+")
    sub.add_parser("back", help="cancel the open dialog, or go back one page")
    typing = sub.add_parser("type", help="put text into a text field on screen")
    typing.add_argument("text")
    typing.add_argument("--field", help="the field's label or placeholder (default: the focused or first field)")
    typing.add_argument("--enter", action="store_true", help="press Enter afterwards")
    args = parser.parse_args(argv)

    scripts = {
        "screen": js_screen,
        "click": lambda: js_click(args.text, args.index, args.exact),
        "go": lambda: js_go(route(args.where)),
        "back": js_back,
        "type": lambda: js_type(args.text, args.field, args.enter),
    }
    try:
        value = steamclient.evaluate(scripts[args.command]())
    except steamclient.SteamError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(json.dumps(value, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
