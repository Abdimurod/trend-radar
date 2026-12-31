#!/usr/bin/env node
"use strict";

const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const INDEX_PATH = path.resolve(__dirname, "..", "index.html");
const html = fs.readFileSync(INDEX_PATH, "utf8");
const scriptMatches = [...html.matchAll(/<script[^>]*>([\s\S]*?)<\/script>/g)];
assert.ok(scriptMatches.length > 0, "No <script> found in index.html");
const mainScript = scriptMatches[scriptMatches.length - 1][1];

// Syntax check first
new vm.Script(mainScript, { filename: "index.html" });

class MockClassList {
  constructor(init = []) { this._set = new Set(init); }
  add(...cls) { cls.forEach((c) => this._set.add(c)); }
  remove(...cls) { cls.forEach((c) => this._set.delete(c)); }
  toggle(c, force) {
    if (force === undefined) {
      if (this._set.has(c)) { this._set.delete(c); return false; }
      this._set.add(c); return true;
    }
    if (force) this._set.add(c); else this._set.delete(c);
    return Boolean(force);
  }
  contains(c) { return this._set.has(c); }
}

class MockEl {
  constructor(tag = "div", id = "") {
    this.tagName = tag.toUpperCase();
    this.id = id;
    this.classList = new MockClassList();
    this.dataset = {};
    this.style = {};
    this._innerHTML = "";
    this.textContent = "";
    this.value = "";
    this.disabled = false;
    this.open = false;
    this.listeners = {};
    this.children = [];
  }
  set innerHTML(val) {
    this._innerHTML = String(val ?? "");
    if (this.tagName === "TEXTAREA") this.value = this._innerHTML;
    this._parsedDetails = [];
    const re = /<details([^>]*)>[\s\S]*?<summary[^>]*>([\s\S]*?)<\/summary>/gi;
    let m;
    while ((m = re.exec(this._innerHTML)) !== null) {
      const attrs = m[1];
      const summary = m[2].replace(/<[^>]+>/g, "");
      const idM = /id="([^"]+)"/i.exec(attrs);
      const grpM = /data-baby-group="([^"]+)"/i.exec(attrs);
      const isOpen = /\bopen\b/i.test(attrs);
      const el = new MockEl("details", idM ? idM[1] : "");
      el.open = isOpen;
      el._summary = summary;
      if (grpM) el.dataset.babyGroup = grpM[1];
      this._parsedDetails.push(el);
    }
  }
  get innerHTML() { return this._innerHTML; }
  addEventListener(ev, fn) { (this.listeners[ev] = this.listeners[ev] || []).push(fn); }
  click() { (this.listeners.click || []).forEach((fn) => fn({ currentTarget: this, preventDefault() {} })); }
  setAttribute() {}
  getAttribute() { return ""; }
  appendChild(c) { this.children.push(c); return c; }
  removeChild(c) { return c; }
  closest() { return null; }
  contains() { return false; }
  querySelector(sel) {
    const babyM = /details\[data-baby-group="([^"]+)"\]/.exec(sel);
    if (babyM && this._parsedDetails) {
      return this._parsedDetails.find((d) => d.dataset.babyGroup === babyM[1]) || null;
    }
    return null;
  }
  querySelectorAll(sel) {
    if (sel === "details[open]" && this._parsedDetails) return this._parsedDetails.filter((d) => d.open);
    if (sel === "details" && this._parsedDetails) return this._parsedDetails;
    return [];
  }
}

const elements = new Map();
function getOrCreate(id, tag = "div") {
  if (!elements.has(id)) elements.set(id, new MockEl(tag, id));
  return elements.get(id);
}

[
  "updatedAt", "kpiChannels", "kpiMonetized", "kpiVideos", "kpiX5", "kpiX10", "kpiX50", "kpiMax",
  "jobStatus", "btnHunt", "btnRefresh", "btnRescanYT", "btnThemeToggle", "brandHomeTitle",
  "baselineMode", "categoryPills", "languagePills", "chCategoryPills", "chLanguagePills",
  "videoGrid", "resultsMeta", "scanLogMeta", "scanLogBody", "babyMeta", "babyGrid",
  "nnoCountsStrip", "nnoProvenanceMeta", "nnoBody", "pivotsGrid", "pivotsMetaText",
  "provenanceBadge", "tab-dashboard", "tab-videos", "tab-baby", "tab-pivots", "tab-scanlog",
  "tab-evergreen", "tab-niches", "btnMonetizedOnly", "sortSelect", "searchInput",
  "btnChSavedOnly", "savedChCount", "btnEgAlive7d", "egCatPills", "egMeta", "evergreenGrid",
  "nicheIntelGrid", "baselineList", "chGrid", "chMeta", "chSearchInput",
].forEach((id) => getOrCreate(id));

const documentMock = {
  hidden: false,
  body: new MockEl("body"),
  getElementById(id) {
    if (id === "nnoInspirationFold" || id === "nnoUnverifiedFold" || id === "nnoUnqualifiedStrongFold") {
      const nnoBody = elements.get("nnoBody");
      return (nnoBody?._parsedDetails || []).find((d) => d.id === id) || null;
    }
    return getOrCreate(id);
  },
  querySelectorAll(sel) {
    if (sel === ".tab-panel") {
      return ["tab-dashboard", "tab-videos", "tab-baby", "tab-pivots", "tab-scanlog", "tab-evergreen", "tab-niches"].map((id) => getOrCreate(id));
    }
    return [];
  },
  querySelector() { return null; },
  createElement(tag) { return new MockEl(tag); },
  addEventListener() {},
};

const apiCalls = [];
const allFetchUrls = [];
let mockResponses = {};
let delayedStage3Resolver = null;

function isoDay(offsetDays) {
  const d = new Date();
  d.setUTCDate(d.getUTCDate() + offsetDays);
  return d.toISOString().slice(0, 10);
}
const DAY_PREV = isoDay(-1);
const DAY_CURR = isoDay(0);

function makeData(ver) {
  return {
    generated_at: ver === 1 ? `${DAY_PREV}T23:30:36+05:00` : `${DAY_CURR}T17:37:45+05:00`,
    channel_count: ver === 1 ? 1185 : 1209,
    ok_channel_count: ver === 1 ? 1179 : 1204,
    monetized_channel_count: ver === 1 ? 702 : 725,
    video_count: ver === 1 ? 18841 : 20635,
    x5_count: ver === 1 ? 3126 : 3210,
    x10_count: ver === 1 ? 1875 : 1920,
    x50_count: ver === 1 ? 555 : 580,
    max_multiplier: ver === 1 ? 18884.1 : 19120.5,
    channels: [{ channel_id: `UC_${ver}`, name: `Ch ${ver}`, handle: `@ch${ver}`, category: "History", language: "English", subscriber_count: 1500, median_views: 3000, monetized: true, status: "ok" }],
    videos: [{ id: `vid0000000${ver}`, title: `Video v${ver}`, channel_id: `UC_${ver}`, channel_name: `Ch ${ver}`, category: "History", language: "English", view_count: 50000, channel_subs: 1500, median_views: 3000, multiplier: 16.6, views_per_sub: 33.3, duration: 900, age_days: 2, published_at: `${DAY_PREV}T10:00:00Z`, url: `https://youtu.be/vid0000000${ver}`, monetized: true }],
  };
}

function makeScanReport(ver, status = "OK", scanCompleted = true) {
  return {
    updated_at: ver === 1 ? `${DAY_PREV}T23:30:36` : `${DAY_CURR}T17:37:45`,
    next_scheduled_run: ver === 1 ? `${DAY_CURR} 01:28` : `${DAY_CURR} 19:28`,
    today_date: ver === 1 ? DAY_PREV : DAY_CURR,
    today_runs: ver === 1 ? 10 : 5,
    today_added_channels: ver === 1 ? 69 : 25,
    today_api_errors: 0,
    today_sync_errors: 0,
    admission_rules: ["Strict Faceless-only"],
    runs: [{
      timestamp: ver === 1 ? `${DAY_PREV}T23:28:22` : `${DAY_CURR}T17:28:22`,
      date: ver === 1 ? DAY_PREV : DAY_CURR,
      time: ver === 1 ? "23:28" : "17:28",
      added: ver === 1 ? 6 : 11,
      evaluated: ver === 1 ? 7 : 14,
      total_channels: ver === 1 ? 1185 : 1209,
      total_videos: ver === 1 ? 18841 : 20635,
      duration_sec: 540,
      api_errors: 0,
      sync_errors: 0,
      step_errors: [],
      status,
      scan_completed: scanCompleted,
    }],
  };
}

function makePivots(ver) {
  return {
    updated_at: ver === 1 ? `${DAY_PREV}T23:30:36` : `${DAY_CURR}T17:37:45`,
    emerging: { rows: [] },
    niche_explorer: { microniches: [] },
    predicted_niches: [{ niche: `Idea v${ver}`, parent_format: "Doc", why_now: "Strong", format_dna: "3D", ideas: ["ep1"], search_query: "doc" }],
  };
}

function makeStage3(ver) {
  return {
    tracks: {
      early_baby: {
        status: "active",
        active: [],
        unverified: [{ kind: "baby_channel", channel_id: `UC_B${ver}`, channel_name: `Baby v${ver}`, title: `Baby Title v${ver}`, video_id: "vid00000001", url: "https://youtu.be/vid00000001", subs: 300, view_count: 15000, video_count: 2, duration_min: 12, channel_age_days: 10, language: "English" }],
        archived: [],
      },
    },
  };
}

function makeProv(ver) {
  return { counts: { new: ver, updated: ver, previously_shown: 10, first_hit_channels: 2 } };
}

async function mockFetch(url, opts = {}) {
  const s = String(url);
  allFetchUrls.push({ method: opts.method || "GET", url: s });
  if (s.includes("/api/")) {
    apiCalls.push({ method: opts.method || "GET", url: s });
    return { ok: true, status: 202, json: async () => ({ running: false, last_exit_code: 0, message: "Stubbed API" }) };
  }
  if (s.includes("stage3_signals.json") && delayedStage3Resolver === "ARMED") {
    return new Promise((resolve) => {
      delayedStage3Resolver = (body) => resolve({ ok: true, status: 200, json: async () => body });
    });
  }
  const key = s.includes("data.json") ? "data"
    : s.includes("scan_report.json") ? "scan"
    : s.includes("predicted_niches.json") ? "pivots"
    : s.includes("stage3_signals.json") ? "stage3"
    : s.includes("signal_provenance_summary.json") ? "prov"
    : s.includes("evergreen_data.json") ? "evergreen"
    : "other";
  const resp = mockResponses[key] || { status: 404, body: {} };
  return { ok: resp.status >= 200 && resp.status < 300, status: resp.status, json: async () => resp.body };
}

mockResponses = {
  data: { status: 503, body: { error: "service unavailable" } },
  scan: { status: 200, body: makeScanReport(1) },
  pivots: { status: 200, body: makePivots(1) },
  stage3: { status: 200, body: makeStage3(1) },
  prov: { status: 200, body: makeProv(1) },
  evergreen: { status: 200, body: { videos: [] } },
};

const storage = new Map();
const sandbox = {
  console, Math, Date, JSON, Set, Map, Array, Object, Number, String, Boolean, RegExp, Promise, Error,
  encodeURIComponent, decodeURIComponent,
  setTimeout: () => 1, clearTimeout: () => {}, setInterval: () => 1, clearInterval: () => {},
  fetch: mockFetch, document: documentMock, navigator: {},
  localStorage: {
    getItem: (k) => (storage.has(k) ? storage.get(k) : null),
    setItem: (k, v) => storage.set(k, String(v)),
    removeItem: (k) => storage.delete(k),
  },
  location: { port: "8080", hostname: "127.0.0.1", hash: "#videos", origin: "http://127.0.0.1:8080" },
  history: { pushState() {} },
  confirm: () => true,
  URL: { createObjectURL: () => "", revokeObjectURL: () => {} },
  Blob: class {},
};
sandbox.window = sandbox;
sandbox.window.addEventListener = () => {};
sandbox.window.scrollTo = () => {};

vm.createContext(sandbox);
vm.runInContext(mainScript, sandbox);

const flush = () => new Promise((r) => setImmediate(r));

(async () => {
  await flush(); await flush(); await flush();

  // 1. Initial data.json 503 -> scan_report 200 (sig1) -> data.json 200 with SAME sig1 recovers
  const hBoot = sandbox.window.__npGetSnapshotHealth();
  assert.strictEqual(hBoot.data, false);
  assert.strictEqual(hBoot.complete, false);
  const sig1 = hBoot.lastKnownScanSig;
  apiCalls.length = 0;
  mockResponses.data = { status: 200, body: makeData(1) };
  assert.strictEqual(await sandbox.window.__npCheckForScanUpdate(), true);
  assert.strictEqual(getOrCreate("kpiChannels").textContent, "1179/1185");
  assert.strictEqual(apiCalls.length, 0);

  // Set active tab, filters, and open folds / Baby sub-tab / NNO filter & page
  getOrCreate("tab-videos").classList.add("active");
  getOrCreate("tab-dashboard").classList.remove("active");
  vm.runInContext('state.window = "7"; state.tier = "10"; window.__babySubTab = "confirmed"; window.__nnoFilter = "unverified"; window.__nnoPage = 1;', sandbox);
  if (documentMock.getElementById("nnoTechDetails")) {
    documentMock.getElementById("nnoTechDetails").open = true;
  }

  // 2. {} and RUNNING scan_report rejected
  mockResponses.scan = { status: 200, body: {} };
  assert.strictEqual(await sandbox.window.__npCheckForScanUpdate(), false);
  mockResponses.scan = { status: 200, body: makeScanReport(2, "RUNNING", false) };
  assert.strictEqual(await sandbox.window.__npCheckForScanUpdate(), false);
  assert.strictEqual(sandbox.window.__npGetSnapshotHealth().lastKnownScanSig, sig1);

  // 3. Provenance 500 & {} aborts atomic reload (zero partial DOM updates)
  mockResponses = {
    data: { status: 200, body: makeData(2) },
    scan: { status: 200, body: makeScanReport(2) },
    pivots: { status: 200, body: makePivots(2) },
    stage3: { status: 200, body: makeStage3(2) },
    prov: { status: 500, body: {} },
    evergreen: { status: 200, body: { videos: [] } },
  };
  assert.strictEqual(await sandbox.window.__npCheckForScanUpdate(), false);
  assert.strictEqual(getOrCreate("kpiChannels").textContent, "1179/1185");
  assert.ok(getOrCreate("babyGrid").innerHTML.includes("Baby Title v1"));
  mockResponses.prov = { status: 200, body: {} };
  assert.strictEqual(await sandbox.window.__npCheckForScanUpdate(), false);

  // 4. Provenance recovers -> atomic v2 commit + tab/filter/folds preserved
  mockResponses.prov = { status: 200, body: makeProv(2) };
  assert.strictEqual(await sandbox.window.__npCheckForScanUpdate(), true);
  assert.strictEqual(getOrCreate("kpiChannels").textContent, "1204/1209");
  assert.strictEqual(getOrCreate("tab-videos").classList.contains("active"), true);
  assert.strictEqual(vm.runInContext("state.window", sandbox), "7");
  assert.strictEqual(vm.runInContext("state.tier", sandbox), "10");
  assert.strictEqual(sandbox.window.__babySubTab, "confirmed");
  assert.strictEqual(sandbox.window.__nnoFilter, "unverified");
  assert.strictEqual(sandbox.window.__nnoPage, 1);
  if (documentMock.getElementById("nnoTechDetails")) {
    assert.strictEqual(documentMock.getElementById("nnoTechDetails").open, true);
  }

  // 5. Corrupt {} data.json on Refresh rejected
  mockResponses.data = { status: 200, body: {} };
  assert.strictEqual(await sandbox.window.__npReloadLocalSnapshots({ preserveFilters: true, source: "manual" }), false);
  assert.strictEqual(getOrCreate("kpiChannels").textContent, "1204/1209");

  // 6. Single stage3 fetch on Refresh + stale late fetch cannot overwrite newer cache
  mockResponses.data = { status: 200, body: makeData(2) };
  allFetchUrls.length = 0;
  assert.strictEqual(await sandbox.window.__npReloadLocalSnapshots({ preserveFilters: true, source: "manual" }), true);
  assert.strictEqual(allFetchUrls.filter((x) => x.url.includes("stage3_signals.json")).length, 1);

  delayedStage3Resolver = "ARMED";
  const stalePromise = vm.runInContext("loadStage3Signals()", sandbox);
  await flush();
  const resolveStaleV1 = delayedStage3Resolver;
  delayedStage3Resolver = null;
  assert.strictEqual(await sandbox.window.__npReloadLocalSnapshots({ preserveFilters: true, source: "manual" }), true);
  resolveStaleV1(makeStage3(1));
  await stalePromise;
  await flush();
  assert.ok(JSON.stringify(sandbox.window.__stage3Data).includes("Baby Title v2"));

  // 7. Non-array admission_rules rejected + apply failure rollback
  const badScan = makeScanReport(2);
  badScan.updated_at = `${DAY_CURR}T19:37:45`;
  badScan.admission_rules = "not-an-array";
  mockResponses.scan = { status: 200, body: badScan };
  const sigBefore7 = sandbox.window.__npGetSnapshotHealth().lastKnownScanSig;
  assert.strictEqual(await sandbox.window.__npCheckForScanUpdate(), false);
  assert.strictEqual(sandbox.window.__npGetSnapshotHealth().lastKnownScanSig, sigBefore7);

  const v3Data = { ...makeData(2), channel_count: 1300, ok_channel_count: 1295 };
  const v3Scan = { ...makeScanReport(2), updated_at: `${DAY_CURR}T20:00:00` };
  mockResponses = { ...mockResponses, data: { status: 200, body: v3Data }, scan: { status: 200, body: v3Scan } };
  vm.runInContext("window.__origLSR=loadScanReport; let __f1=true; loadScanReport=async(p,o)=>{if(__f1){__f1=false;return false;} return window.__origLSR(p,o);};", sandbox);
  assert.strictEqual(await sandbox.window.__npCheckForScanUpdate(), false);
  vm.runInContext("loadScanReport=window.__origLSR;", sandbox);
  assert.strictEqual(sandbox.window.__npGetSnapshotHealth().lastKnownScanSig, sigBefore7);
  assert.strictEqual(getOrCreate("kpiChannels").textContent, "1204/1209");
  assert.strictEqual(apiCalls.length, 0);

  console.log("ALL_ADVERSE_JS_TESTS_PASSED (7/7 scenarios, 0 /api/* calls)");
})().catch((err) => {
  console.error("ADVERSE_JS_TEST_FAILED:", err);
  process.exit(1);
});
