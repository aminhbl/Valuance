"use strict";

const $ = (sel) => document.querySelector(sel);
const money = (v) => (v == null ? "—" : "$" + v.toLocaleString());

let map = null;
let mapLayers = [];
let compMarkers = {};

// ── boot ────────────────────────────────────────────────────────────────────
async function boot() {
  const health = await fetch("/healthz").then((r) => r.json()).catch(() => null);
  const status = $("#llm-status");
  if (health?.llm_configured) {
    status.className = "status-pill ok";
    status.innerHTML = '<span class="dot"></span>AI analyst online';
    status.title = "Narratives are written by the AI analyst, grounded in the engine's figures.";
  } else {
    status.className = "status-pill off";
    status.innerHTML = '<span class="dot"></span>Deterministic mode';
    status.title = "AI analyst not configured (no API key) — valuations run, narratives are skipped.";
  }

  const TYPE_LABEL = {
    detached: "Detached", semi_detached: "Semi-detached",
    townhouse: "Townhouse", apartment: "Apartment",
  };
  const examples = await fetch("/api/examples").then((r) => r.json()).catch(() => []);
  for (const ex of examples) {
    const s = ex.subject;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "example-card";
    const title = ex.name.replace(/\b\w/g, (c) => c.toUpperCase());
    btn.innerHTML =
      `<b>${escapeHtml(title)}</b>` +
      `<span>${escapeHtml(s.address)} — ${escapeHtml(s.neighbourhood)}, ${escapeHtml(s.city)}</span>` +
      `<span>${TYPE_LABEL[s.property_type] || s.property_type} · ${s.beds} bd / ${s.baths} ba · ` +
      `${s.sqft.toLocaleString()} sqft</span>`;
    btn.onclick = () => {
      fillForm(s);
      document.querySelectorAll(".example-card.selected")
        .forEach((b) => b.classList.remove("selected"));
      btn.classList.add("selected");
      $("#examples-label").textContent = title;
      $("#examples-dd").open = false;
    };
    $("#examples").appendChild(btn);
  }

  // close the dropdown when clicking anywhere outside it
  document.addEventListener("click", (e) => {
    const dd = $("#examples-dd");
    if (dd.open && !dd.contains(e.target)) dd.open = false;
  });

  // manual edits mean the form no longer matches the loaded example
  $("#subject-form").addEventListener("input", (e) => {
    if (!e.isTrusted) return;
    document.querySelectorAll(".example-card.selected")
      .forEach((b) => b.classList.remove("selected"));
    $("#examples-label").textContent = "Quick-load an example…";
  });
}

function fillForm(subject) {
  const form = $("#subject-form");
  for (const [key, value] of Object.entries(subject)) {
    const el = form.elements[key];
    if (!el) continue;
    if (el.type === "checkbox") el.checked = Boolean(value);
    else el.value = value;
  }
}

function readForm() {
  const form = $("#subject-form");
  const numeric = ["latitude", "longitude", "beds", "baths", "sqft", "year_built", "garage_spaces"];
  const subject = {};
  for (const el of form.elements) {
    if (!el.name) continue;
    if (el.type === "checkbox") subject[el.name] = el.checked;
    else if (numeric.includes(el.name)) subject[el.name] = Number(el.value);
    else subject[el.name] = el.value;
  }
  return subject;
}

// ── valuation ───────────────────────────────────────────────────────────────
const REQUEST_TIMEOUT_MS = 240_000;

$("#subject-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const useLlm = $("#use-llm").checked;
  const subject = readForm();

  $("#overlay-title").textContent = subject.address
    ? `Valuing ${subject.address}, ${subject.city}`
    : "Running valuation";
  $("#overlay-text").textContent = useLlm
    ? "The AI analyst is selecting comps and writing the narrative…"
    : "Selecting and adjusting comparable sales…";
  $("#overlay-elapsed").textContent = "";
  $("#overlay").hidden = false;

  const started = Date.now();
  const ticker = setInterval(() => {
    const secs = Math.round((Date.now() - started) / 1000);
    let hint = "";
    if (secs > 20) hint = " · AI runs usually take 15–60 s";
    if (secs > 90) hint = " · still working, times out at 4 min";
    $("#overlay-elapsed").textContent = `${secs}s elapsed${hint}`;
  }, 1000);

  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  try {
    const resp = await fetch("/api/valuations", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ subject, use_llm: useLlm }),
      signal: controller.signal,
    });
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      throw new Error(err.detail ? JSON.stringify(err.detail) : resp.statusText);
    }
    render(await resp.json());
  } catch (err) {
    if (err.name === "AbortError") {
      alert("The valuation request timed out after 4 minutes. Check the server console, or retry without the AI narrative.");
    } else {
      alert("Valuation failed: " + err.message);
    }
  } finally {
    clearTimeout(timeout);
    clearInterval(ticker);
    $("#overlay").hidden = true;
  }
});

function render(data) {
  $("#placeholder").hidden = true;
  $("#results").hidden = false;

  const r = data.result;

  $("#result-title").textContent = `${data.subject.address}, ${data.subject.city}`;
  $("#result-sub").textContent =
    `${data.subject.neighbourhood} · ${data.subject.property_type.replace("_", "-")} · valuation ${data.id}`;

  // Escalation banner — the loudest element on the page when it applies.
  const banner = $("#escalation");
  if (r.confidence === "insufficient") {
    banner.hidden = false;
    banner.className = "banner insufficient";
    $("#escalation-icon").textContent = "⛔";
    $("#escalation-title").textContent = "MANUAL REVIEW REQUIRED — NO AUTOMATED VALUE ISSUED";
    $("#escalation-text").textContent =
      "The engine could not find enough comparable sales to support a defensible value, " +
      "so it refuses to guess. Per lending guidelines, this valuation must not be used " +
      "for a credit decision — order a full third-party appraisal (AACI/CRA designated).";
  } else if (r.confidence === "low") {
    banner.hidden = false;
    banner.className = "banner low";
    $("#escalation-icon").textContent = "⚠️";
    $("#escalation-title").textContent = "LOW CONFIDENCE — SENIOR UNDERWRITER SIGN-OFF REQUIRED";
    $("#escalation-text").textContent =
      "Comp support is thin, widely spread, or heavily adjusted. Per lending guidelines, " +
      "LOW-confidence valuations require senior underwriter sign-off; treat this range as " +
      "supporting evidence only, not a standalone basis of value.";
  } else {
    banner.hidden = true;
  }

  $("#estimate").textContent =
    r.point_estimate == null ? "Not issued" : money(r.point_estimate);
  $("#range").textContent =
    r.range_low == null ? "—" : `${money(r.range_low)} – ${money(r.range_high)}`;
  const conf = $("#confidence");
  conf.textContent = r.confidence.toUpperCase();
  conf.className = "value confidence-" + r.confidence;
  $("#meta").textContent = `${r.comps.length} comps · tier ${r.tier_used} of 3`;

  // flags: {code, severity, message} rendered with severity styling
  const flags = [...r.flags];
  if (data.agent_error) {
    flags.push({
      code: "narrative_unavailable",
      severity: "info",
      message: "AI narrative unavailable: " + data.agent_error +
        " The valuation itself is unaffected — it is computed deterministically.",
    });
  }
  $("#flags-card").hidden = flags.length === 0;
  const flagIcons = { info: "ℹ️", warning: "⚠️", critical: "⛔" };
  $("#flags").innerHTML = flags
    .map(
      (f) =>
        `<li class="flag-${f.severity}">${flagIcons[f.severity] || "•"} ` +
        `<span class="flag-code">${escapeHtml(f.code)}</span> ${escapeHtml(f.message)}</li>`
    )
    .join("");

  // narrative (fall back to plain text if the markdown CDN was blocked)
  $("#narrative-card").hidden = !data.narrative;
  if (data.narrative) {
    if (window.marked) $("#narrative").innerHTML = marked.parse(data.narrative);
    else $("#narrative").innerHTML = `<pre style="white-space:pre-wrap">${escapeHtml(data.narrative)}</pre>`;
  }

  // comps table
  const tbody = $("#comps-table tbody");
  tbody.innerHTML = "";
  for (const c of r.comps) {
    const s = c.comp.sale;
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td>${s.id}</td>
      <td>${escapeHtml(s.address)}, ${escapeHtml(s.neighbourhood)}</td>
      <td>${s.sale_date}</td>
      <td class="num">${money(s.sale_price)}</td>
      <td class="num"><b>${money(c.adjusted_price)}</b></td>
      <td class="num">${(c.gross_adjustment_ratio * 100).toFixed(0)}%</td>
      <td class="num">${c.comp.similarity.toFixed(2)}</td>
      <td class="num">${c.comp.distance_km}</td>`;
    tr.onclick = () => focusComp(s.id);
    tbody.appendChild(tr);
  }

  $("#pdf-link").href = `/api/valuations/${data.id}/pdf`;
  renderMap(data);
}

// ── map ─────────────────────────────────────────────────────────────────────
function renderMap(data) {
  if (!window.L) {
    // Leaflet CDN blocked (offline/proxy) — degrade instead of breaking render.
    $("#map").innerHTML =
      '<p style="padding:20px;color:#5a6672">Map unavailable: the Leaflet/OpenStreetMap CDN could not be reached from this machine.</p>';
    return;
  }
  const subject = data.subject;
  if (!map) {
    map = L.map("map");
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      attribution: "&copy; OpenStreetMap contributors",
    }).addTo(map);
  }
  mapLayers.forEach((layer) => map.removeLayer(layer));
  mapLayers = [];
  compMarkers = {};

  const subjectIcon = L.divIcon({
    className: "",
    html: '<div style="background:#16324f;color:#fff;border-radius:6px;padding:3px 8px;font-weight:700;font-size:11px;white-space:nowrap;box-shadow:0 1px 4px rgba(0,0,0,.4)">SUBJECT</div>',
    iconAnchor: [30, 12],
  });
  const subjectMarker = L.marker([subject.latitude, subject.longitude], { icon: subjectIcon })
    .addTo(map)
    .bindPopup(`<b>${escapeHtml(subject.address)}</b><br/>${escapeHtml(subject.neighbourhood)}`);
  mapLayers.push(subjectMarker);

  const radius = L.circle([subject.latitude, subject.longitude], {
    radius: data.radius_km * 1000,
    color: "#16324f",
    weight: 1,
    fillColor: "#16324f",
    fillOpacity: 0.05,
    dashArray: "4 4",
  }).addTo(map);
  mapLayers.push(radius);

  const bounds = [[subject.latitude, subject.longitude]];
  for (const c of data.result.comps) {
    const s = c.comp.sale;
    const marker = L.circleMarker([s.latitude, s.longitude], {
      radius: 8,
      color: "#2a9d8f",
      weight: 2,
      fillColor: "#2a9d8f",
      fillOpacity: 0.7,
    })
      .addTo(map)
      .bindPopup(
        `<b>${s.id}</b> — ${escapeHtml(s.address)}<br/>` +
        `Sold ${money(s.sale_price)} on ${s.sale_date}<br/>` +
        `Adjusted: <b>${money(c.adjusted_price)}</b> · similarity ${c.comp.similarity.toFixed(2)}`
      );
    mapLayers.push(marker);
    compMarkers[s.id] = marker;
    bounds.push([s.latitude, s.longitude]);
  }
  map.fitBounds(bounds, { padding: [30, 30], maxZoom: 14 });
  setTimeout(() => map.invalidateSize(), 50);
}

function focusComp(id) {
  const marker = compMarkers[id];
  if (marker) {
    map.setView(marker.getLatLng(), 14);
    marker.openPopup();
    $("#map").scrollIntoView({ behavior: "smooth", block: "center" });
  }
}

function escapeHtml(text) {
  const div = document.createElement("div");
  div.textContent = text;
  return div.innerHTML;
}

boot();
