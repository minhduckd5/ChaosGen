"use strict";
// Review source and run fabricated state/DOM only; no HTTP server or packages.
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const assert = require("node:assert/strict");
const root = path.resolve(__dirname, "..");
const html = fs.readFileSync(path.join(root, "web/demo-offline/advisor.html"), "utf8");
const code = html.match(/<script id="advisor-code">([\s\S]*?)<\/script>/)[1];
let networkCalls = 0;
const denied = () => { networkCalls++; throw new Error("Network denied in synthetic UI test"); };
const context = vm.createContext({fetch:denied, XMLHttpRequest:denied, WebSocket:denied, EventSource:denied});
vm.runInContext(code, context, {timeout:1000});
const demo = context.LabAdvisorDemo.createDemo();
const initial = demo.snapshot();
assert.equal(initial.queue.length, 0);
initial.candidate.execution_authorized = true;
assert.equal(demo.snapshot().candidate.execution_authorized, false);
demo.enqueue(); demo.enqueue();
assert.equal(demo.snapshot().queue.length, 1);
assert.equal(demo.snapshot().audit.length, 1);
assert.throws(() => demo.decide("wrong-id", "APPROVED_SIMULATION"));
assert.throws(() => demo.decide("synthetic-cpu-frontend", "INJECT"));
demo.decide("synthetic-cpu-frontend", "APPROVED_SIMULATION");
demo.decide("synthetic-cpu-frontend", "APPROVED_SIMULATION");
assert.equal(demo.snapshot().audit.length, 2);
assert.throws(() => demo.decide("synthetic-cpu-frontend", "REJECTED_SIMULATION"));
const exportDTO = JSON.parse(JSON.stringify(demo.snapshot()));
for (const item of [exportDTO, exportDTO.candidate, ...exportDTO.queue, ...exportDTO.audit]) {
  assert.equal(item.label, "demo, gatekeeper bypassed");
  assert.equal(item.origin, "synthetic_fixture");
  assert.equal(item.execution_authorized, false);
}
class Element {
  constructor(tag) { this.tag = tag; this.children = []; this.listeners = {}; this.textContent = ""; this.disabled = false; }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.children = [...items]; }
  addEventListener(event, fn) { this.listeners[event] = fn; }
  click() { if (!this.disabled && this.listeners.click) this.listeners.click(); }
}
const elements = Object.fromEntries(["queue","queue-count","enqueue","message","audit","export"].map(id => [id,new Element(id)]));
const document = {getElementById:id=>elements[id], createElement:tag=>new Element(tag)};
const rendered = vm.createContext({document, fetch:denied, XMLHttpRequest:denied, WebSocket:denied, EventSource:denied});
vm.runInContext(code, rendered, {timeout:1000});
elements.enqueue.click();
assert.equal(elements.queue.children.length, 1);
assert.match(elements.queue.children[0].children[0].textContent, /demo, gatekeeper bypassed/);
elements.queue.children[0].children[2].children[1].click();
assert.equal(elements.queue.children[0].children[1].textContent, "REJECTED_SIMULATION");
assert.equal(JSON.parse(elements.audit.textContent).execution_authorized, false);
assert.equal(networkCalls, 0);
assert.match(html, /connect-src 'none'/);
assert.doesNotMatch(html, /<(?:script|link|img|iframe)\b[^>]*(?:src|href)=/i);
assert.doesNotMatch(code, /\b(?:fetch|XMLHttpRequest|WebSocket|EventSource|localStorage|sessionStorage)\b|innerHTML|eval\(/);
console.log("Advisor: synthetic state, DTO labels, idempotency, denial and DOM rendering passed; zero network dispatches.");
