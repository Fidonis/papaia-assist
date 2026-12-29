// Browser journeys of the chat window (ASS-42-A2, ASS-42-A5, ASS-44-A5, ASS-46-A1).
//
// Runs in Chromium of the design check's playwright-core (.pk/, scripts/design-tools.sh)
// against assist-api with the stand-ins of tests/design_serve.py, started by
// scripts/browser-check.sh. Each journey is one criterion:
//
//   phone      390 x 844: direct conversation, reminder card and room are usable,
//              every control lies inside the screen, no horizontal scrolling (ASS-42-A5)
//   keyboard   every page of ui/pages.yaml: Tab reaches every visible control (ASS-44-A5;
//              axe over every page is the design check's, scripts/design-check.sh)
//   first-use  a person who never wrote sees at most five example sentences; a click
//              puts one into the field and sends nothing (ASS-46-A1)
//   live       a reminder that becomes due appears in the open window without a
//              reload (ASS-42-A2)
//   card       the card of a typed reminder stays while the window redraws its lines,
//              and goes once it was saved, in another tab too (ASS-47-A2)
//
// Usage: node tests/browser/journeys.mjs BASE_URL PAGES STATE FRESH_STATE TRIGGER REPORT
// Exit 0: every journey passed; 1: a journey failed; 2: wrong use.
import { createRequire } from "node:module";
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";

const [baseUrl, pagesFile, stateFile, freshFile, trigger, reportFile] = process.argv.slice(2);
if (!reportFile || !/^http:\/\/127\.0\.0\.1:\d{4,5}$/.test(baseUrl)) {
  console.error("usage: journeys.mjs http://127.0.0.1:PORT PAGES STATE FRESH_STATE TRIGGER REPORT");
  process.exit(2);
}
const require = createRequire(resolve(".pk/package.json"));
const { chromium } = require("playwright-core");

const PHONE = { width: 390, height: 844 };
const DESKTOP = { width: 1440, height: 900 };
const LIVE_TEXT = "Erinnerung: Angebot nachfassen";
const MAX_EXAMPLES = 5;
const FOCUSABLE =
  "a[href], button:not([disabled]), input:not([type=hidden]):not([disabled]), select:not([disabled]), " +
  "textarea:not([disabled]), summary, [tabindex]:not([tabindex='-1'])";

const pages = readFileSync(pagesFile, "utf-8").split("\n").filter(Boolean);
const room = pages.find((p) => /^\/rooms\/[0-9a-f]{32}$/.test(p));
const results = [];

function check(journey, page, ok, detail) {
  results.push({ journey, page, ok: Boolean(ok), detail });
}

async function contextFor(browser, state, viewport) {
  return browser.newContext({ storageState: state, viewport, locale: "de-DE" });
}

// What the page offers to operate and where it lies; hidden and inert controls are not counted.
function controls(selector) {
  const seen = [];
  for (const el of document.querySelectorAll(selector)) {
    if (el.closest("[inert], [hidden], template")) continue;
    const box = el.getBoundingClientRect();
    const style = getComputedStyle(el);
    if (!box.width || !box.height || style.visibility === "hidden" || style.display === "none") continue;
    const name = (el.getAttribute("aria-label") || el.textContent || el.name || el.id || el.tagName).trim();
    seen.push({ name: name.slice(0, 60), left: box.left + scrollX, right: box.right + scrollX });
  }
  return seen;
}

async function phone(browser) {
  const ctx = await contextFor(browser, stateFile, PHONE);
  const page = await ctx.newPage();
  for (const path of ["/chat", "/chat?card=reminder", room]) {
    await page.goto(baseUrl + path);
    const width = await page.evaluate(() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]);
    check("phone", path, width[0] <= width[1], `scrollWidth ${width[0]}, clientWidth ${width[1]}`);
    const outside = (await page.evaluate(controls, FOCUSABLE)).filter((c) => c.left < -1 || c.right > PHONE.width + 1);
    check("phone", path, outside.length === 0, outside.length ? `outside the screen: ${JSON.stringify(outside)}` : "every control on the screen");
  }
  // Direct conversation: write and send; the message stands in the window.
  await page.goto(baseUrl + "/chat");
  await page.fill("#as-text", "Was steht morgen an?");
  await page.click("#as-send button[type=submit]");
  await page.waitForSelector("text=Was steht morgen an?", { timeout: 5000 }).then(
    () => check("phone", "/chat", true, "message sent and shown"),
    () => check("phone", "/chat", false, "the sent message did not appear"),
  );
  // Reminder card: its fields and its button can be used.
  await page.goto(baseUrl + "/chat?card=reminder");
  const card = await page.evaluate(() => {
    const form = document.querySelector("#as-cards form");
    if (!form) return null;
    return ["input[type=date]", "input[type=time]", "button[type=submit]"].map((s) => {
      const el = form.querySelector(s);
      const box = el ? el.getBoundingClientRect() : null;
      return Boolean(box && box.width && box.left >= 0 && box.right <= innerWidth);
    });
  });
  check("phone", "/chat?card=reminder", card && card.every(Boolean), `date, time, save usable: ${JSON.stringify(card)}`);
  // Room: write into the room.
  await page.goto(baseUrl + room);
  const field = page.locator("main textarea").first();
  const usable = (await field.count()) > 0 && (await field.isVisible());
  check("phone", room, usable, usable ? "the room's message field is usable" : "no message field in the room");
  await ctx.close();
}

// The stop of each visible control on the Tab path: the control itself; for a radio
// its group (arrow keys move inside it); for a control inside a closed <details> the
// summary that opens it with Enter. Every element gets its number, every control its stop.
function stops(selector) {
  const all = [...document.querySelectorAll(selector)];
  all.forEach((el, i) => el.setAttribute("data-journey-el", String(i)));
  const wanted = new Set();
  for (const el of all) {
    if (el.closest("[inert], [hidden], template")) continue;
    const box = el.getBoundingClientRect();
    if (!box.width || !box.height || getComputedStyle(el).visibility === "hidden") continue;
    let stop = el.type === "radio" ? `radio:${el.form ? el.form.action : ""}:${el.name}` : el.getAttribute("data-journey-el");
    for (let up = el.parentElement; up; up = up.parentElement) {
      const summary = up.tagName === "DETAILS" && !up.open ? up.querySelector(":scope > summary") : null;
      if (summary && summary !== el) stop = summary.getAttribute("data-journey-el");
    }
    wanted.add(stop);
  }
  return [...wanted];
}

function focused() {
  const el = document.activeElement;
  if (!el || !el.hasAttribute("data-journey-el")) return [];
  const own = [el.getAttribute("data-journey-el")];
  if (el.type === "radio") own.push(`radio:${el.form ? el.form.action : ""}:${el.name}`);
  return own;
}

async function keyboard(browser) {
  const ctx = await contextFor(browser, stateFile, DESKTOP);
  const page = await ctx.newPage();
  for (const path of pages) {
    await page.goto(baseUrl + path);
    const wanted = await page.evaluate(stops, FOCUSABLE);
    const reached = new Set();
    for (let i = 0; i < wanted.length * 3 + 20; i++) {
      await page.keyboard.press("Tab");
      for (const mark of await page.evaluate(focused)) reached.add(mark);
      if (wanted.every((w) => reached.has(w))) break;
    }
    const missed = await page.evaluate(
      (left) => left.map((m) => {
        const el = document.querySelector(`[data-journey-el="${m}"]`);
        return el ? el.outerHTML.slice(0, 120) : m;
      }),
      wanted.filter((w) => !reached.has(w)),
    );
    check("keyboard", path, missed.length === 0, missed.length ? `not reached by Tab: ${JSON.stringify(missed)}` : `${wanted.length} stops reached`);
  }
  await ctx.close();
}

async function firstUse(browser) {
  const ctx = await contextFor(browser, freshFile, DESKTOP);
  const page = await ctx.newPage();
  const posts = [];
  page.on("request", (r) => { if (r.method() !== "GET") posts.push(r.url()); });
  await page.goto(baseUrl + "/chat");
  const examples = page.locator("[data-as-example]");
  const n = await examples.count();
  check("first-use", "/chat", n >= 3 && n <= MAX_EXAMPLES, `${n} example sentences`);
  const text = await examples.nth(1).getAttribute("data-as-example");
  await examples.nth(1).click();
  await page.waitForTimeout(500);
  const value = await page.inputValue("#as-text");
  check("first-use", "/chat", value === text, `field holds: ${value}`);
  check("first-use", "/chat", posts.length === 0, posts.length ? `sent: ${posts}` : "nothing sent");
  await ctx.close();
}

async function live(browser) {
  const ctx = await contextFor(browser, stateFile, DESKTOP);
  const page = await ctx.newPage();
  let loads = 0;
  page.on("load", () => { loads += 1; });
  await page.goto(baseUrl + "/chat");
  // Not waiting for an answer: the window's own asking is at its long interval (20 s),
  // so only the live delivery can bring the line within the time below.
  const every = await page.getAttribute("#lines", "data-as-every");
  check("live", "/chat", every === "20", `the window asks every ${every} s by itself`);
  // The stream is open once the browser asked for it.
  await page.waitForTimeout(1500);
  writeFileSync(trigger, "due\n");
  const started = Date.now();
  await page.waitForSelector(`text=${LIVE_TEXT}`, { timeout: 10000 }).then(
    () => check("live", "/chat", loads === 1, `shown after ${Date.now() - started} ms, page loads ${loads}`),
    () => check("live", "/chat", false, `not shown within 10 s (trigger taken: ${!existsSync(trigger)})`),
  );
  await ctx.close();
}

// The window learns of its own message over the stream and asks for the lines with the
// mark it had before; that answer has no card. Both answers are held here so that it
// always arrives after the one of the message, as it does in an installation.
async function card(browser) {
  const ctx = await contextFor(browser, stateFile, DESKTOP);
  const page = await ctx.newPage();
  await page.goto(baseUrl + "/chat");
  await page.waitForTimeout(1500);
  const limit = (ms) => new Promise((done) => setTimeout(() => done(false), ms));
  let asked, answered;
  const polled = new Promise((done) => { asked = done; });
  const shown = new Promise((done) => { answered = done; });
  await page.route((url) => url.pathname === "/chat/lines", async (route) => {
    const response = await route.fetch();
    asked(true);
    await shown;
    await route.fulfill({ response });
  });
  let order = false;
  await page.route((url) => url.pathname === "/chat", async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    const response = await route.fetch();
    order = await Promise.race([polled, limit(10000)]);
    await route.fulfill({ response });
  });
  const redrawn = page.waitForResponse((r) => r.url().includes("/chat/lines"), { timeout: 15000 });
  await page.fill("#as-text", "Remind me tomorrow at 9 to call the office.");
  await page.press("#as-text", "Enter");
  const form = page.locator("#as-cards form[action='/chat/reminders']");
  const opened = await form.waitFor({ timeout: 15000 }).then(() => true, () => false);
  answered();
  const late = await redrawn.then((r) => r.status(), () => 0);
  await page.waitForTimeout(500);
  check("card", "/chat", opened && order && late === 200, `card shown ${opened}, lines asked for before the card ${order}, answered after it ${late}`);
  const values = (await form.count()) ? await form.evaluate((f) => [f.text.value, f.date.value, f.time.value]) : [];
  check("card", "/chat", values[0] === "call the office" && values[1] && values[2] === "09:00", `after the redraw: ${JSON.stringify(values)}`);
  await page.unrouteAll({ behavior: "wait" });
  if (!values.length) { await ctx.close(); return; }
  // Another line arrives: the card and what was typed into it stay.
  await form.locator("[name=text]").fill("call Ben");
  const before = await page.locator("#lines", { hasText: LIVE_TEXT }).locator(`text=${LIVE_TEXT}`).count();
  writeFileSync(trigger, "due\n");
  const came = await page.waitForFunction(
    ([text, n]) => document.getElementById("lines").textContent.split(text).length - 1 > n, [LIVE_TEXT, before], { timeout: 10000 },
  ).then(() => true, () => false);
  const kept = (await form.count()) ? await form.locator("[name=text]").inputValue() : null;
  check("card", "/chat", came && kept === "call Ben", `a delivery arrived ${came}, the card holds: ${kept}`);
  // Saved in this tab: gone here and in a second tab that shows a card.
  const second = await ctx.newPage();
  await second.goto(baseUrl + "/chat?card=reminder");
  await second.waitForTimeout(1500);
  const open = await second.locator("#as-cards form").count();
  await form.locator("button[type=submit]").click();
  await page.waitForLoadState("load");
  const gone = await second.waitForFunction(() => !document.querySelector("#as-cards form"), null, { timeout: 10000 }).then(() => true, () => false);
  check("card", "/chat", (await page.locator("#as-cards form").count()) === 0, "saved: no card left in this tab");
  check("card", "/chat?card=reminder", open === 1 && gone, `second tab: card before ${open}, gone after saving ${gone}`);
  await ctx.close();
}

const browser = await chromium.launch({ args: ["--lang=de-DE"] });
try {
  // Live first: the phone journey sends a message, and an awaited answer makes the window ask often.
  await live(browser);
  await card(browser);
  await phone(browser);
  await keyboard(browser);
  await firstUse(browser);
} finally {
  await browser.close();
}
const failed = results.filter((r) => !r.ok);
writeFileSync(reportFile, JSON.stringify({ format: "papaia-assist.journeys/1", status: failed.length ? "fail" : "pass", results }, null, 2));
for (const r of results) console.log(`${r.ok ? "pass" : "FAIL"} ${r.journey} ${r.page}: ${r.detail}`);
console.log(`journeys: ${results.length - failed.length} passed, ${failed.length} failed`);
process.exit(failed.length ? 1 : 0);
