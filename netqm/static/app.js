"use strict";

// ---- 小さなユーティリティ ----
const $ = (id) => document.getElementById(id);
const cssVar = (name) => getComputedStyle(document.documentElement)
  .getPropertyValue(name).trim() || "#888";
const fmt = (v, d = 2) => (v === null || v === undefined || Number.isNaN(v))
  ? "–" : Number(v).toFixed(d);

// ============ Canvas 折れ線チャート ============
// data-viz 指針: 細い線(2px)/控えめなグリッド・軸/ホバークロスヘア+ツールチップ
class LineChart {
  constructor(canvas, opts) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.series = opts.series;        // [{key, colorVar, label}]
    this.unit = opts.unit || "";
    this.decimals = opts.decimals ?? 2;
    this.targetVar = opts.targetVar || null;  // 参照線の色
    this.target = null;               // 目標値 (数値 or null)
    this.maxPoints = opts.maxPoints || 180;
    this.yMin0 = opts.yMin0 !== false; // 既定で下限0
    this.times = [];
    this.data = {};
    this.series.forEach(s => this.data[s.key] = []);
    this.hoverX = null;
    canvas.addEventListener("mousemove", (e) => {
      const r = canvas.getBoundingClientRect();
      this.hoverX = e.clientX - r.left; this.draw();
    });
    canvas.addEventListener("mouseleave", () => { this.hoverX = null; this.draw(); });
    this._resize();
    window.addEventListener("resize", () => { this._resize(); this.draw(); });
  }
  _resize() {
    const dpr = window.devicePixelRatio || 1;
    const w = this.canvas.clientWidth, h = this.canvas.clientHeight;
    this.canvas.width = Math.max(1, Math.round(w * dpr));
    this.canvas.height = Math.max(1, Math.round(h * dpr));
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    this.W = w; this.H = h;
  }
  reset() {
    this.times = [];
    this.series.forEach(s => this.data[s.key] = []);
    this.draw();
  }
  push(timeLabel, values) {
    this.times.push(timeLabel);
    this.series.forEach(s => {
      let v = values[s.key];
      this.data[s.key].push(v === undefined ? null : v);
    });
    if (this.times.length > this.maxPoints) {
      this.times.shift();
      this.series.forEach(s => this.data[s.key].shift());
    }
    this.draw();
  }
  setTarget(t) { this.target = (t && t > 0) ? t : null; }

  draw() {
    // パネルが表示された直後などにサイズが変わっていれば測り直す
    if (this.canvas.clientWidth &&
        (this.canvas.clientWidth !== this.W || this.canvas.clientHeight !== this.H)) {
      this._resize();
    }
    const ctx = this.ctx, W = this.W, H = this.H;
    if (!W || !H) return;  // 非表示 (0x0) のときは描かない
    ctx.clearRect(0, 0, W, H);
    const padL = 44, padR = 10, padT = 10, padB = 18;
    const plotW = W - padL - padR, plotH = H - padT - padB;

    // y レンジ
    let vals = [];
    this.series.forEach(s => this.data[s.key].forEach(v => { if (v !== null && !Number.isNaN(v)) vals.push(v); }));
    if (this.target) vals.push(this.target);
    let yMin, yMax;
    if (vals.length === 0) { yMin = 0; yMax = 1; }
    else {
      yMin = this.yMin0 ? 0 : Math.min(...vals);
      yMax = Math.max(...vals);
      if (yMax === yMin) yMax = yMin + 1;
      const pad = (yMax - yMin) * 0.12; yMax += pad;
      if (!this.yMin0) yMin -= pad;
    }
    const x = (i, n) => padL + (n <= 1 ? plotW : plotW * i / (n - 1));
    const y = (v) => padT + plotH - (v - yMin) / (yMax - yMin) * plotH;

    // グリッド + y 目盛 (控えめ)
    ctx.strokeStyle = cssVar("--grid"); ctx.lineWidth = 1;
    ctx.fillStyle = cssVar("--muted");
    ctx.font = "11px system-ui, sans-serif"; ctx.textAlign = "right"; ctx.textBaseline = "middle";
    const ticks = 4;
    for (let t = 0; t <= ticks; t++) {
      const vv = yMin + (yMax - yMin) * t / ticks;
      const yy = y(vv);
      ctx.beginPath(); ctx.moveTo(padL, yy); ctx.lineTo(W - padR, yy); ctx.stroke();
      ctx.fillText(vv.toFixed(vv >= 100 ? 0 : this.decimals), padL - 6, yy);
    }
    // ベースライン
    ctx.strokeStyle = cssVar("--axis"); ctx.beginPath();
    ctx.moveTo(padL, padT + plotH); ctx.lineTo(W - padR, padT + plotH); ctx.stroke();

    // 目標参照線 (破線)
    if (this.target) {
      ctx.save();
      ctx.strokeStyle = cssVar(this.targetVar || "--muted");
      ctx.setLineDash([5, 4]); ctx.lineWidth = 1.5;
      const yy = y(this.target);
      ctx.beginPath(); ctx.moveTo(padL, yy); ctx.lineTo(W - padR, yy); ctx.stroke();
      ctx.setLineDash([]);
      ctx.fillStyle = cssVar(this.targetVar || "--muted");
      ctx.textAlign = "left"; ctx.fillText("目標 " + this.target, padL + 4, yy - 8);
      ctx.restore();
    }

    // 各系列の線 (2px)
    const n = this.times.length;
    this.series.forEach(s => {
      const arr = this.data[s.key];
      ctx.strokeStyle = cssVar(s.colorVar); ctx.lineWidth = 2;
      ctx.lineJoin = "round"; ctx.beginPath();
      let started = false;
      for (let i = 0; i < n; i++) {
        const v = arr[i];
        if (v === null || Number.isNaN(v)) { started = false; continue; }
        const px = x(i, n), py = y(v);
        if (!started) { ctx.moveTo(px, py); started = true; }
        else ctx.lineTo(px, py);
      }
      ctx.stroke();
      // 末尾の点を強調
      for (let i = n - 1; i >= 0; i--) {
        const v = arr[i];
        if (v !== null && !Number.isNaN(v)) {
          ctx.fillStyle = cssVar(s.colorVar);
          ctx.beginPath(); ctx.arc(x(i, n), y(v), 3, 0, Math.PI * 2); ctx.fill();
          break;
        }
      }
    });

    // ホバー: クロスヘア + ツールチップ
    if (this.hoverX !== null && n > 0) {
      let idx = Math.round((this.hoverX - padL) / (plotW / Math.max(1, n - 1)));
      idx = Math.max(0, Math.min(n - 1, idx));
      const px = x(idx, n);
      ctx.strokeStyle = cssVar("--axis"); ctx.setLineDash([3, 3]); ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(px, padT); ctx.lineTo(px, padT + plotH); ctx.stroke();
      ctx.setLineDash([]);
      const lines = [this.times[idx] || ""];
      this.series.forEach(s => {
        const v = this.data[s.key][idx];
        lines.push(s.label + ": " + (v === null || v === undefined ? "–" : Number(v).toFixed(this.decimals)) + this.unit);
      });
      const boxW = 8 + Math.max(...lines.map(l => ctx.measureText(l).width)) + 8;
      const boxH = 6 + lines.length * 15 + 4;
      let bx = px + 10; if (bx + boxW > W - padR) bx = px - 10 - boxW;
      let by = padT + 6;
      ctx.fillStyle = cssVar("--surface"); ctx.strokeStyle = cssVar("--border");
      ctx.lineWidth = 1;
      ctx.beginPath();
      if (ctx.roundRect) ctx.roundRect(bx, by, boxW, boxH, 6); else ctx.rect(bx, by, boxW, boxH);
      ctx.fill(); ctx.stroke();
      ctx.textAlign = "left"; ctx.textBaseline = "top";
      ctx.fillStyle = cssVar("--text-2"); ctx.font = "11px system-ui, sans-serif";
      ctx.fillText(lines[0], bx + 8, by + 6);
      ctx.fillStyle = cssVar("--text");
      for (let i = 1; i < lines.length; i++) ctx.fillText(lines[i], bx + 8, by + 6 + i * 15);
    }
  }
}

// ============ テーマ切替 ============
(function () {
  const saved = localStorage.getItem("netqm-theme");
  if (saved) document.documentElement.setAttribute("data-theme", saved);
  $("themeBtn").addEventListener("click", () => {
    const cur = document.documentElement.getAttribute("data-theme");
    const isDark = cur ? cur === "dark"
      : matchMedia("(prefers-color-scheme: dark)").matches;
    const next = isDark ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    localStorage.setItem("netqm-theme", next);
    redrawAll();
  });
})();

// ============ 役割切替 ============
function selectRole(role) {
  $("roleReceiver").classList.toggle("active", role === "receiver");
  $("roleSender").classList.toggle("active", role === "sender");
  $("panelReceiver").classList.toggle("active", role === "receiver");
  $("panelSender").classList.toggle("active", role === "sender");
  localStorage.setItem("netqm-role", role);
  if (role === "sender") refreshLogs();
  redrawAll();
}
$("roleReceiver").addEventListener("click", () => selectRole("receiver"));
$("roleSender").addEventListener("click", () => selectRole("sender"));
$("roleReceiver").addEventListener("keydown", e => { if (e.key === "Enter") selectRole("receiver"); });
$("roleSender").addEventListener("keydown", e => { if (e.key === "Enter") selectRole("sender"); });

// ============ チャート生成 ============
const chRx = new LineChart($("chRx"), { series: [{ key: "v", colorVar: "--s-blue", label: "受信" }], unit: " Mbps", decimals: 2 });
const chThr = new LineChart($("chThr"), {
  series: [{ key: "send", colorVar: "--s-aqua", label: "送信" }, { key: "recv", colorVar: "--s-blue", label: "往復" }],
  unit: " Mbps", decimals: 2, targetVar: "--s-red"
});
const chRtt = new LineChart($("chRtt"), { series: [{ key: "v", colorVar: "--s-orange", label: "RTT" }], unit: " ms", decimals: 2 });
const chJit = new LineChart($("chJit"), { series: [{ key: "v", colorVar: "--s-aqua", label: "ジッタ" }], unit: " ms", decimals: 3 });
const chLoss = new LineChart($("chLoss"), { series: [{ key: "v", colorVar: "--s-red", label: "損失" }], unit: " %", decimals: 2 });
const chRssi = new LineChart($("chRssi"), {
  series: [{ key: "l", colorVar: "--s-violet", label: "自局" }, { key: "r", colorVar: "--s-magenta", label: "相手" }],
  unit: " dBm", decimals: 1, yMin0: false
});
const allCharts = [chRx, chThr, chRtt, chJit, chLoss, chRssi];
function redrawAll() { allCharts.forEach(c => c.draw()); }

// ============ SSE ストリーム ============
let sending = false, receiving = false;
function connectStream() {
  const es = new EventSource("/api/stream");
  es.onopen = () => { $("connDot").className = "dot on"; $("connText").textContent = "接続済み"; };
  es.onerror = () => { $("connDot").className = "dot off"; $("connText").textContent = "再接続中…"; };
  es.onmessage = (e) => {
    let msg; try { msg = JSON.parse(e.data); } catch { return; }
    handleEvent(msg);
  };
}

function handleEvent(m) {
  switch (m.type) {
    case "status": applyStatus(m); break;
    case "metrics": onMetrics(m); break;
    case "tx_state": onTxState(m); break;
    case "rx": onRx(m); break;
    case "rx_state": onRxState(m); break;
  }
}

function applyStatus(m) {
  if (m.receiver) { onRxState(m.receiver); }
  if (m.sender && m.sender.running) {
    setTxRunning(true);
    if (m.sender.config) $("txTarget").textContent = m.sender.config.host + ":" + m.sender.config.port;
  } else { setTxRunning(false); }
}

// ---- 送信(測定)側イベント ----
function onMetrics(m) {
  $("mRecv").textContent = fmt(m.recv_mbps);
  $("mRtt").textContent = fmt(m.rtt_avg_ms);
  $("mJit").textContent = fmt(m.jitter_ms, 3);
  $("mLoss").textContent = fmt(m.loss_pct);
  $("mRssiL").textContent = m.rssi_local_dbm === null ? "N/A" : fmt(m.rssi_local_dbm, 1);
  $("mRssiR").textContent = m.rssi_remote_dbm === null ? "N/A" : fmt(m.rssi_remote_dbm, 1);
  $("txElapsed").textContent = m.elapsed_s;

  const t = m.timestamp ? m.timestamp.split(" ").pop() : "";
  chThr.setTarget(m.target_mbps);
  chThr.push(t, { send: m.send_mbps, recv: m.recv_mbps });
  chRtt.push(t, { v: m.rtt_avg_ms });
  chJit.push(t, { v: m.jitter_ms });
  chLoss.push(t, { v: m.loss_pct });
  chRssi.push(t, { l: m.rssi_local_dbm, r: m.rssi_remote_dbm });
  $("curThr").textContent = "往復 " + fmt(m.recv_mbps) + " / 送信 " + fmt(m.send_mbps) + " Mbps";
  $("curRtt").textContent = fmt(m.rtt_avg_ms) + " ms";
  $("curJit").textContent = fmt(m.jitter_ms, 3) + " ms";
  $("curLoss").textContent = fmt(m.loss_pct) + " %";
  $("curRssi").textContent = (m.rssi_local_dbm === null ? "N/A" : fmt(m.rssi_local_dbm, 1) + " dBm");

  // 耐久判定 (目標>0のとき)
  if (m.target_mbps && m.target_mbps > 0 && m.verdict) {
    const el = $("txVerdict"); el.hidden = false;
    const pass = m.verdict === "OK";
    el.className = "verdict " + (pass ? "pass" : "fail");
    el.innerHTML = "耐久判定 <span class='badge'>" + (pass ? "OK 耐えられる" : "NG 未達") + "</span>";
  }
}

function onTxState(m) {
  if (m.running) {
    setTxRunning(true);
    if (m.config) $("txTarget").textContent = m.config.host + ":" + m.config.port;
    // 新規測定開始時にチャートをクリア
    [chThr, chRtt, chJit, chLoss, chRssi].forEach(c => c.reset());
    $("txElapsed").textContent = "0";
  } else {
    setTxRunning(false);
    if (m.sustained) {
      const el = $("txVerdict"); el.hidden = false;
      const pass = m.sustained.passed;
      const pct = Math.round(m.sustained.pass_ratio * 100);
      el.className = "verdict " + (pass ? "pass" : "fail");
      el.innerHTML = "耐久結果 <span class='badge'>" + (pass ? "OK" : "NG") + " " + pct +
        "% (" + m.sustained.pass_windows + "/" + m.sustained.total_windows + "秒)</span>";
    }
    if (m.summary) {
      $("txErr").hidden = true;
    }
    refreshLogs();
  }
}
function setTxRunning(on) {
  sending = on;
  $("txStart").disabled = on;
  $("txStop").disabled = !on;
  const p = $("txStatePill");
  p.className = "state-pill " + (on ? "live" : "idle");
  p.textContent = on ? "● 測定中" : "停止中";
}

// ---- 受信側イベント ----
function onRx(m) {
  $("rxMbps").textContent = fmt(m.rx_mbps);
  $("rxPps").textContent = Math.round(m.rx_pps);
  $("rxRssi").textContent = m.rssi_dbm === null ? "N/A" : fmt(m.rssi_dbm, 1);
  $("rxPeer").textContent = m.peer || "-";
  chRx.push(m.timestamp || "", { v: m.rx_mbps });
  $("rxMbpsCur").textContent = fmt(m.rx_mbps) + " Mbps";
}
function onRxState(s) {
  if (s.running) {
    receiving = true;
    $("rxStart").disabled = true; $("rxStop").disabled = false;
    $("rxStatePill").className = "state-pill live";
    $("rxStatePill").textContent = "● 待受中";
    $("rxBind").textContent = (s.bind_host || "0.0.0.0") + ":" + s.port;
    if (s.peer) $("rxPeer").textContent = s.peer;
  } else {
    receiving = false;
    $("rxStart").disabled = false; $("rxStop").disabled = true;
    $("rxStatePill").className = "state-pill idle";
    $("rxStatePill").textContent = "停止中";
  }
}

// ============ 操作 (POST) ============
async function post(url, body) {
  const r = await fetch(url, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {})
  });
  return r.json().catch(() => ({}));
}

$("rxStart").addEventListener("click", async () => {
  $("rxErr").hidden = true;
  const res = await post("/api/receiver/start", { port: Number($("rxPort").value) });
  if (res.ok === false) { $("rxErr").hidden = false; $("rxErr").textContent = res.error || "開始に失敗しました"; }
  else { chRx.reset(); }
});
$("rxStop").addEventListener("click", () => post("/api/receiver/stop"));

$("txStart").addEventListener("click", async () => {
  $("txErr").hidden = true;
  const host = $("txHost").value.trim();
  if (!host) { $("txErr").hidden = false; $("txErr").textContent = "宛先IPを入力してください"; return; }
  const cfg = {
    host, port: Number($("txPort").value),
    target_mbps: Number($("txTargetMbps").value),
    packet_size: Number($("txPacket").value),
    continuous: $("txContinuous").checked,
    duration_s: Number($("txDuration").value),
    note: $("txNote").value.trim()
  };
  const res = await post("/api/sender/start", cfg);
  if (res.ok === false) { $("txErr").hidden = false; $("txErr").textContent = res.error || "測定開始に失敗しました"; }
});
$("txStop").addEventListener("click", () => post("/api/sender/stop"));

// ============ CSV ログ一覧 ============
async function refreshLogs() {
  try {
    const r = await fetch("/api/logs"); const j = await r.json();
    const ul = $("logList"); ul.innerHTML = "";
    if (!j.logs || j.logs.length === 0) { ul.innerHTML = "<li class='muted small'>まだ記録がありません</li>"; return; }
    j.logs.forEach(l => {
      const li = document.createElement("li");
      const kb = (l.size / 1024).toFixed(1);
      li.innerHTML = "<a href='/api/logs/download?name=" + encodeURIComponent(l.name) +
        "'>⬇ " + l.name + "</a> <span class='sz'>" + kb + " KB</span>";
      ul.appendChild(li);
    });
  } catch (e) { /* ignore */ }
}

// ============ 起動 ============
connectStream();
selectRole(localStorage.getItem("netqm-role") || "receiver");
