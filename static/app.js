// Browser voice client: Web Speech API for speech-to-text and text-to-speech
// (Indian locales: hi-IN, ta-IN, te-IN, mr-IN, gu-IN, kn-IN, ml-IN, bn-IN, or-IN, as-IN, en-IN).
// The server owns all conversation logic; the browser is just "the phone line".

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const inr = (n) => "₹" + Number(n || 0).toLocaleString("en-IN", { maximumFractionDigits: 2 });

let callId = null;
let locale = "hi-IN";
let busy = false;
let ended = true;
let recognition = null;
let listening = false;

const QUICK = [
  ["Busy, call after 5", "Abhi busy hoon, shaam 5 baje ke baad call karna"],
  ["Hindi → English", "Actually can we speak in English? I'm more comfortable."],
  ["Out-of-stock ask", "Livon serum 100 ml bhi chahiye 10 piece"],
  ["Complaint", "Pichhli baar order mein quantity galat aayi thi, 12 ki jagah 8 hi aaye"],
  ["Change qty midway", "Nahi nahi, 10 nahi 15 kar dijiye"],
  ["Boxes not pieces", "Mujhe 10 box chahiye, pieces nahi"],
  ["Refuse + callback", "Aaj order nahi dena, agle hafte call karna"],
  ["Small bottle (ambiguous)", "Parachute ki chhoti bottle de do"],
  ["Few more than last", "Last time se thoda zyada bhej dena"],
  ["Discount request", "10 percent discount doge toh hi lunga"],
  ["Human please", "Mujhe apne salesman se baat karni hai"],
  ["Wrong person", "Nahi, yeh Sharma Traders nahi hai, wrong number"],
  ["Do not call", "Mujhe dobara call mat karna"],
  ["Stocked up + competitor", "Abhi stock full hai, waise Dabur wale 20% scheme de rahe hain"],
  ["Confirm", "Haan, confirm kar dijiye"],
  ["Silence", "[SILENCE]"],
];

// ------------------------------------------------------------------ API
async function api(path, opts = {}) {
  const res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  if (!res.ok) {
    let msg = res.statusText;
    try { msg = (await res.json()).detail || msg; } catch (_) {}
    throw new Error(msg);
  }
  return res.json();
}

// ------------------------------------------------------------------ TTS
function pickVoice(loc) {
  const voices = speechSynthesis.getVoices();
  return voices.find((v) => v.lang === loc) ||
    voices.find((v) => v.lang && v.lang.startsWith(loc.split("-")[0])) ||
    voices.find((v) => v.lang === "hi-IN") ||
    voices.find((v) => v.lang === "en-IN") || null;
}

function speak(text) {
  return new Promise((resolve) => {
    if (!$("ttsOn").checked || !("speechSynthesis" in window) || !text) return resolve();
    speechSynthesis.cancel();
    // Chrome cuts long utterances: speak sentence by sentence
    const parts = text.match(/[^.!?।]+[.!?।]?/g) || [text];
    const voice = pickVoice(locale);
    let i = 0;
    const next = () => {
      if (i >= parts.length) return resolve();
      const u = new SpeechSynthesisUtterance(parts[i++].trim());
      u.lang = locale;
      if (voice) u.voice = voice;
      u.rate = 1.0;
      u.onend = next;
      u.onerror = () => resolve();
      speechSynthesis.speak(u);
    };
    setStatus("Agent speaking", "live");
    next();
  });
}

// ------------------------------------------------------------------ STT
function initRecognition() {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) return null;
  const r = new SR();
  r.continuous = false;
  r.interimResults = true;
  r.maxAlternatives = 1;
  r.onresult = (e) => {
    let interim = "";
    for (let i = e.resultIndex; i < e.results.length; i++) {
      const res = e.results[i];
      if (res.isFinal) {
        const alt = res[0];
        // Chrome reports 0 when confidence is unavailable -> treat as unknown
        const conf = alt.confidence > 0 ? alt.confidence : null;
        $("textInput").value = "";
        sendUtterance(alt.transcript, conf);
      } else {
        interim += res[0].transcript;
      }
    }
    if (interim) $("textInput").value = interim;
  };
  r.onerror = (e) => { if (e.error !== "no-speech" && e.error !== "aborted") addSystem("Mic error: " + e.error); };
  r.onend = () => { listening = false; $("micBtn").classList.remove("on"); if (!busy && !ended) setStatus("Connected", "live"); };
  return r;
}

function listen() {
  if (!recognition || ended || busy) return;
  if (listening) { recognition.stop(); return; }
  speechSynthesis.cancel(); // barge-in
  recognition.lang = locale;
  try { recognition.start(); listening = true; $("micBtn").classList.add("on"); setStatus("Listening… (" + locale + ")", "listen"); }
  catch (_) {}
}

// ------------------------------------------------------------------ UI render
function setStatus(t, cls = "") { const p = $("callStatus"); p.textContent = t; p.className = "pill " + cls; }

function addMsg(who, text, meta = "") {
  const d = document.createElement("div");
  d.className = "msg " + who;
  d.innerHTML = `<span class="who">${who === "agent" ? "AI agent" : "Retailer"} ${esc(meta)}</span>${esc(text)}`;
  $("transcript").appendChild(d);
  $("transcript").scrollTop = 1e9;
}
function addSystem(text) {
  const d = document.createElement("div");
  d.className = "msg system";
  d.textContent = text;
  $("transcript").appendChild(d);
  $("transcript").scrollTop = 1e9;
}

function render(state) {
  locale = state.locale || locale;
  $("langPill").textContent = `Language: ${state.language} (${state.locale})`;
  $("idPill").textContent = "Identity: " + (state.identity_verified ? "verified ✓" : "not verified");
  $("outcomePill").textContent = "Outcome: " + (state.outcome || "in progress");

  const c = state.cart || { lines: [] };
  $("cart").innerHTML = `
    <div>Status <span class="badge ${c.status}">${esc(c.status)}</span> <span class="small">v${c.version}</span></div>
    <table><tr><th>SKU</th><th>Product</th><th class="num">Qty</th><th class="num">Price</th><th class="num">Value</th></tr>
    ${c.lines.map((l) => `<tr><td>${esc(l.sku_id)}</td><td>${esc(l.product)} ${esc(l.pack_size)}<br><span class="small">${esc(l.source)}</span></td>
      <td class="num">${l.quantity_units}</td><td class="num">${inr(l.unit_price_inr)}</td><td class="num">${inr(l.line_value_inr)}</td></tr>`).join("")}
    <tr><th colspan="2">Total</th><th class="num">${c.total_units || 0}</th><th></th><th class="num">${inr(c.total_value_inr)}</th></tr></table>`;

  $("orderRecord").textContent = state.order_record ? JSON.stringify(state.order_record, null, 2) : "No confirmed order yet.";

  $("events").innerHTML = (state.events || []).map((e) => `<div class="ev ${esc(e.event_type)}"><b>${esc(e.event_type)}</b> ${esc(e.event_id)}<br>
    ${esc(Object.entries(e).filter(([k]) => !["event_id", "event_type", "retailer_id", "call_id", "status"].includes(k)).map(([k, v]) => `${k}: ${v}`).join(" · "))}</div>`).join("") || "None yet.";

  $("trace").innerHTML = (state.tool_trace || []).slice().reverse().map((t) => `<div class="t ${t.is_error ? "err" : ""}">
    <b>${esc(t.tool)}</b> <span class="small">turn ${t.turn} · ${t.llm_latency_s}s</span><br>
    <code>in: ${esc(JSON.stringify(t.input))}</code><br><code>out: ${esc(JSON.stringify(t.output).slice(0, 400))}</code></div>`).join("");

  ended = state.ended;
  if (ended) {
    setStatus("Call ended", "");
    $("hangBtn").disabled = true; $("startBtn").disabled = false;
    toggleInputs(false);
    addSystem(`Call ended · outcome: ${state.outcome}`);
    loadPlan();
  }
}

function toggleInputs(on) {
  ["micBtn", "textInput", "sendBtn"].forEach((id) => ($(id).disabled = !on));
  $("micBtn").disabled = !on || !recognition;
}

// ------------------------------------------------------------------ flow
async function startCall() {
  const rid = $("retailerSelect").value;
  if (!rid) return;
  $("transcript").innerHTML = "";
  $("startBtn").disabled = true;
  setStatus("Dialling…", "think");
  addSystem(`Dialling ${$("retailerSelect").selectedOptions[0].text} …`);
  try {
    const st = await api("/api/calls", { method: "POST", body: JSON.stringify({ retailer_id: rid, override_dnc: $("overrideDnc").checked }) });
    callId = st.call_id; ended = false;
    $("hangBtn").disabled = false; toggleInputs(true);
    addMsg("agent", st.reply, `· ${st.language}`);
    render(st);
    loadInsights(rid);
    await speak(st.reply);
    afterAgentSpoke();
  } catch (e) {
    addSystem("⚠ " + e.message); setStatus("Idle"); $("startBtn").disabled = false;
  }
}

async function sendUtterance(text, conf = null) {
  text = (text || "").trim();
  if (!text || !callId || ended || busy) return;
  const ov = $("confOverride").value;
  if (ov !== "") conf = parseFloat(ov);
  busy = true;
  addMsg("retailer", text, conf != null ? `· ASR conf ${conf.toFixed(2)}` : "");
  setStatus("Agent thinking…", "think");
  try {
    const st = await api(`/api/calls/${callId}/utterance`, { method: "POST", body: JSON.stringify({ text, asr_confidence: conf }) });
    if (st.reply) addMsg("agent", st.reply, `· ${st.language}`);
    busy = false;
    render(st);
    await speak(st.reply);
    afterAgentSpoke();
  } catch (e) {
    busy = false; addSystem("⚠ " + e.message); setStatus("Connected", "live");
  }
}

function afterAgentSpoke() {
  if (ended) return;
  setStatus("Connected", "live");
  if ($("handsFree").checked && recognition) setTimeout(listen, 250);
}

async function hangUp() {
  if (!callId) return;
  speechSynthesis.cancel();
  if (recognition && listening) recognition.abort();
  const st = await api(`/api/calls/${callId}/hangup`, { method: "POST" });
  render(st);
}

// ------------------------------------------------------------------ side panels
let planCache = null;
async function loadPlan() {
  planCache = await api("/api/call-plan");
  renderPlan();
  $("excluded").innerHTML = planCache.excluded.map((x) => `<div>${esc(x.retailer_id)} ${esc(x.retailer_name)} – ${esc(x.reason)}</div>`).join("");
}
function renderPlan() {
  const f = $("planFilter").value.toLowerCase();
  $("plan").innerHTML = planCache.calls
    .filter((c) => !f || `${c.retailer_name} ${c.city} ${c.language} ${c.retailer_id}`.toLowerCase().includes(f))
    .map((c) => `<div class="plan-item ${c.in_window_now ? "inwin" : ""}" data-id="${esc(c.retailer_id)}">
      <div class="top"><span>${esc(c.retailer_id)} · ${esc(c.retailer_name)}</span><span class="score">${c.priority_score}</span></div>
      <div class="meta">${esc(c.city)} · ${esc(c.language)} · ${esc(c.segment)} · window ${esc(c.slot)}${c.in_window_now ? " (now)" : ""}</div>
      <div class="meta">${esc(c.reason)}</div></div>`).join("");
  document.querySelectorAll(".plan-item").forEach((el) => el.addEventListener("click", () => {
    $("retailerSelect").value = el.dataset.id; loadInsights(el.dataset.id);
  }));
}

async function loadRetailers() {
  const rs = await api("/api/retailers");
  $("retailerSelect").innerHTML = rs.map((r) => `<option value="${esc(r.retailer_id)}">${esc(r.retailer_id)} – ${esc(r.name)} (${esc(r.city)}, ${esc(r.language)})${r.do_not_call ? " [DNC]" : ""}</option>`).join("");
}

async function loadInsights(rid) {
  try {
    const d = await api(`/api/retailers/${rid}/insights`);
    $("insights").innerHTML = `
      <p><b>${esc(d.retailer.name)}</b> · priority ${d.priority.priority_score} · cycle ${d.retailer.purchase_frequency_days}d ·
      typical order ${inr(d.retailer.typical_order_value)} · brands: ${esc(d.retailer.preferred_brands.join(", "))}</p>
      <b>Replenishment</b>
      <table><tr><th>SKU</th><th class="num">Last</th><th class="num">Days</th><th class="num">Suggest</th><th class="num">Stock</th></tr>
      ${d.replenishment.map((x) => `<tr title="${esc(x.reason)}"><td>${esc(x.product)} ${esc(x.pack_size)}</td><td class="num">${x.last_order_qty}</td>
      <td class="num">${x.days_since_last_order}</td><td class="num">${x.suggested_qty}</td><td class="num">${x.distributor_stock}</td></tr>`).join("")}</table>
      <b>Cross-sell / upsell</b>
      ${d.cross_sell.map((x) => `<div>• ${esc(x.product)} ${esc(x.pack_size)} (${esc(x.type)}) – ${esc(x.reason)}</div>`).join("") || "<div>None</div>"}`;
  } catch (_) {}
}

// ------------------------------------------------------------------ init
window.addEventListener("DOMContentLoaded", async () => {
  recognition = initRecognition();
  if (!recognition) addSystem("Speech recognition not available in this browser – use Chrome/Edge for voice, or type replies.");
  if ("speechSynthesis" in window) speechSynthesis.onvoiceschanged = () => speechSynthesis.getVoices();

  $("startBtn").onclick = startCall;
  $("hangBtn").onclick = hangUp;
  $("micBtn").onclick = listen;
  $("sendBtn").onclick = () => { sendUtterance($("textInput").value); $("textInput").value = ""; };
  $("textInput").addEventListener("keydown", (e) => { if (e.key === "Enter") $("sendBtn").click(); });
  $("planFilter").addEventListener("input", renderPlan);
  $("retailerSelect").addEventListener("change", (e) => loadInsights(e.target.value));

  QUICK.forEach(([label, text]) => {
    const b = document.createElement("button");
    b.textContent = label; b.title = text;
    b.onclick = () => sendUtterance(text);
    $("quick").appendChild(b);
  });

  try {
    const h = await api("/api/health");
    $("modelTag").textContent = "Model: " + h.model;
  } catch (_) {}
  await loadRetailers();
  await loadPlan();
  if (planCache && planCache.calls.length) { $("retailerSelect").value = planCache.calls[0].retailer_id; loadInsights(planCache.calls[0].retailer_id); }
});
