(function () {
  const tg = window.Telegram && window.Telegram.WebApp;
  if (tg) {
    tg.ready();
    tg.expand();
  }

  function getOrCreateStatusBox() {
    let box = document.getElementById("scanStatus") || document.querySelector("[data-scan-status]");
    if (box) return box;
    const header = document.querySelector("header, .header, .top, body > div > div");
    box = document.createElement("div");
    box.id = "scanStatus";
    box.style.cssText =
      "margin:10px 0;padding:10px 12px;border-radius:10px;background:#171a26;color:#d6dcf5;font-size:13px;border:1px solid #2a3047;";
    box.textContent = "Готов к сканированию";
    if (header && header.parentNode) {
      header.parentNode.insertBefore(box, header.nextSibling);
    } else {
      document.body.prepend(box);
    }
    return box;
  }

  async function refreshDashboard() {
    try {
      const [sumRes, evRes] = await Promise.all([
        fetch("/api/summary?_=" + Date.now()),
        fetch("/api/events?status=ALL&limit=30&_=" + Date.now()),
      ]);
      if (sumRes.ok) {
        const sum = await sumRes.json();
        if (typeof window.renderSummary === "function") window.renderSummary(sum);
      }
      if (evRes.ok) {
        const ev = await evRes.json();
        if (typeof window.renderEvents === "function") window.renderEvents(ev);
      }
    } catch (_) {}
  }

  async function handleScanClick(btn) {
    const statusBox = getOrCreateStatusBox();
    if (btn) btn.disabled = true;

    const stages = [
      [12, "Загрузка контекста BTC (1H)..."],
      [32, "Сканирование ETH / SOL / BNB / XRP..."],
      [58, "Проверка ордербука, спреда и фандинга..."],
      [82, "Расчёт R:R и 20-слойного скоринга..."],
    ];
    let i = 0;
    statusBox.textContent = "5% · Запуск сканера...";
    const timer = setInterval(() => {
      if (i < stages.length) {
        const [pct, text] = stages[i++];
        statusBox.textContent = `${pct}% · ${text}`;
      }
    }, 600);

    try {
      const res = await fetch("/api/scan?send_tg=true", { method: "POST" });
      const raw = await res.text();
      let data = {};
      try {
        data = JSON.parse(raw);
      } catch (_) {
        data = { detail: raw.slice(0, 200) };
      }
      clearInterval(timer);

      if (!res.ok) {
        statusBox.textContent = `Ошибка ${res.status}: ${data.detail || "сбой сканирования"}`;
      } else if (data.found) {
        statusBox.textContent = `100% · Найден сетап: ${data.symbol || ""} (${data.confidence || 0}%)`;
      } else {
        statusBox.textContent = `100% · ${data.message || "Подходящего сетапа нет (отсеяно вето/порогом)"}`;
      }
    } catch (err) {
      clearInterval(timer);
      statusBox.textContent = `Ошибка запроса: ${err && err.message ? err.message : err}`;
    } finally {
      if (btn) btn.disabled = false;
      await refreshDashboard();
    }
  }

  function bindButtons() {
    const buttons = Array.from(document.querySelectorAll("button"));
    for (const btn of buttons) {
      if (btn.dataset.boundScan) continue;
      const t = (btn.textContent || "").toLowerCase();
      if (t.includes("сканир")) {
        btn.dataset.boundScan = "1";
        btn.addEventListener("click", (e) => {
          e.preventDefault();
          handleScanClick(btn);
        });
      } else if (t.includes("обнов")) {
        btn.dataset.boundScan = "1";
        btn.addEventListener("click", (e) => {
          e.preventDefault();
          refreshDashboard();
        });
      }
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => {
      bindButtons();
      refreshDashboard();
    });
  } else {
    bindButtons();
    refreshDashboard();
  }
})();
