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

document.querySelectorAll(".tab").forEach(btn => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    currentStatus = btn.dataset.status;
    loadAll();
  });
});

document.getElementById("refreshBtn").addEventListener("click", loadAll);
loadAll();
setInterval(loadAll, 15000);
