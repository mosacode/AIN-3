"use strict";
// Transcripts come from callers, so every value is inserted with textContent (never innerHTML).

const $ = (id) => document.getElementById(id);
const tokenBox = $("token");
try { tokenBox.value = sessionStorage.getItem("adminToken") || ""; } catch (e) { /* storage blocked */ }
tokenBox.addEventListener("change", () => {
  try { sessionStorage.setItem("adminToken", tokenBox.value); } catch (e) { /* ignore */ }
  refresh();
});

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "class") node.className = v; else node.setAttribute(k, v);
  }
  for (const c of children) node.append(c instanceof Node ? c : document.createTextNode(String(c ?? "")));
  return node;
}

async function api(path, options = {}) {
  const headers = { "Content-Type": "application/json" };
  if (tokenBox.value) headers["X-Admin-Token"] = tokenBox.value;
  const response = await fetch(path, { ...options, headers });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.detail || `Request failed (${response.status})`);
  return data;
}

function showError(error) {
  const box = $("error");
  box.textContent = error ? (error.message || String(error)) : "";
  box.hidden = !error;
}

function fill(tbody, rows, cells) {
  tbody.replaceChildren(...rows.map((r) => el("tr", {}, ...cells(r).map((c) => el("td", {}, c)))));
}

function pill(text, kind) { return el("span", { class: `pill ${kind}` }, text); }

function renderTranscript(transcript) {
  if (!transcript || !transcript.length) return el("p", { class: "muted" }, "(no call was placed)");
  return el("div", {}, ...transcript.map((t) =>
    el("div", { class: `bubble ${t.role}` }, el("small", {}, `${t.role === "agent" ? "Agent" : "Caller"} · ${t.via}`), t.text)));
}

function renderCall(c) {
  const wrote = c.write_status === "written";
  const summary = el("summary", {},
    el("strong", {}, c.number || "(missing)"),
    pill(c.status, c.status === "completed" ? "ok" : "warn"),
    pill(c.intent ? c.intent.intent : "-", ""),
    pill(wrote ? "row written" : "no row", wrote ? "ok" : "no"),
    el("span", { class: "muted small" }, `${c.started_at} · prompt ${c.prompt_version} · ${c.provider} · ${c.mode}`));
  const row = c.preference_row
    ? JSON.stringify(c.preference_row, null, 2)
    : `no row written: ${c.write_reason || "-"}`;
  return el("details", { class: "call" }, summary,
    el("h3", {}, "Transcript"), renderTranscript(c.transcript),
    el("h3", {}, "Intent (from the whole conversation)"), el("pre", {}, JSON.stringify(c.intent, null, 2)),
    el("h3", {}, "Safety gate"), el("pre", {}, JSON.stringify(c.gate_result, null, 2)),
    el("h3", {}, "Database"), el("pre", {}, row));
}

async function refresh() {
  try {
    const [state, calls, prefs] = await Promise.all([api("/api/state"), api("/api/calls"), api("/api/preferences")]);
    showError(null);
    const banner = $("banner");
    banner.hidden = state.provider === "gemini";
    banner.textContent = state.provider === "gemini" ? "" :
      "No GEMINI_API_KEY on this server: calls run on the offline rule-based stand-in, NOT Gemini. Do not use these traces as Gemini evidence.";
    $("status").replaceChildren(
      ...[["Model", state.provider === "gemini" ? `Gemini (${state.model})` : state.provider],
          ["Prompt version", `${state.prompt_version} (available: ${state.prompt_versions.join(", ")})`],
          ["Today", state.today], ["Daily job at", state.daily_call_time],
          ["Scheduler", state.scheduler_enabled ? "on" : "off"], ["Preference rows", state.preference_rows]]
        .flatMap(([k, v]) => [el("dt", {}, k), el("dd", {}, v)]));
    fill($("numbers"), state.numbers, (n) => [n.id, n.number, n.flag, n.answered_on || "", n.label || ""]);
    fill($("jobs"), state.job_runs, (j) => {
      let count = ""; try { count = JSON.parse(j.summary || "{}").called ?? ""; } catch (e) { /* ignore */ }
      return [j.day, j.started_at, j.finished_at || "running", j.mode, count];
    });
    fill($("prefs"), prefs, (p) => [p.call_id, p.number, p.prompt_version, p.intent, p.make || "", p.body_type_or_model || "", p.budget || "", p.complete ? "yes" : "no"]);
    $("calls").replaceChildren(...calls.map(renderCall));
    const select = $("call-number"), chosen = select.value;
    select.replaceChildren(el("option", { value: "" }, "(choose a number)"),
      ...state.numbers.map((n) => el("option", { value: n.number }, `${n.number} · ${n.flag}`)),
      el("option", { value: "+989111111111" }, "+989111111111 · not on the list (gate test)"));
    select.value = chosen;
  } catch (error) { showError(error); }
}

$("run-job").addEventListener("click", async () => {
  $("run-job").disabled = true;
  try { await api("/api/job/run", { method: "POST", body: JSON.stringify({}) }); showError(null); }
  catch (error) { showError(error); }
  $("run-job").disabled = false; refresh();
});

// ---- live call -------------------------------------------------------------------
let callId = null;
function setLive(on) {
  $("start-call").disabled = on; $("end-call").disabled = !on;
  $("talk").disabled = !on; $("typed").disabled = !on; $("send-typed").disabled = !on;
}
function say(role, text, via) {
  $("live").append(el("div", { class: `bubble ${role}` }, el("small", {}, via ? `${role} · ${via}` : role), text));
  $("live").scrollTop = $("live").scrollHeight;
}
function play(b64) { if (b64) new Audio("data:audio/wav;base64," + b64).play().catch(() => {}); }
function afterTurn(result) {
  if (result.errors && result.errors.length) showError(new Error("Gemini error: " + result.errors.join(" | ")));
  if (result.agent) say("agent", result.agent, "model");
  play(result.audio_b64);
  if (result.ended) { setLive(false); callId = null; refresh(); }
}

$("start-call").addEventListener("click", async () => {
  const number = $("call-number").value;
  $("live").replaceChildren();
  try {
    const result = await api("/api/calls/start", { method: "POST", body: JSON.stringify({ number }) });
    showError(null);
    if (result.blocked) { say("agent", `Call blocked by the gate: ${result.reasons.join(", ")}`, "gate"); refresh(); return; }
    callId = result.call_id; setLive(true); afterTurn(result);
  } catch (error) { showError(error); }
});

async function sendTurn(payload) {
  if (!callId) return;
  try { afterTurn(await api(`/api/calls/${callId}/turn`, { method: "POST", body: JSON.stringify(payload) })); showError(null); }
  catch (error) { showError(error); }
}
$("send-typed").addEventListener("click", () => {
  const text = $("typed").value.trim(); if (!text) return;
  $("typed").value = ""; say("caller", text, "text"); sendTurn({ text });
});
$("typed").addEventListener("keydown", (e) => { if (e.key === "Enter") $("send-typed").click(); });
$("end-call").addEventListener("click", async () => {
  if (!callId) return;
  try { await api(`/api/calls/${callId}/end`, { method: "POST", body: "{}" }); } catch (error) { showError(error); }
  callId = null; setLive(false); refresh();
});

// ---- push-to-talk: record mono PCM, downsample to 16 kHz, send as WAV --------------
let rec = null;
async function startRecording() {
  const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  const ctx = new AudioContext();
  const source = ctx.createMediaStreamSource(stream);
  const processor = ctx.createScriptProcessor(4096, 1, 1);
  const chunks = [];
  processor.onaudioprocess = (e) => chunks.push(new Float32Array(e.inputBuffer.getChannelData(0)));
  source.connect(processor); processor.connect(ctx.destination);
  rec = { stream, ctx, source, processor, chunks };
}
function toWav(chunks, inRate) {
  const total = chunks.reduce((n, c) => n + c.length, 0), merged = new Float32Array(total);
  let offset = 0; for (const c of chunks) { merged.set(c, offset); offset += c.length; }
  const outRate = 16000, ratio = inRate / outRate, length = Math.floor(merged.length / ratio);
  const pcm = new Int16Array(length);
  for (let i = 0; i < length; i++) { const s = Math.max(-1, Math.min(1, merged[Math.floor(i * ratio)])); pcm[i] = s < 0 ? s * 0x8000 : s * 0x7fff; }
  const buffer = new ArrayBuffer(44 + pcm.length * 2), v = new DataView(buffer);
  const w = (o, s) => { for (let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i)); };
  w(0, "RIFF"); v.setUint32(4, 36 + pcm.length * 2, true); w(8, "WAVE"); w(12, "fmt ");
  v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
  v.setUint32(24, outRate, true); v.setUint32(28, outRate * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true);
  w(36, "data"); v.setUint32(40, pcm.length * 2, true);
  new Int16Array(buffer, 44).set(pcm);
  return new Uint8Array(buffer);
}
function b64(bytes) { let s = ""; for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000)); return btoa(s); }
async function stopRecording() {
  if (!rec) return;
  const { stream, ctx, source, processor, chunks } = rec; rec = null;
  processor.disconnect(); source.disconnect(); stream.getTracks().forEach((t) => t.stop());
  const rate = ctx.sampleRate; await ctx.close();
  say("caller", "(speech sent for transcription…)", "audio");
  await sendTurn({ audio_b64: b64(toWav(chunks, rate)), mime_type: "audio/wav" });
}
const talk = $("talk");
const down = async (e) => { e.preventDefault(); if (rec) return; try { await startRecording(); talk.classList.add("recording"); talk.textContent = "Release to send"; } catch (err) { showError(err); } };
const up = async (e) => { e.preventDefault(); talk.classList.remove("recording"); talk.textContent = "Hold to talk"; await stopRecording(); };
talk.addEventListener("mousedown", down); talk.addEventListener("touchstart", down);
talk.addEventListener("mouseup", up); talk.addEventListener("mouseleave", () => rec && up(new Event("x")));
talk.addEventListener("touchend", up);

refresh();
