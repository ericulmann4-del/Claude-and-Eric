/* Plan B: polls /d/{DATA_PATH}/ every 15s. Token + path from URL fragment / localStorage. */

const STORAGE_PATH = "grok_data_path";
const STORAGE_TOKEN = "grok_app_token";

function getPath() {
  const hash = location.hash || "";
  const m = hash.match(/[#&]d=([A-Za-z0-9_-]+)/);
  if (m) {
    localStorage.setItem(STORAGE_PATH, m[1]);
    return m[1];
  }
  return localStorage.getItem(STORAGE_PATH) || "";
}

function getToken() {
  const hash = location.hash || "";
  const m = hash.match(/[#&]t=([A-Za-z0-9_-]+)/);
  if (m) {
    localStorage.setItem(STORAGE_TOKEN, m[1]);
    return m[1];
  }
  return localStorage.getItem(STORAGE_TOKEN) || "";
}

const DATA_PATH = getPath();
const APP_TOKEN = getToken();

// For Plan B the JSON files are expected at a relative or absolute base.
// When you publish web/, point BASE to the host that serves /d/{DATA_PATH}/
const BASE = `/d/${DATA_PATH}`;

async function fetchJSON(name) {
  const r = await fetch(`${BASE}/${name}?_=${Date.now()}`, { cache: "no-store" });
  if (!r.ok) throw new Error(r.status);
  return r.json();
}

function $(sel) { return document.querySelector(sel); }

let lastState = null;

async function refresh() {
  try {
    const state = await fetchJSON("state.json");
    lastState = state;
    $("#balance").textContent = "$" + Number(state.balance).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    $("#mode-pill").style.display = state.mode === "PAPER" ? "inline-block" : "none";
    $("#pct").textContent = (state.todayPct >= 0 ? "+" : "") + state.todayPct.toFixed(2) + "% · " + state.multiplier.toFixed(2) + "×";
    const err = $("#error-bar");
    if (err) err.style.display = "none";
  } catch (e) {
    const err = $("#error-bar");
    if (err) {
      err.style.display = "block";
      err.textContent = "Desk offline · retrying · last update " + (lastState ? lastState.ts : "—");
    }
  }

  try {
    const act = await fetchJSON("activity.json");
    const box = $("#activity");
    if (!act.length) {
      box.innerHTML = '<div class="empty">Nothing yet tonight</div>';
    } else {
      box.innerHTML = act.slice(0, 8).map(a => `
        <div class="row">
          <div>
            <div style="font-weight:600">${a.title}</div>
            <div style="color:var(--secondary);font-size:13px">${a.subtitle}</div>
          </div>
          <div class="tabular" style="text-align:right">${a.value || ""}</div>
        </div>
      `).join("");
    }
  } catch (_) {}

  try {
    const chart = await fetchJSON("chart.json");
    drawChart(chart.points || []);
  } catch (_) {}
}

function drawChart(points) {
  const c = $("#chart");
  if (!c) return;
  const ctx = c.getContext("2d");
  const dpr = window.devicePixelRatio || 1;
  const w = c.clientWidth;
  const h = c.clientHeight;
  c.width = w * dpr;
  c.height = h * dpr;
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, w, h);
  if (points.length < 2) {
    ctx.strokeStyle = "rgba(235,235,245,0.2)";
    ctx.setLineDash([4, 4]);
    ctx.beginPath();
    ctx.moveTo(16, h / 2);
    ctx.lineTo(w - 16, h / 2);
    ctx.stroke();
    return;
  }
  const vals = points.map(p => p.v);
  const min = Math.min(...vals);
  const max = Math.max(...vals);
  const range = max - min || 1;
  ctx.strokeStyle = "#00d35a";
  ctx.lineWidth = 2;
  ctx.lineJoin = "round";
  ctx.beginPath();
  points.forEach((p, i) => {
    const x = 16 + (i / (points.length - 1)) * (w - 32);
    const y = h - 16 - ((p.v - min) / range) * (h - 32);
    if (i === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  });
  ctx.stroke();
}

// tabs
document.querySelectorAll(".tab").forEach(t => {
  t.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach(x => x.classList.remove("active"));
    t.classList.add("active");
    document.querySelectorAll(".screen").forEach(s => s.style.display = "none");
    const id = t.dataset.screen;
    const el = document.getElementById(id);
    if (el) el.style.display = "block";
  });
});

if (!DATA_PATH) {
  document.body.innerHTML = '<div class="empty" style="padding-top:80px">Open the desk link that contains <code>#d=…</code> first.<br>Path is stored in localStorage after that.</div>';
} else {
  refresh();
  setInterval(refresh, 15000);
}
