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
  // 静的データを一括ロードして 1 回だけ描画 (CSV ビューア用)
  setAll(times, dataByKey) {
    this.times = times.slice();
    this.series.forEach(s => { this.data[s.key] = (dataByKey[s.key] || []).slice(); });
    this.draw();
  }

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
  $("roleViewer").classList.toggle("active", role === "viewer");
  $("panelReceiver").classList.toggle("active", role === "receiver");
  $("panelSender").classList.toggle("active", role === "sender");
  $("panelViewer").classList.toggle("active", role === "viewer");
  localStorage.setItem("netqm-role", role);
  if (role === "sender") refreshLogs();
  if (role === "viewer") refreshViewerLogs();
  redrawAll();
}
$("roleReceiver").addEventListener("click", () => selectRole("receiver"));
$("roleSender").addEventListener("click", () => selectRole("sender"));
$("roleViewer").addEventListener("click", () => selectRole("viewer"));
$("roleReceiver").addEventListener("keydown", e => { if (e.key === "Enter") selectRole("receiver"); });
$("roleSender").addEventListener("keydown", e => { if (e.key === "Enter") selectRole("sender"); });
$("roleViewer").addEventListener("keydown", e => { if (e.key === "Enter") selectRole("viewer"); });

// ============ チャート生成 ============
const chRx = new LineChart($("chRx"), { series: [{ key: "v", colorVar: "--s-blue", label: "受信" }], unit: " Mbps", decimals: 2 });
const chThr = new LineChart($("chThr"), {
  series: [{ key: "v", colorVar: "--s-blue", label: "スループット" }],
  unit: " Mbps", decimals: 2, targetVar: "--s-red"
});
const chRtt = new LineChart($("chRtt"), { series: [{ key: "v", colorVar: "--s-orange", label: "RTT" }], unit: " ms", decimals: 2 });
const chJit = new LineChart($("chJit"), { series: [{ key: "v", colorVar: "--s-aqua", label: "ジッタ" }], unit: " ms", decimals: 3 });
const chLoss = new LineChart($("chLoss"), { series: [{ key: "v", colorVar: "--s-red", label: "損失" }], unit: " %", decimals: 2 });
const chRssi = new LineChart($("chRssi"), {
  series: [{ key: "l", colorVar: "--s-violet", label: "自局" }, { key: "r", colorVar: "--s-magenta", label: "相手" }],
  unit: " dBm", decimals: 1, yMin0: false
});
// 記録ビュー用チャート (全データを表示するので maxPoints を大きく)
const BIG = 1000000;
const chVThr = new LineChart($("chVThr"), {
  series: [{ key: "v", colorVar: "--s-blue", label: "スループット" }],
  unit: " Mbps", decimals: 2, targetVar: "--s-red", maxPoints: BIG });
const chVRtt = new LineChart($("chVRtt"), { series: [{ key: "v", colorVar: "--s-orange", label: "RTT" }], unit: " ms", decimals: 2, maxPoints: BIG });
const chVJit = new LineChart($("chVJit"), { series: [{ key: "v", colorVar: "--s-aqua", label: "ジッタ" }], unit: " ms", decimals: 3, maxPoints: BIG });
const chVLoss = new LineChart($("chVLoss"), { series: [{ key: "v", colorVar: "--s-red", label: "損失" }], unit: " %", decimals: 2, maxPoints: BIG });
const chVRssi = new LineChart($("chVRssi"), {
  series: [{ key: "l", colorVar: "--s-violet", label: "自局" }, { key: "r", colorVar: "--s-magenta", label: "相手" }],
  unit: " dBm", decimals: 1, yMin0: false, maxPoints: BIG });

const allCharts = [chRx, chThr, chRtt, chJit, chLoss, chRssi, chVThr, chVRtt, chVJit, chVLoss, chVRssi];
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
  if (m.version) {
    $("verBadge").textContent = "v" + m.version + " / " + (m.proto || "?");
  }
  if (m.receiver) { onRxState(m.receiver); }
  if (m.sender && m.sender.running) {
    setTxRunning(true);
    if (m.sender.config) $("txTarget").textContent = m.sender.config.host + ":" + m.sender.config.port;
  } else { setTxRunning(false); }
}

const DIR_LABEL = { UL: "上り", DL: "下り", RT: "往復" };

// ---- 送信(測定)側イベント ----
function onMetrics(m) {
  $("mRecv").textContent = fmt(m.throughput_mbps);
  $("mRtt").textContent = fmt(m.rtt_avg_ms);
  $("mJit").textContent = fmt(m.jitter_ms, 3);
  $("mLoss").textContent = fmt(m.loss_pct);
  $("mRssiL").textContent = m.rssi_local_dbm === null || m.rssi_local_dbm === undefined ? "N/A" : fmt(m.rssi_local_dbm, 1);
  $("mRssiR").textContent = m.rssi_remote_dbm === null || m.rssi_remote_dbm === undefined ? "N/A" : fmt(m.rssi_remote_dbm, 1);
  $("txElapsed").textContent = m.elapsed_s;
  if (m.direction) {
    const dl = DIR_LABEL[m.direction] || m.direction;
    $("mThrLabel").textContent = dl + " スループット";
    $("txDirLabel").textContent = dl;
  }

  const t = m.timestamp ? m.timestamp.split(" ").pop() : "";
  chThr.setTarget(m.target_mbps);
  chThr.push(t, { v: m.throughput_mbps });
  chRtt.push(t, { v: m.rtt_avg_ms });
  chJit.push(t, { v: m.jitter_ms });
  chLoss.push(t, { v: m.loss_pct });
  chRssi.push(t, { l: m.rssi_local_dbm, r: m.rssi_remote_dbm });
  $("curThr").textContent = fmt(m.throughput_mbps) + " Mbps";
  $("curRtt").textContent = fmt(m.rtt_avg_ms) + " ms";
  $("curJit").textContent = fmt(m.jitter_ms, 3) + " ms";
  $("curLoss").textContent = fmt(m.loss_pct) + " %";
  $("curRssi").textContent = (m.rssi_local_dbm === null || m.rssi_local_dbm === undefined ? "N/A" : fmt(m.rssi_local_dbm, 1) + " dBm");

  // 耐久判定 (目標>0のとき)
  if (m.target_mbps && m.target_mbps > 0 && m.verdict) {
    const el = $("txVerdict"); el.hidden = false;
    const pass = m.verdict === "OK";
    el.className = "verdict " + (pass ? "pass" : "fail");
    el.innerHTML = "耐久判定 <span class='badge'>" + (pass ? "OK 耐えられる" : "NG 未達") + "</span>";
  }

  // 到達性の警告 (2秒経っても相手から一切応答がない)
  const warn = $("txWarn");
  if (m.reachable === false && m.elapsed_s >= 2) {
    warn.hidden = false;
    warn.textContent = "⚠ 相手拠点から応答がありません。次を確認してください：" +
      "①受信拠点が「受信待受 開始」になっているか ②宛先IP/ポートが正しいか " +
      "③受信拠点のファイアウォールでUDPポートが開いているか " +
      "④両拠点のnetqmが同じバージョンか（更新後は受信側も再起動）。";
  } else if (m.reachable === true) {
    warn.hidden = true;
  }
}

function onTxState(m) {
  if (m.running) {
    setTxRunning(true);
    if (m.config) {
      $("txTarget").textContent = m.config.host + ":" + m.config.port;
      if (m.config.direction) {
        const dl = DIR_LABEL[m.config.direction.toUpperCase()] || m.config.direction;
        $("txDirLabel").textContent = dl;
        $("mThrLabel").textContent = dl + " スループット";
      }
    }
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
  $("rxRssi").textContent = m.rssi_dbm === null || m.rssi_dbm === undefined ? "N/A" : fmt(m.rssi_dbm, 1);
  $("rxPeer").textContent = m.peer || "-";
  chRx.push(m.timestamp || "", { v: m.rx_mbps });
  $("rxMbpsCur").textContent = fmt(m.rx_mbps) + " Mbps";

  // バージョン不一致/不明パケットの警告
  const warn = $("rxWarn");
  const from = m.foreign_peer ? "（送信元 " + m.foreign_peer + "）" : "";
  if (m.old_proto) {
    warn.hidden = false;
    warn.textContent = "⚠ 旧バージョン(NQMP)のパケットを受信しています" + from + "。" +
      "この送信元がまだ旧コードを実行しています。上のバージョン表示を両拠点で見比べ、" +
      "旧い側で最新コードに更新のうえ __pycache__ を削除して再起動してください。";
  } else if (m.foreign_pps && m.foreign_pps > 0) {
    warn.hidden = false;
    warn.textContent = "⚠ netqm 以外／バージョン違いのパケットを受信しています（" +
      Math.round(m.foreign_pps) + " pps）" + from + "。両拠点のバージョンとポート設定を確認してください。";
  } else {
    warn.hidden = true;
  }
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
$("rxStop").addEventListener("click", async () => { await post("/api/receiver/stop"); setTimeout(refreshStatus, 300); });

$("txStart").addEventListener("click", async () => {
  $("txErr").hidden = true;
  const host = $("txHost").value.trim();
  if (!host) { $("txErr").hidden = false; $("txErr").textContent = "宛先IPを入力してください"; return; }
  const cfg = {
    host, port: Number($("txPort").value),
    direction: $("txDir").value,
    target_mbps: Number($("txTargetMbps").value),
    packet_size: Number($("txPacket").value),
    continuous: $("txContinuous").checked,
    duration_s: Number($("txDuration").value),
    note: $("txNote").value.trim()
  };
  const res = await post("/api/sender/start", cfg);
  if (res.ok === false) { $("txErr").hidden = false; $("txErr").textContent = res.error || "測定開始に失敗しました"; }
});
$("txStop").addEventListener("click", async () => { await post("/api/sender/stop"); setTimeout(refreshStatus, 300); });

// ============ CSV ログ一覧 ============
async function refreshLogs() {
  try {
    const r = await fetch("/api/logs"); const j = await r.json();
    const ul = $("logList"); ul.innerHTML = "";
    if (!j.logs || j.logs.length === 0) { ul.innerHTML = "<li class='muted small'>まだ記録がありません</li>"; return; }
    j.logs.forEach(l => {
      const li = document.createElement("li");
      const kb = (l.size / 1024).toFixed(1);
      const dl = document.createElement("a");
      dl.href = "/api/logs/download?name=" + encodeURIComponent(l.name);
      dl.textContent = "⬇ " + l.name;
      const sz = document.createElement("span"); sz.className = "sz"; sz.textContent = kb + " KB";
      const sp = document.createElement("span"); sp.className = "spacer";
      const view = document.createElement("a"); view.className = "view-link"; view.textContent = "📊 表示";
      view.addEventListener("click", () => viewServerLog(l.name));
      li.append(dl, sz, sp, view);
      ul.appendChild(li);
    });
  } catch (e) { /* ignore */ }
}

// ============ CSV 記録ビュー ============
// 保存ログ一覧をプルダウンへ
async function refreshViewerLogs() {
  try {
    const r = await fetch("/api/logs"); const j = await r.json();
    const sel = $("vSelect");
    const cur = sel.value;
    sel.innerHTML = "<option value=''>— 選択してください —</option>";
    (j.logs || []).forEach(l => {
      const o = document.createElement("option");
      o.value = l.name; o.textContent = l.name + "  (" + (l.size / 1024).toFixed(1) + " KB)";
      sel.appendChild(o);
    });
    if (cur) sel.value = cur;
  } catch (e) { /* ignore */ }
}

// 2 段ヘッダ(日本語 + キー)や単一ヘッダの CSV を解析して行オブジェクト配列に
function parseCsv(text) {
  if (text.charCodeAt(0) === 0xFEFF) text = text.slice(1); // BOM 除去
  const lines = text.split(/\r?\n/).filter(l => l.trim() !== "");
  if (lines.length === 0) return [];
  const splitRow = (l) => l.split(",").map(c => c.trim());
  // キー行を探す (elapsed_s か recv_mbps を含む行)。無ければ先頭行をキーに。
  let headerIdx = 0;
  for (let i = 0; i < Math.min(3, lines.length); i++) {
    if (/(^|,)\s*(elapsed_s|throughput_mbps|recv_mbps|rtt_avg_ms)\s*(,|$)/.test(lines[i])) { headerIdx = i; break; }
  }
  const keys = splitRow(lines[headerIdx]);
  const numeric = new Set(["elapsed_s", "throughput_mbps", "send_mbps", "recv_mbps",
    "target_mbps", "rtt_avg_ms", "rtt_min_ms", "rtt_max_ms", "rtt_jitter_ms",
    "jitter_ms", "loss_pct", "sent_pkts", "recv_pkts",
    "rssi_local_dbm", "rssi_remote_dbm"]);
  const rows = [];
  for (let i = headerIdx + 1; i < lines.length; i++) {
    const cells = splitRow(lines[i]);
    const obj = {};
    keys.forEach((k, idx) => {
      let v = cells[idx];
      if (v === undefined) v = "";
      if (numeric.has(k)) obj[k] = (v === "" ? null : Number(v));
      else obj[k] = v;
    });
    rows.push(obj);
  }
  return rows;
}

function avgOf(arr) {
  const v = arr.filter(x => x !== null && x !== undefined && !Number.isNaN(x));
  if (!v.length) return null;
  return v.reduce((a, b) => a + b, 0) / v.length;
}
function maxOf(arr) {
  const v = arr.filter(x => x !== null && x !== undefined && !Number.isNaN(x));
  if (!v.length) return null;
  return Math.max(...v);
}

function renderViewer(rows, sourceName) {
  if (!rows || rows.length === 0) { showViewerErr("データ行がありません。CSVの内容を確認してください。"); return; }
  $("vErr").hidden = true;
  const col = (k) => rows.map(r => r[k]);
  const hasKey = (k) => rows.some(r => r[k] !== undefined);
  if (!hasKey("throughput_mbps") && !hasKey("recv_mbps") && !hasKey("rtt_avg_ms")) {
    showViewerErr("netqm 形式のCSVではないようです（throughput_mbps などの列が見つかりません）。");
    return;
  }
  // 新形式(throughput_mbps) / 旧形式(recv_mbps) どちらにも対応
  const thr = rows.map(r => (r.throughput_mbps !== undefined && r.throughput_mbps !== null)
    ? r.throughput_mbps : r.recv_mbps);
  const times = rows.map(r => (r.timestamp ? String(r.timestamp).split(" ").pop() : String(r.elapsed_s ?? "")));
  const target = rows.length ? rows[0].target_mbps : 0;

  chVThr.setTarget(target);
  chVThr.setAll(times, { v: thr });
  chVRtt.setAll(times, { v: col("rtt_avg_ms") });
  chVJit.setAll(times, { v: col("jitter_ms") });
  chVLoss.setAll(times, { v: col("loss_pct") });
  chVRssi.setAll(times, { l: col("rssi_local_dbm"), r: col("rssi_remote_dbm") });

  // サマリ
  $("vRecv").textContent = fmt(avgOf(thr));
  $("vRtt").textContent = fmt(avgOf(col("rtt_avg_ms")));
  $("vJit").textContent = fmt(avgOf(col("jitter_ms")), 3);
  $("vLoss").textContent = fmt(maxOf(col("loss_pct")));
  // 耐久達成率 (verdict 列の OK 割合)
  const verdicts = col("verdict").filter(v => v === "OK" || v === "NG");
  if (verdicts.length) {
    const ok = verdicts.filter(v => v === "OK").length;
    $("vPass").textContent = Math.round(ok / verdicts.length * 100);
  } else { $("vPass").textContent = "–"; }
  const dur = rows.length;
  const dirRaw = rows[0].direction;
  const dirLbl = dirRaw ? (DIR_LABEL[String(dirRaw).toUpperCase()] || dirRaw) : "";
  $("vDur").textContent = dur + " 秒 / " + (target ? ("目標 " + target + " Mbps") : "最大測定");
  $("vMeta").innerHTML = "ファイル: <b>" + (sourceName || "(ローカル)") + "</b>"
    + (dirLbl ? " ／ 方向 <b>" + dirLbl + "</b>" : "")
    + " ／ 記録点数 <b>" + dur + "</b>";
  $("vResult").hidden = false;
  // 表示直後にサイズ確定させて再描画
  requestAnimationFrame(() => [chVThr, chVRtt, chVJit, chVLoss, chVRssi].forEach(c => c.draw()));
}

function showViewerErr(msg) { const e = $("vErr"); e.hidden = false; e.textContent = msg; }

async function fetchAndRender(name) {
  try {
    const r = await fetch("/api/logs/download?name=" + encodeURIComponent(name));
    if (!r.ok) { showViewerErr("ファイルを取得できませんでした。"); return; }
    const text = await r.text();
    renderViewer(parseCsv(text), name);
  } catch (e) { showViewerErr("読み込みエラー: " + e.message); }
}

function viewServerLog(name) {
  selectRole("viewer");
  $("vSelect").value = name;
  fetchAndRender(name);
}

$("vRefresh").addEventListener("click", refreshViewerLogs);
$("vLoad").addEventListener("click", () => {
  const name = $("vSelect").value;
  if (!name) { showViewerErr("一覧からファイルを選択してください。"); return; }
  fetchAndRender(name);
});

// ローカルファイル読み込み
function readLocalFile(file) {
  if (!file) return;
  const reader = new FileReader();
  reader.onload = () => renderViewer(parseCsv(String(reader.result)), file.name);
  reader.onerror = () => showViewerErr("ファイルを読めませんでした。");
  reader.readAsText(file, "UTF-8");
}
$("vDrop").addEventListener("click", () => $("vFile").click());
$("vFile").addEventListener("change", (e) => readLocalFile(e.target.files[0]));
["dragover", "dragenter"].forEach(ev => $("vDrop").addEventListener(ev, (e) => {
  e.preventDefault(); $("vDrop").classList.add("drag");
}));
["dragleave", "drop"].forEach(ev => $("vDrop").addEventListener(ev, (e) => {
  e.preventDefault(); $("vDrop").classList.remove("drag");
}));
$("vDrop").addEventListener("drop", (e) => {
  if (e.dataTransfer.files && e.dataTransfer.files[0]) readLocalFile(e.dataTransfer.files[0]);
});

// ============ 状態の定期照合 ============
// SSE のイベントを取りこぼしても UI が「測定中」のまま固まらないよう、
// 3 秒ごとに /api/status と突き合わせて表示状態を復元する。
async function refreshStatus() {
  try {
    const r = await fetch("/api/status");
    if (r.ok) applyStatus(await r.json());
  } catch (e) { /* ignore */ }
}
setInterval(refreshStatus, 3000);

// ============ 起動 ============
connectStream();
selectRole(localStorage.getItem("netqm-role") || "receiver");
refreshStatus();
