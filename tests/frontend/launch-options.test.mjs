// The launch option edit of the steam skill (steamclient.py) runs in Steam's own page.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const source = readFileSync(new URL("../../skills/steam/scripts/steamclient.py", import.meta.url), "utf8");
const code = source.match(/EDIT_LAUNCH_JS = r"""([\s\S]*?)"""/)[1];
const edit = new Function(`${code}; return (old, { before = [], after = [], remove = [] }) => editLaunchOptions(old, before, after, remove);`)();

test("a new variable goes in front of wrappers, which take the rest as their command", () => {
  assert.equal(edit("~/.local/bin/mako-run %command%", { before: ["PROTON_LOG=1"] }), "PROTON_LOG=1 ~/.local/bin/mako-run %command%");
  assert.equal(edit("A=1 mako-run %command% -novid", { before: ["mangohud", "B=2"], after: ["-dx12"] }), "B=2 A=1 mako-run mangohud %command% -novid -dx12");
});

test("a variable that is set already is changed, not added again", () => {
  assert.equal(edit("PROTON_LOG=1 mako-run %command%", { before: ["PROTON_LOG=+relay"] }), "PROTON_LOG=+relay mako-run %command%");
  assert.equal(edit(`WINEDLLOVERRIDES="dxgi=n,b" %command%`, { before: ["WINEDLLOVERRIDES=dinput8=n,b"] }), `WINEDLLOVERRIDES="dxgi=n,b;dinput8=n,b" %command%`);
  assert.equal(edit("LANG=zh_CN.UTF-8 %command%", { before: ["LANG=zh_CN.UTF-8"] }), "LANG=zh_CN.UTF-8 %command%");
});

test("the rest is kept, and removing everything leaves nothing", () => {
  assert.equal(edit("-novid", { before: ["A=1"] }), "A=1 %command% -novid");
  assert.equal(edit("A=1 %command%", { remove: ["A=1"] }), "");
  assert.equal(edit("", { after: ["-windowed"] }), "%command% -windowed");
});
