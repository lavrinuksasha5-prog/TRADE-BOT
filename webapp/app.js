const tg = window.Telegram?.WebApp;
if (tg) {
  tg.ready();
  tg.expand();
}

let currentStatus = "ALL";

function fmtTime(ts) {
  return new Date(ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

async function loadAll() {
  const [sumRes, evRes] = await Promise.all([
    fetch("/api/summary"),
    fetch(`/api/events?status=${encodeURIComponent(currentStatus)}&limit=30`),
  ]);
  const sum = await sumRes.json();
  const evs = await evRes.json();

  document.getElementById("kSent").textContent = sum.sent ?? 0;
  document.getElementById("kRej").textContent = sum.rejected ?? 0;
  document.getElementById("kConf").textContent = `${sum.avg_confidence ?? 0}%`;
  document.getElementById("kRr").textContent = `1:${sum.avg_rr ?? 0}`;

  const vetosEl = document.getElementById("vetos");
  vetosEl.innerHTML = (sum.veto_breakdown || []).length
    ? sum.veto_breakdown.map(v => `<div class="veto-chip">${v.reason}: <b>${v.count}</b></div>`).join("")
    : `<div class="sub">Пока нет отказов в журнале</div>`;

  const feedEl = document.getElementById("feed");
  feedEl.innerHTML = evs.length
    ? evs.map(e => `
        <div class="card">
          <div>
            <span class="sym">${e.symbol}</span>
            <span class="badge ${e.side}">${e.side}</span>
            <div class="meta">${fmtTime(e.ts)} · ${e.entry_type} · ${e.reason_code}</div>
          </div>
          <div class="right">
            <div class="conf">${e.confidence}%</div>
            <div class="status">${e.status} · R:R 1:${e.rr_net}</div>
          </div>
        </div>
      `).join("")
    : `<div class="sub">Событий по фильтру пока нет</div>`;
}

async function scanMarket() {
  const btn = document.getElementById("scanBtn");
  const box = document.getElementById("scanResultBox");
  btn.textContent = "Сканирую...";
  box.style.display = "block";
  box.innerHTML = `<div class="sub">Прогоняю рынок по 20 слоям...</div>`;

  try {
    const res = await fetch("/api/scan?send_tg=true", { method: "POST" });
    const data = await res.json();
    if (!data.found) {
      box.innerHTML = `<div class="sub">${data.message || "Подходящего сетапа нет"}</div>`;
    } else {
      const tps = (data.tps || []).join(", ");
      box.innerHTML = `
        <div class="panel-head">
          <div>
            <span class="sym">${data.symbol}</span>
            <span class="badge ${data.side}">${data.side}</span>
          </div>
          <div class="conf">${data.confidence}% (${data.layers_passed}/${data.layers_total})</div>
        </div>
        <div class="meta">Вход: <b>${data.entry_type}</b> · R:R 1:${data.rr_net} · SL: <code>${data.sl}</code></div>
        <div class="meta">Цели: <code>${tps}</code></div>
        <div class="meta" style="margin-top:6px;">${data.explanation}</div>
        <div class="meta">${data.sent_to_tg ? "Отправлено в Telegram (2 сообщения + схема)" : "В TG не отправлено (проверь BOT_TOKEN/CHAT_ID)"}</div>
      `;
    }
    await loadAll();
  } catch (e) {
    box.innerHTML = `<div class="sub">Ошибка сканирования: ${e.message}</div>`;
  } finally {
    btn.textContent = "Сканировать рынок";
  }
}

document.querySelectorAll(".tab").forEach(btn => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    currentStatus = btn.dataset.status;
    loadAll();
  });
});

document.getElementById("refreshBtn").addEventListener("click", loadAll);
document.getElementById("scanBtn").addEventListener("click", scanMarket);
loadAll();
setInterval(loadAll, 15000);
