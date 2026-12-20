"use strict";

const $ = (id) => document.getElementById(id);
const all = (selector) => Array.from(document.querySelectorAll(selector));
const icon = (name) => '<svg aria-hidden="true"><use href="/static/icons.svg#' + name + '"></use></svg>';
const pad = (n, k = 3) => String(n).padStart(k, "0");
const nice = (s) =>
  String(s)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
const routes = {
  keep_original: ["keep", "Keep original"],
  neighbor_copy: ["donor", "Neighbor copy"],
  smear_preserve: ["keep", "Smear protected"],
  ai_repaint: ["redraw", "Redraw"],
};
const methods = { cv_polish: "CV", donor: "DONOR", detail: "DONOR", redraw: "REDRAW" };
const badgeFor = (n) => methods[data.methods[n]] || "";
let data,
  frame = 1,
  group,
  view = "split",
  mode = "character",
  filter = "all",
  split = 0.5;
let speed = 1,
  playing = 0,
  onion = false,
  zoom = 1,
  playId = 0,
  requestId = 0,
  firstMask = 0;
let tool = "",
  visible = false,
  dirty = false,
  drawing = null,
  box = null,
  undo = [],
  alertTimer;
let images = new Map(),
  cards = new Map(),
  runs = [],
  lastFrame = null,
  maskReady = false;
const ctx = $("image").getContext("2d", { alpha: false }),
  over = $("overlay").getContext("2d");
const matte = document.createElement("canvas"),
  ink = matte.getContext("2d", { willReadFrequently: true });
const tint = document.createElement("canvas"),
  tintCtx = tint.getContext("2d");
const progress = $("playhead").parentElement;
function press(el, value) {
  el.setAttribute("aria-pressed", String(value));
}
function note(text) {
  $("status").textContent = text;
}
function toast(text) {
  clearTimeout(alertTimer);
  $("toast").textContent = text;
  $("toast").hidden = false;
  alertTimer = setTimeout(() => ($("toast").hidden = true), 4800);
}
function fail(e) {
  if ($("dialog").open) $("dialog").close();
  toast(e.message || String(e));
}
window.addEventListener("unhandledrejection", (e) => {
  e.preventDefault();
  fail(e.reason);
});
async function api(path, payload, blob = false) {
  const options = {};
  if (payload !== undefined) {
    const raw = payload instanceof Blob;
    options.method = "POST";
    options.headers = {
      "X-Sakuga-Session": data.session,
      "Content-Type": raw ? payload.type || "application/octet-stream" : "application/json",
    };
    options.body = raw ? payload : JSON.stringify(payload);
  }
  const r = await fetch("/api/" + path, options);
  if (!r.ok) {
    let msg;
    try {
      msg = (await r.json()).detail;
    } catch {
      msg = r.statusText;
    }
    throw Error(typeof msg === "string" ? msg : "Check the current exposure and try again.");
  }
  return blob ? r.blob() : r.json();
}
async function busy(text, fn) {
  if (!$("busy").hidden) return;
  if ($("dialog").open) $("dialog").close();
  stop();
  $("busy").querySelector("span").textContent = text;
  $("busy").hidden = false;
  try {
    await fn();
  } catch (e) {
    fail(e);
  } finally {
    $("busy").hidden = true;
  }
}
function show(title, content) {
  stop();
  $("dialogTitle").textContent = title;
  $("dialogBody").innerHTML = content;
  if (!$("dialog").open) $("dialog").showModal();
}
$("close").onclick = () => $("dialog").close();
$("dialog").onclick = (e) => {
  if (e.target === $("dialog")) $("dialog").close();
};
function applyState(next, initial = false) {
  data = next;
  $("filename").textContent = data.source;
  $("specs").textContent =
    data.width + " × " + data.height + "  /  " + Number(data.fps.toFixed(3)) + " FPS";
  $("project").textContent = data.project;
  $("filename").title = data.source;
  $("revision").textContent = data.patches.length ? data.draft : "Source";
  $("revision").title = data.patches.length ? "Current draft: " + data.draft : "No draft yet";
  document.title = data.source + " · Sakuga Repair";
  $("playhead").max = data.count;
  $("pickName").textContent = data.sam ? "SAM 2" : "Pick";
  document.querySelector('[data-tool="pick"]').title = data.sam
    ? "Select with SAM 2 Tiny"
    : "Select connected color (no model)";
  if (initial) {
    for (const c of [$("image"), $("overlay"), matte, tint]) {
      c.width = data.width;
      c.height = data.height;
    }
    frame = data.patches[0] || data.candidates[0] || 1;
    mode = data.mode;
    firstMask = 0;
    dirty = false;
    tool = "";
    visible = false;
    box = null;
    filter = "all";
    view = "split";
    $("postLabel").innerHTML = "<b>B</b>After";
    split = 0.5;
    zoom = 1;
    onion = false;
    lastFrame = null;
    press($("onion"), false);
    $("fit").querySelector("span").textContent = "Fit";
    note(data.sample ? "Sample project" : "Scan complete");
  }
  runs = Array(data.count + 1);
  data.exposures.forEach((g, i) => {
    g.index = i;
    for (let n = g.first; n <= g.last; n++) runs[n] = g;
  });
  const audit = data.verified;
  $("audit").classList.toggle("confirmed", !!audit);
  $("audit").querySelector("span").textContent = audit
    ? audit.unchanged_frames + " / " + audit.frames + " frames byte-identical"
    : "Not yet verified";
  $("audit").title = audit ? "View lossless master audit" : "Build and export a lossless MOV to verify";
  images.clear();
  group = runs[frame];
  setMode(mode);
  setVisible(visible);
  selectTool("");
  sizeStrip();
  timeline();
  ruler();
  fit();
  seek(frame, true);
}
function fit() {
  if (!data) return;
  const w = $("stage").clientWidth,
    h = $("stage").clientHeight;
  const factor = Math.min(w / data.width, h / data.height);
  $("picture").style.width = Math.round(data.width * factor) + "px";
  $("picture").style.height = Math.round(data.height * factor) + "px";
}
new ResizeObserver(fit).observe($("stage"));
function picture(n, after = false, exact = false) {
  const edited = after && data.patches.includes(n);
  const key = [n, edited, exact && !edited].join("-");
  if (images.has(key)) return images.get(key);
  const img = new Image();
  img.decoding = "async";
  const task = new Promise((resolve, reject) => {
    img.onload = () => resolve(img);
    img.onerror = () => reject(Error("Frame " + n + " unavailable."));
  });
  img.src =
    "/api/frame/" + n + "?after=" + edited + "&exact=" + exact + "&v=" + data.session + "-" + data.draft;
  images.set(key, task);
  const limit = Math.min(56, Math.max(10, Math.floor(80000000 / (data.width * data.height))));
  if (images.size > limit) images.delete(images.keys().next().value);
  return task;
}
// Diff at native resolution before zoom. Only lossless RGB sources are eligible.
const difference = document.createElement("canvas");
const diffCtx = difference.getContext("2d", { willReadFrequently: true });
function highlight(a, b) {
  const { width, height } = data;
  if (difference.width !== width || difference.height !== height) {
    difference.width = width;
    difference.height = height;
  }
  diffCtx.drawImage(a, 0, 0);
  const result = diffCtx.getImageData(0, 0, width, height);
  const rgb = result.data;
  diffCtx.drawImage(b, 0, 0);
  const patch = diffCtx.getImageData(0, 0, width, height).data;
  let count = 0;
  for (let i = 0; i < rgb.length; i += 4) {
    if (rgb[i] !== patch[i] || rgb[i+1] !== patch[i+1] || rgb[i+2] !== patch[i+2]) {
      rgb[i] = 240;
      rgb[i+1] = 90;
      rgb[i+2] = 36;
      count++;
    } else {
      const gray = (rgb[i] + 2 * rgb[i+1] + rgb[i+2]) >> 3;
      rgb[i] = rgb[i+1] = rgb[i+2] = gray;
    }
  }
  diffCtx.putImageData(result, 0, 0);
  return count;
}
function paint() {
  if (!lastFrame || lastFrame.n !== frame) return;
  const { a, b, ghost } = lastFrame,
    w = data.width,
    h = data.height;
  const draw = (im) => ctx.drawImage(im, ((1 - zoom) * w) / 2, ((1 - zoom) * h) / 2, w * zoom, h * zoom);
  ctx.clearRect(0, 0, w, h);
  if (view === "diff") {
    if (!lastFrame.exact) return;
    lastFrame.changed ??= highlight(a, b);
    draw(difference);
    $("postLabel").textContent = "Δ " + lastFrame.changed.toLocaleString("en-US") + " px";
  } else {
    draw(view === "after" ? b : a);
  }
  if (view === "split") {
    const x = Math.round(w * split);
    ctx.save();
    ctx.beginPath();
    ctx.rect(x, 0, w - x, h);
    ctx.clip();
    draw(b);
    ctx.restore();
  }
  if (onion && ghost && view !== "diff") {
    ctx.save();
    ctx.globalAlpha = 0.32;
    draw(ghost);
    ctx.restore();
  }
  $("image").dataset.frame = frame;
  scope();
}
async function render() {
  const ticket = ++requestId,
    n = frame,
    exact = !playing || view === "diff";
  const prior = data.exposures[group.index - 1]?.first;
  const [a, b, ghost] = await Promise.all([
    picture(n, false, exact),
    picture(n, true, exact),
    onion && prior ? picture(prior, true, exact) : null,
  ]);
  if (ticket !== requestId) return;
  lastFrame = { a, b, ghost, n, exact };
  paint();
  if (playing)
    for (let i = 1; i <= 4; i++) {
      const ahead = frame + i * playing;
      if (ahead < 1 || ahead > data.count) break;
      picture(ahead, false, exact).catch(() => {});
      if (data.patches.includes(ahead)) picture(ahead, true).catch(() => {});
    }
}
function changeSplit(value) {
  split = Math.max(0, Math.min(1, value));
  $("wipe").style.left = split * 100 + "%";
  $("wipe").setAttribute("aria-valuenow", Math.round(split * 100));
  $("preLabel").hidden = view === "diff" || view === "after" || (view === "split" && split < 0.2);
  $("postLabel").hidden = view === "before" || (view === "split" && split > 0.8);
  paint();
}
function setView(next) {
  const wasDiff = view === "diff";
  view = next;
  if (wasDiff && view !== "diff") $("postLabel").innerHTML = "<b>B</b>After";
  if (view === "diff") {
    setVisible(false);
    onion = false;
    press($("onion"), false);
    if (!wasDiff) render();
  }
  all("[data-view]").forEach((el) => press(el, el.dataset.view === next));
  $("wipe").hidden = view !== "split" || !!tool;
  changeSplit(split);
}
all("[data-view]").forEach(
  (el) =>
    (el.onclick = () => {
      selectTool("");
      setView(el.dataset.view);
    }),
);
const wipe = (e) => {
  const rect = $("picture").getBoundingClientRect();
  changeSplit((e.clientX - rect.left) / rect.width);
};
$("wipe").onpointerdown = (e) => {
  $("wipe").setPointerCapture(e.pointerId);
  wipe(e);
};
$("wipe").onpointermove = (e) => {
  if ($("wipe").hasPointerCapture(e.pointerId)) wipe(e);
};
$("wipe").onkeydown = (e) => {
  if (["ArrowLeft", "ArrowRight"].includes(e.key)) {
    e.preventDefault();
    e.stopPropagation();
    changeSplit(split + (e.key === "ArrowLeft" ? -0.05 : 0.05));
  }
};
$("onion").onclick = () => {
  if (view === "diff") setView("after");
  onion = !onion;
  press($("onion"), onion);
  render();
};
$("fit").onclick = () => {
  zoom = zoom === 1 ? 2 : 1;
  $("fit").querySelector("span").textContent = zoom === 1 ? "Fit" : "2×";
  paint();
  overlay();
};
$("full").onclick = () =>
  document.fullscreenElement ? document.exitFullscreen() : $("monitor").requestFullscreen();
// Readouts use the displayed media and the existing scan. Keep monitor overlays out of the signal.
const digits = {
  F: [31, 16, 16, 30, 16, 16, 16],
  0: [14, 17, 19, 21, 25, 17, 14],
  1: [4, 12, 4, 4, 4, 4, 14],
  2: [14, 17, 1, 2, 4, 8, 31],
  3: [30, 1, 1, 14, 1, 1, 30],
  4: [2, 6, 10, 18, 31, 2, 2],
  5: [31, 16, 16, 30, 1, 1, 30],
  6: [14, 16, 16, 30, 17, 17, 14],
  7: [31, 1, 2, 4, 8, 8, 8],
  8: [14, 17, 17, 14, 17, 17, 14],
  9: [14, 17, 17, 15, 1, 1, 14],
};
function counter(value) {
  const el = $("matrix");
  const text = "F" + pad(value);
  const width = (text.length * 6 - 1) * 12 + 5;
  if (el.width !== width) {
    el.width = width;
    el.height = 84;
  }
  el.setAttribute("aria-label", "Frame " + value + " of " + data.count);
  const c = el.getContext("2d");
  c.clearRect(0, 0, width, el.height);
  for (let i = 0; i < text.length; i++) {
    digits[text[i]].forEach((row, y) => {
      for (let x = 0; x < 5; x++) {
        c.fillStyle = row & (16 >> x) ? "#f1f1ea" : "#202023";
        c.beginPath();
        c.arc(6 + (i * 6 + x) * 12 + (i ? 5 : 0), y * 12 + 6, 4.7, 0, Math.PI * 2);
        c.fill();
      }
    });
  }
}
const sample = document.createElement("canvas");
sample.width = 160;
sample.height = 90;
const probe = sample.getContext("2d", { willReadFrequently: true });
const density = new Uint16Array(sample.width * 64);
const sampled = new WeakMap();
function scope() {
  if (!lastFrame || !$("waveform").clientWidth) return;
  const dual = $("waveformA").clientWidth > 0;
  const before = !dual && (view === "before" || (view === "split" && split === 1));
  $("scopeSource").textContent = (before ? "A" : "B") + " / Luma";
  if (dual) drawScope($("waveformA"), lastFrame.a);
  drawScope($("waveform"), before ? lastFrame.a : lastFrame.b);
}
function drawScope(el, im) {
  if (im === sampled.get(el)) return;
  sampled.set(el, im);
  const w = sample.width,
    h = sample.height;
  probe.drawImage(im, 0, 0, w, h);
  const rgb = probe.getImageData(0, 0, w, h).data;
  density.fill(0);
  for (let i = 0; i < w * h; i++) {
    const k = i * 4;
    // 8-bit Rec. 709 luma approximation, binned into 64 levels.
    const y = (54 * rgb[k] + 183 * rgb[k + 1] + 19 * rgb[k + 2]) >> 10;
    density[(63 - y) * w + (i % w)]++;
  }
  const c = el.getContext("2d");
  c.clearRect(0, 0, el.width, el.height);
  c.fillStyle = "#4f5051";
  for (let x = 0; x <= w; x += 2) {
    for (let y = 0; y <= 64; y += 2) {
      if (!(x % 20) || !(y % 16)) c.fillRect(x * 3, y * 3, 1.6, 1.6);
    }
  }
  c.fillStyle = "#edeee8";
  for (let j = 0; j < density.length; j++) {
    if (!density[j]) continue;
    c.globalAlpha = Math.min(1, 0.28 + density[j] * 0.13);
    c.fillRect((j % w) * 3, Math.floor(j / w) * 3, 2.35, 2.4);
  }
  c.globalAlpha = 1;
}
function ruler() {
  if (!data) return;
  const el = $("ruler"),
    w = el.clientWidth,
    h = el.clientHeight;
  if (!(w && h)) return;
  const ratio = window.devicePixelRatio || 1;
  el.width = Math.round(w * ratio);
  el.height = Math.round(h * ratio);
  const c = el.getContext("2d");
  c.scale(ratio, ratio);
  const pitch = (w - 1) / Math.max(data.count - 1, 1);
  const step = Math.max(1, Math.ceil(4 / pitch));
  const position = (n) => Math.round((n - 1) * pitch);
  for (let n = 1; n <= data.count; n += step) {
    const major = (n - 1) % (step * 5) === 0;
    c.fillStyle = major ? "#a2a2a0" : "#606063";
    c.fillRect(position(n), h - (major ? 10 : 5), 1, major ? 10 : 5);
  }
  c.fillStyle = "#e2e2dc";
  for (const n of data.barriers) c.fillRect(position(n), 0, 1, h);
  for (const n of data.patches) {
    const cv = badgeFor(n) === "CV";
    c.fillStyle = cv ? "#eeeee9" : "#f05a24";
    c.fillRect(Math.max(0, position(n) - 1), 0, 2, cv ? 6 : 10);
  }
}
new ResizeObserver(() => {
  scope();
  ruler();
}).observe($("monitor"));
document.addEventListener("fullscreenchange", () => {
  const full = document.fullscreenElement === $("monitor");
  if (full) $("monitor").prepend($("viewbar"));
  else $("top").insertBefore($("viewbar"), $("actions"));
  $("full").setAttribute("aria-label", full ? "Exit fullscreen" : "Fullscreen");
  fit();
});

function timeline() {
  $("holdCount").textContent = data.exposures.length;
  $("patched").textContent = data.patches.length;
  $("flags").textContent = data.candidates.length;
  $("reviewed").textContent = data.exposures.filter((g) => g.decision).length;
  all("[data-filter]").forEach((el) => press(el, el.dataset.filter === filter));
  const strip = $("strip"),
    prev = strip.scrollLeft;
  strip.replaceChildren();
  cards.clear();
  const singles = filter === "patched";
  const entries = singles ? data.patches.map(n => ({...runs[n], first: n, last: n})) : data.exposures;
  for (const g of entries) {
    if ((filter === "flagged" && !g.candidate) || (filter === "reviewed" && !g.decision)) continue;
    const card = document.createElement("button");
    const range = "F" + pad(g.first) + (g.last === g.first ? "" : "–" + pad(g.last));
    let target;
    for (let n = g.first; n <= g.last; n++) {
      if (data.methods[n]) {
        target = n;
        break;
      }
    }
    const badge = target ? badgeFor(target) : "";
    card.className = "card";
    card.dataset.first = g.first;
    card.title = range + " • " + routes[g.effective][1] + (badge ? " • " + badge + " F" + pad(target) : "");
    card.setAttribute("aria-label", card.title);
    card.innerHTML =
      '<img loading="lazy" alt="" src="/api/frame/' +
      (target || g.first) +
      "?thumb=true&v=" +
      data.session +
      '">' +
      (badge ? '<b class="badge' + (badge === "CV" ? " cv" : "") + '">' + badge + "</b>" : "") +
      '<span class="frames">' +
      range +
      '<span class="push"></span>' +
      (g.decision
        ? icon("check")
        : g.candidate
          ? '<span class="flag">' + icon("flag") + "</span>"
          : "") +
      '<span class="length">×' +
      (g.last - g.first + 1) +
      "</span></span>";
    card.onclick = () => {
      stop();
      seek(target || g.first);
    };
    cards.set(g.first, card);
    strip.append(card);
  }
  if (!cards.size)
    strip.innerHTML =
      '<span class="empty">' +
      (singles ? "No patched frames." : filter === "reviewed" ? "No decisions yet. Tag an exposure with 1–4." : "No flagged exposures.") +
      "</span>";
  strip.scrollLeft = prev;
  markCard();
}
function markCard() {
  if (!group) return;
  all(".card[aria-current=true]").forEach((el) => el.removeAttribute("aria-current"));
  const card = cards.get(filter === "patched" ? frame : group.first);
  if (!card) return;
  card.setAttribute("aria-current", "true");
  const rect = card.getBoundingClientRect(),
    parent = $("strip").getBoundingClientRect();
  if (rect.width && (rect.right > parent.right + 1 || rect.left < parent.left - 1)) {
    const index = Math.floor(parent.width / (rect.width * 3));
    $("strip").scrollLeft += rect.left - parent.left - index * rect.width;
  }
}
// Use pixel widths so temporary viewport changes never reset the horizontal scroll range.
function sizeStrip() {
  const strip = $("strip");
  const w = strip.clientWidth;
  if (!w || !data) return;
  const oldCell = parseFloat(strip.style.getPropertyValue("--cell"));
  const min = 105 + Math.max(0, String(data.count).length - 3) * 15;
  const ideal = Math.max(
    min,
    (parseFloat(getComputedStyle(strip).getPropertyValue("--thumb")) * 16) / 9,
  );
  const slots = Math.max(1, Math.min(Math.floor(w / min), Math.round(w / ideal)));
  const cell = w / slots;
  if (oldCell === cell) return;
  const firstVisible = oldCell ? Math.round(strip.scrollLeft / oldCell) : 0;
  strip.style.setProperty("--cell", cell + "px");
  document.documentElement.style.setProperty("--thumb-fit", Math.round(((cell - 1) * 9) / 16) + "px");
  strip.scrollLeft = firstVisible * cell;
}
window.addEventListener("resize", () => {
  sizeStrip();
  markCard();
});
all("[data-filter]").forEach(
  (b) =>
    (b.onclick = () => {
      filter = b.dataset.filter;
      timeline();
    }),
);
$("strip").addEventListener(
  "wheel",
  (e) => {
    if (e.deltaY && !e.deltaX && $("strip").scrollWidth > $("strip").clientWidth) {
      e.preventDefault();
      $("strip").scrollLeft += e.deltaY;
    }
  },
  { passive: false },
);
function scrollStrip(direction) {
  const strip = $("strip");
  const tile = strip.querySelector(".card");
  if (!tile) return;
  const span = tile.getBoundingClientRect().width;
  const next = Math.round(strip.scrollLeft / span) + direction * 4;
  strip.scrollTo({ left: next * span, behavior: "smooth" });
}
$("stripLeft").onclick = () => scrollStrip(-1);
$("stripRight").onclick = () => scrollStrip(1);
function inspector() {
  const d = group.decision,
    route = group.effective;
  $("range").textContent = "F" + pad(group.first) + " – " + pad(group.last);
  $("held").textContent = group.last - group.first + 1 + " fr hold";
  $("exposureNo").textContent = pad(group.index + 1, 2) + " / " + pad(data.exposures.length, 2);
  $("flow").textContent = Number.isFinite(group.flow) ? group.flow.toFixed(2) : "—";
  $("softness").textContent = Number.isFinite(group.score) ? (100 * (group.softness ?? group.score)).toFixed(1) + "%" : "—";
  $("suggestion").textContent =
    (d ? "Saved · " : "Scan · ") +
    (d && ["unsure", "occlusion"].includes(d.label) ? d.label : routes[route][1]);
  $("suggestion").title = d?.reason || group.reason;
  if (group.structure) $("suggestion").title += " · Structure " + (group.structure * 100).toFixed(1) + "%";
  all("[data-route]").forEach((el) =>
    press(el, el.dataset.route === route && (!d || !["unsure", "occlusion"].includes(d.label))),
  );
  $("verdict").value = d?.label || "";
  $("reason").value = d?.reason || "";
  $("reason").title = d?.reason || "Optional note before tagging";
}
function seek(requested, force = false) {
  const n = Math.round(Math.min(data.count, Math.max(1, requested)));
  const changed = runs[n] !== group;
  if (changed && dirty) {
    stop();
    $("playhead").value = frame;
    toast("Save the mask or undo changes before leaving this drawing.");
    return;
  }
  frame = n;
  group = runs[n];
  $("playhead").value = n;
  progress.style.setProperty("--progress", (n - 1) / Math.max(1, data.count - 1));
  const fps = Math.round(data.fps),
    f = n - 1,
    sec = Math.floor(f / fps);
  $("time").textContent = [Math.floor(sec / 3600), Math.floor(sec / 60) % 60, sec % 60, f % fps]
    .map((x) => pad(x, 2))
    .join(":");
  $("frameCount").textContent = "F" + pad(n) + " / " + pad(data.count);
  counter(n);
  const patched = data.patches.includes(n);
  $("patchInfo").textContent = patched ? badgeFor(n) || "Draft" : "Original";
  $("patchInfo").classList.toggle("patched", patched);
  $("patchInfo").classList.toggle("cv", badgeFor(n) === "CV");
  if (!changed && !force && filter === "patched") markCard();
  if (changed || force) {
    inspector();
    markCard();
    box = group.decision?.boxes?.[0] || null;
    if (!dirty) loadMask(group.first);
  }
  render();
}
function stop() {
  if (!playing) return;
  playing = 0;
  playId++;
  $("play").innerHTML = icon("play");
  $("play").setAttribute("aria-label", "Play");
  if (!maskReady) loadMask(group.first);
  render();
}
function play(direction = 1) {
  stop();
  if (dirty) {
    toast("Save or undo the mask before playback.");
    return;
  }
  selectTool("");
  if ((frame === data.count && direction > 0) || (frame === 1 && direction < 0))
    seek(direction > 0 ? 1 : data.count);
  playing = direction;
  $("play").innerHTML = icon("pause");
  $("play").setAttribute("aria-label", "Pause");
  const id = ++playId,
    start = performance.now(),
    times = data.times,
    at = times[frame - 1];
  const tick = (now) => {
    if (!playing || id !== playId) return;
    const pos = at + ((now - start) * speed * direction) / 1000;
    let n = frame;
    if (direction === 1) {
      while (n < data.count && times[n] <= pos) n++;
    } else {
      while (n > 1 && times[n - 2] >= pos) n--;
    }
    if (n !== frame) seek(n);
    if ((direction === 1 && n === data.count) || (direction === -1 && n === 1)) {
      stop();
      return;
    }
    requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
}
$("playhead").oninput = (e) => {
  stop();
  seek(+e.target.value);
};
$("play").onclick = () => (playing ? stop() : play());
$("prev").onclick = () => {
  stop();
  seek(frame - 1);
};
$("next").onclick = () => {
  stop();
  seek(frame + 1);
};
$("prevHold").onclick = () => {
  stop();
  seek(data.exposures[group.index - 1]?.first || 1);
};
$("nextHold").onclick = () => {
  stop();
  seek(data.exposures[group.index + 1]?.first || group.first);
};
all("[data-speed]").forEach(
  (el) =>
    (el.onclick = () => {
      speed = Number(el.dataset.speed);
      all("[data-speed]").forEach((b) => press(b, b === el));
      if (playing) play(playing);
    }),
);

// Foreground alpha stays in native source coordinates, independent of display zoom.
let maskTicket = 0,
  saved = null;
function markDirty(value) {
  dirty = value;
  $("saveMask").classList.toggle("unsaved", dirty);
  $("saveMask").textContent = dirty ? "Save mask *" : "Save mask";
  $("undo").disabled = !undo.length;
}
function remember() {
  const max = Math.max(1, Math.min(14, Math.floor(48000000 / (data.width * data.height))));
  if (undo.length >= max) undo.shift();
  undo.push(ink.getImageData(0, 0, data.width, data.height));
}
async function loadMask(first) {
  const ticket = ++maskTicket;
  firstMask = first;
  maskReady = false;
  undo = [];
  markDirty(false);
  ink.clearRect(0, 0, data.width, data.height);
  overlay();
  $("coverage").textContent = "—";
  $("saveMask").disabled = true;
  if (playing && !visible) return;
  const bitmap = await createImageBitmap(await api("mask/" + first, undefined, true));
  if (ticket !== maskTicket) {
    bitmap.close();
    return;
  }
  ink.drawImage(bitmap, 0, 0);
  bitmap.close();
  saved = ink.getImageData(0, 0, data.width, data.height);
  maskReady = true;
  $("saveMask").disabled = false;
  coverage();
  overlay();
}
function coverage() {
  const pixels = ink.getImageData(0, 0, data.width, data.height).data;
  let count = 0;
  for (let i = 3; i < pixels.length; i += 4) count += pixels[i];
  const pct = (100 * count) / (255 * data.width * data.height);
  $("coverage").textContent = (mode === "background" ? 100 - pct : pct).toFixed(1) + "%";
}
function overlay() {
  if (!data) return;
  const w = data.width,
    h = data.height;
  over.clearRect(0, 0, w, h);
  over.save();
  over.translate(((1 - zoom) * w) / 2, ((1 - zoom) * h) / 2);
  over.scale(zoom, zoom);
  if (visible) {
    tintCtx.clearRect(0, 0, w, h);
    tintCtx.fillStyle = "#f05a24";
    tintCtx.fillRect(0, 0, w, h);
    tintCtx.globalCompositeOperation = mode === "background" ? "destination-out" : "destination-in";
    tintCtx.drawImage(matte, 0, 0);
    tintCtx.globalCompositeOperation = "source-over";
    over.globalAlpha = 0.48;
    over.drawImage(tint, 0, 0);
    over.globalAlpha = 1;
  }
  if (tool === "box" && box) {
    over.strokeStyle = "#fff";
    over.lineWidth = 3 / zoom;
    over.strokeRect(...box);
    over.strokeStyle = "#0f0e12";
    over.lineWidth = 1.6 / zoom;
    over.setLineDash([7, 5]);
    over.strokeRect(...box);
  }
  over.restore();
}
function setMode(value) {
  mode = value;
  all("[data-mode]").forEach((el) => press(el, el.dataset.mode === mode));
  if (maskReady) coverage();
  overlay();
}
function setVisible(value) {
  if (value && view === "diff") setView("after");
  visible = value;
  press($("visible"), visible);
  overlay();
}
function selectTool(value) {
  tool = value;
  all("[data-tool]").forEach((b) => press(b, b.dataset.tool === tool));
  $("overlay").classList.toggle("painting", !!tool);
  $("overlay").classList.toggle("drawing", ["brush", "erase"].includes(tool));
  $("tip").hidden = true;
  if (tool) {
    if (view === "diff") setView("after");
    stop();
    setVisible(tool !== "box");
  }
  setView(view);
  overlay();
}
all("[data-mode]").forEach(
  (b) =>
    (b.onclick = () => {
      setMode(b.dataset.mode);
      setVisible(true);
      note(
        mode === "both"
          ? "Held character + per-frame backgrounds"
          : mode === "background"
            ? "Inverted foreground mask"
            : "Foreground mask",
      );
    }),
);
all("[data-tool]").forEach(
  (b) =>
    (b.onclick = () => {
      selectTool(b.dataset.tool === tool ? "" : b.dataset.tool);
      if (tool === "box") note("Drag a rectangle around the damaged feature.");
      else if (tool)
        note(
          "Edit foreground alpha · " + (mode === "background" ? "inverted preview" : "orange overlay"),
        );
    }),
);
$("visible").onclick = () => {
  if (visible) selectTool("");
  setVisible(!visible);
};
$("size").oninput = () => ($("pixels").value = $("size").value + " px");
$("undo").onclick = () => {
  if (!undo.length) return;
  const state = undo.pop();
  ink.putImageData(state, 0, 0);
  markDirty(undo.length > 0 || !state.data.every((n, i) => n === saved.data[i]));
  setVisible(true);
  coverage();
};
$("clear").onclick = () => {
  if (!maskReady) return;
  remember();
  ink.clearRect(0, 0, data.width, data.height);
  markDirty(true);
  setVisible(true);
  coverage();
};
function where(e) {
  const rect = $("overlay").getBoundingClientRect();
  const cx = e.clientX - rect.left,
    cy = e.clientY - rect.top;
  const map = (value, len, pixels) =>
    Math.max(0, Math.min(pixels - 1, Math.round(((value / len - 0.5) / zoom + 0.5) * pixels)));
  if (["brush", "erase"].includes(tool)) {
    const diameter = (+$("size").value * rect.width * zoom) / data.width;
    Object.assign($("tip").style, {
      left: cx + "px",
      top: cy + "px",
      width: diameter + "px",
      height: diameter + "px",
    });
    $("tip").hidden = false;
  }
  return [map(cx, rect.width, data.width), map(cy, rect.height, data.height)];
}
function stroke(pos) {
  if (tool === "box") {
    box = [
      Math.min(pos[0], drawing[0]),
      Math.min(pos[1], drawing[1]),
      Math.abs(pos[0] - drawing[0]),
      Math.abs(pos[1] - drawing[1]),
    ];
  } else {
    ink.save();
    ink.globalCompositeOperation = tool === "erase" ? "destination-out" : "source-over";
    ink.lineWidth = Number($("size").value);
    ink.strokeStyle = "white";
    ink.lineCap = "round";
    ink.beginPath();
    ink.moveTo(...drawing);
    ink.lineTo(pos[0] + 0.001, pos[1]);
    ink.stroke();
    ink.restore();
    drawing = pos;
    markDirty(true);
  }
  overlay();
}
$("overlay").onpointerdown = (e) => {
  if (!tool || !maskReady || e.button !== 0) return;
  const pt = where(e);
  if (tool === "pick") {
    busy(data.sam ? "Segmenting with SAM 2…" : "Selecting connected color…", async () => {
      const blob = await api("pick/" + firstMask, { x: pt[0], y: pt[1] }, true);
      const selected = await createImageBitmap(blob);
      remember();
      if (!e.shiftKey) ink.clearRect(0, 0, data.width, data.height);
      ink.drawImage(selected, 0, 0);
      selected.close();
      markDirty(true);
      coverage();
      setVisible(true);
    });
    return;
  }
  $("overlay").setPointerCapture(e.pointerId);
  drawing = pt;
  if (tool !== "box") remember();
  stroke(pt);
};
$("overlay").onpointermove = (e) => {
  const pt = where(e);
  if (drawing) stroke(pt);
};
$("overlay").onpointerleave = () => ($("tip").hidden = true);
$("overlay").onpointerup = $("overlay").onpointercancel = () => {
  drawing = null;
  coverage();
  if (tool === "box" && box) {
    if (Math.min(...box.slice(2)) < 16) {
      toast("Draw a box at least 16 × 16 source pixels.");
      box = null;
      overlay();
    } else note("Donor box · " + box.join(", ") + " px");
  }
};
async function saveMask() {
  if (!maskReady) throw Error("The mask is still loading.");
  const blob = await new Promise((resolve) => matte.toBlob(resolve, "image/png"));
  await api("mask/" + firstMask, blob);
  saved = ink.getImageData(0, 0, data.width, data.height);
  undo = [];
  markDirty(false);
  note("Mask saved · F" + pad(firstMask));
}
$("saveMask").onclick = () =>
  busy("Saving foreground mask…", async () => {
    await saveMask();
    selectTool("");
    setVisible(false);
    toast("Mask saved for this exposure.");
  });
async function decide(label, route, extraBox = null) {
  const item = group;
  const value = $("reason").value.trim();
  const reason =
    value && value !== item.decision?.reason
      ? value
      : item.decision?.label === label && item.decision?.reason
        ? item.decision.reason
        : (route ? routes[route][1] : label[0].toUpperCase() + label.slice(1)) + " · artist review";
  const payload = { first: item.first, last: item.last, label, reason };
  if (route) payload.route = route;
  if (label === "donor" && (extraBox || box)) payload.boxes = [extraBox || box];
  const record = await api("decision", payload);
  item.decision = record;
  item.effective = record.route;
  if (group === item) inspector();
  timeline();
  note("Decision saved · F" + pad(item.first));
}
all("[data-route]").forEach(
  (b) =>
    (b.onclick = () => {
      stop();
      const route = b.dataset.route;
      return decide(routes[route][0], route);
    }),
);
$("verdict").onchange = () => {
  stop();
  const v = $("verdict").value;
  if (v) decide(v);
  else inspector();
};
$("note").onclick = () => {
  const label = $("verdict").value || routes[group.effective][0];
  const route = label === "keep" && group.effective === "smear_preserve" ? "smear_preserve" : undefined;
  return decide(label, route);
};
$("reason").onkeydown = (e) => {
  if (e.key === "Enter") $("note").click();
};
async function build(kind) {
  if (dirty) await saveMask();
  if (kind === "donor") {
    if (group.decision && ["occlusion", "unsure", "keep"].includes(group.decision.label))
      throw Error("This drawing is protected. Tag it Neighbor to edit.");
    await decide("donor", "neighbor_copy", box);
  }
  const next = await api("build", { kind, first: group.first, mode });
  setVisible(false);
  setView("split");
  applyState(next);
  toast("Draft ready · " + next.patches.length + " patched frames");
  note("Review before export");
}
$("polish").onclick = () => busy("Polishing ink inside the active mask…", () => build("polish"));
$("donor").onclick = () => busy("Registering nearby drawings…", () => build("donor"));
function sheetPanel() {
  const rows = data.sheets
    .map(
      (s, i) =>
        '<div class="sheet"><span>' +
        nice(s.layer) +
        " · F" +
        pad(s.first) +
        "–" +
        pad(s.last) +
        "</span>" +
        '<a class="action" href="/api/sheet/' +
        i +
        '" download>' +
        icon("download") +
        "Input</a>" +
        '<button data-upload="' +
        i +
        '" ' +
        (s.ready ? "disabled" : "") +
        ">" +
        (s.ready ? "Ready" : "Return") +
        "</button></div>",
    )
    .join("");
  show(
    "2×2 sheet exchange",
    "<p>Pack complete drawings in <strong>" +
      mode +
      "</strong> mode. Edit each input PNG externally and return its four tiles in the same order.</p>" +
      '<div class="row"><label>From <input id="from" type="number" min="1" max="' +
      data.count +
      '" value="' +
      group.first +
      '"></label>' +
      '<label>To <input id="to" type="number" min="1" max="' +
      data.count +
      '" value="' +
      group.last +
      '"></label><button id="pack" class="primary push">Pack</button></div>' +
      (rows
        ? "<p>Current set · <strong>" +
          nice(data.exchange) +
          '</strong></p><div class="pages">' +
          rows +
          '</div><button id="applySheets" ' +
          (data.sheets.every((p) => p.ready) ? "" : "disabled") +
          ">Build draft from returns</button>"
        : "") +
      '<input id="returnFile" type="file" accept="image/png" hidden>',
  );
  $("pack").onclick = () => {
    const start = +$("from").value,
      end = +$("to").value;
    busy("Packing sheets…", async () => {
      if (dirty) await saveMask();
      const result = await api("pack", { first: start, last: end, mode });
      data.sheets = result.sheets;
      data.exchange = result.exchange;
      sheetPanel();
    });
  };
  all("[data-upload]").forEach(
    (button) =>
      (button.onclick = () => {
        const input = $("returnFile");
        input.onchange = () => {
          const file = input.files[0];
          if (!file) return;
          busy("Reading sheet…", async () => {
            data.sheets = await api("sheet/" + button.dataset.upload, file);
            sheetPanel();
          });
        };
        input.click();
      }),
  );
  if ($("applySheets"))
    $("applySheets").onclick = () => busy("Compositing returned sheets…", () => build("sheet"));
}
$("sheets").onclick = sheetPanel;
function auditPanel() {
  const v = data.verified;
  if (!v) {
    toast("Export a lossless MOV to verify the finished frames.");
    return;
  }
  show(
    "Master verification",
    "<p>Decoded 8-bit RGB · <strong>" +
      nice(v.master) +
      "</strong></p><dl>" +
      "<dt>Byte-identical frames</dt><dd>" +
      v.unchanged_frames +
      " / " +
      v.frames +
      "</dd>" +
      "<dt>Patched frames</dt><dd>" +
      Object.keys(v.changed_pixels).length +
      "</dd>" +
      "<dt>Changed outside mattes</dt><dd>" +
      v.changed_outside_mattes +
      " px</dd>" +
      "<dt>Frame timestamps</dt><dd>Passed</dd><dt>Audio</dt><dd>" +
      (v.audio_tracks ? "Passed" : "No tracks") +
      "</dd></dl>" +
      "<p>SHA-256<br><small>" +
      nice(v.sha256) +
      "</small></p>",
  );
}
$("audit").onclick = auditPanel;
function exportPanel() {
  const has = data.patches.length > 0;
  const patched = data.exposures.filter((g) => data.patches.some((n) => n >= g.first && n <= g.last));
  const inputRows = patched
    .map(
      (g) =>
        '<label><input type="checkbox" value="' +
        g.first +
        '" name="approval" ' +
        (["occlusion", "unsure", "keep"].includes(g.decision?.label) ? "" : "checked") +
        ">F" +
        pad(g.first) +
        "–" +
        pad(g.last) +
        "</label>",
    )
    .join("");
  show(
    "Export master",
    "<p>" +
      (has
        ? "<strong>" +
          data.patches.length +
          " patched frames</strong> · " +
          nice(data.draft) +
          "<br>Choose complete exposures. The lossless MOV is verified before it is saved in " +
          nice(data.project) +
          "."
        : "No draft yet. Save a mask and use CV polish, choose a donor, or pack a redraw sheet.") +
      "</p>" +
      (has
        ? '<div class="row">' +
          inputRows +
          '</div><button class="primary" id="publish">Export &amp; verify MOV</button>'
        : "") +
      (data.verified && data.download
        ? '<a class="action" download href="/api/master">' +
          icon("download") +
          "Download " +
          nice(data.verified.master) +
          "</a>"
        : ""),
  );
  if (has)
    $("publish").onclick = () => {
      const only = all('input[name="approval"]:checked').map((el) => Number(el.value));
      if (!only.length) {
        toast("Choose at least one exposure.");
        $("dialog").close();
        return;
      }
      busy("Encoding and checking RGB, PTS and audio…", async () => {
        if (dirty) throw Error("Save and apply your mask edits before export.");
        applyState(await api("export", { only }));
        note("Master verified");
        exportPanel();
      });
    };
}
$("export").onclick = exportPanel;
$("open").onclick = () => {
  stop();
  if (dirty) {
    toast("Save or undo the current mask first.");
    return;
  }
  $("file").click();
};
$("file").onchange = (e) => {
  const file = e.target.files[0];
  if (!file) return;
  e.target.value = "";
  busy("Scanning " + file.name + " locally…", async () => {
    applyState(await api("import?filename=" + encodeURIComponent(file.name), file), true);
    toast("Opened " + file.name + " in " + data.project);
  });
};
$("keys").onclick = () =>
  show(
    "Keyboard shortcuts",
    "<dl><dt>Reverse / pause / play</dt><dd>J K L</dd><dt>Play or pause</dt><dd>Space</dd><dt>Step a frame</dt><dd>← →</dd>" +
      "<dt>Step an exposure</dt><dd>Shift + ← →</dd><dt>Keep / neighbor / smear / redraw</dt><dd>1 2 3 4</dd>" +
      "<dt>Brush / erase / show mask</dt><dd>B E M</dd><dt>Undo stroke</dt><dd>Ctrl + Z</dd><dt>Leave tool</dt><dd>Esc</dd>" +
      "<dt>Onion skin / fullscreen</dt><dd>O F</dd></dl><p>Shift-click adds to a selection. Brush and erase always edit the character matte. Background inverts it during composition.</p>",
  );
document.addEventListener("keydown", (e) => {
  if (!data || $("dialog").open || !$("busy").hidden || e.altKey) return;
  if (e.target.matches("input:not([type=range]), select, textarea, [contenteditable]")) return;
  const k = e.key.toLowerCase();
  if (e.ctrlKey || e.metaKey) {
    if (k === "z") {
      e.preventDefault();
      $("undo").click();
    }
    return;
  }
  if (k === "arrowleft" || k === "arrowright") {
    e.preventDefault();
    $(k === "arrowleft" ? (e.shiftKey ? "prevHold" : "prev") : e.shiftKey ? "nextHold" : "next").click();
    return;
  }
  if (e.repeat) return;
  if (["1", "2", "3", "4"].includes(k)) {
    all("[data-route]")[Number(k) - 1].click();
    return;
  }
  if (k === "j") play(-1);
  else if (k === "k") stop();
  else if (k === "l") play();
  else if (k === " ") {
    e.preventDefault();
    $("play").click();
  } else if (k === "escape") {
    selectTool("");
    setVisible(false);
  } else if (k === "b" || k === "e") selectTool(k === "b" ? "brush" : "erase");
  else if (k === "m") $("visible").click();
  else if (k === "o") $("onion").click();
  else if (k === "f") $("full").click();
  else if (k === "?") $("keys").click();
});
api("state")
  .then((next) => applyState(next, true))
  .catch(fail);
