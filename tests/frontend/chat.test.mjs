import assert from "node:assert/strict";
import test from "node:test";
import { basename, blocks, contextUsed, errorText, minutes, refused } from "../../src/utils/chat.ts";
import { tokenCount } from "../../src/utils/format.ts";

const tool = (id, status = "completed") => ({ kind: "tool", id, title: "run", input: "ls", status, output: "" });
const thought = text => ({ kind: "thought", id: null, text });
const user = text => ({ kind: "user", text });
const assistant = text => ({ kind: "assistant", id: null, text });

test("tool calls and thoughts in a row fold into one work block", () => {
  const result = blocks([user("hi"), thought("plan"), tool("a"), tool("b"), assistant("done")]);
  assert.deepEqual(result.map(block => block.type), ["item", "work", "item"]);
  const work = result[1];
  assert.deepEqual(work.tools.map(entry => entry.id), ["a", "b"]);
  assert.deepEqual(work.thoughts, ["plan"]);
  assert.equal(work.index, 1);
  // An answer came after it, so it is not the running part of the turn.
  assert.equal(work.last, false);
});

test("the work block at the end, or only followed by approvals, is the live one", () => {
  assert.equal(blocks([user("hi"), tool("a")])[1].last, true);
  const permission = { kind: "permission", request: "r", tool: "a", state: "pending" };
  assert.equal(blocks([user("hi"), tool("a"), permission])[1].last, true);
  const twice = blocks([tool("a"), assistant("x"), tool("b")]);
  assert.deepEqual(twice.filter(block => block.type === "work").map(block => block.last), [false, true]);
});

test("context use shows as a percentage only once dsh reports a size", () => {
  assert.equal(contextUsed({ used: 42_000, size: 128_000 }), "33%");
  assert.equal(contextUsed({ used: 5, size: 0 }), "");
  assert.equal(contextUsed(null), "");
  assert.equal(contextUsed(undefined), "");
});

test("small formatters", () => {
  assert.equal(minutes(0), "0:00");
  assert.equal(minutes(75), "1:15");
  assert.equal(basename("/home/deck/notes.txt"), "notes.txt");
});

test("a refusal uses its translation, or its detail when none exists", () => {
  const texts = { chatErrorBusy: "Still working" };
  const t = key => texts[key] ?? key;
  assert.equal(errorText(t, { ok: false, error: "busy", detail: "raw" }), "Still working");
  assert.equal(errorText(t, { ok: false, error: "strange", detail: "raw detail" }), "raw detail");
  assert.equal(errorText(t, { ok: false, error: "busy", detail: "" }, "voiceError"), "");
  assert.equal(errorText(t, refused(new Error("no answer"))), "no answer");
});

test("token counts are short, in the unit the language counts in", () => {
  assert.deepEqual([950, 1050, 25_873_194].map(count => tokenCount(count)), ["950", "1.1K", "25.9M"]);
  assert.deepEqual([950, 12_300, 25_873_194].map(count => tokenCount(count, "万")), ["950", "1.2 万", "2587 万"]);
});
