(function () {
  const tg = window.Telegram && window.Telegram.WebApp;
  if (tg) {
    try {
      tg.ready();
      tg.expand();
    } catch (_) {}
  }

  let scanInFlight = false;

  function ensureStatusBox() {
    let box = document.getElementById("scanStatusBox");
    if (box) return box;

    box = document.createElement("div");
    box.id = "scanStatusBox";
    box.style.cssText =
      "margin:10px 0;padding:10px 12px;border-radius:10px;background:#161b2b;color:#dce3ff;font-size:13px;line-height:1.4;border:1px solid #2b3554;word-break:break-word;";
    box.textContent = "Готов к сканированию";

    const anchor = document.querySelector("header, .header, .top-bar, .hero") || document.body.firstElementChild;
    if (anchor && anchor.parentNode) {
      anchor.insertAdjacentElement("afterend", box);
    } else {
      document.body.appendChild(box);
    }
    return box;
  }

  function setStat(label, value) {
    const target = label.toUpperCase();
    for (const el of document.querySelectorAll("*")) {
      if (el.children.length === 0 && (el.textContent || "").trim().toUpperCase() === target) {
        const next = el.nextElementSibling;
        if (next) {
          next.textContent = String(value);
          return;
        }
      }
    }
  }

  async function refreshDashboard(quiet = false) {
    const box = ensureStatusBox();
    try {
      const ts = Date.now();
      const [sumRes, evRes] = await Promise.all([
        fetch(`/api/summary?_=${ts}`, { cache: "no-store" }),
        fetch(`/api/events?status=ALL&limit=30&_=${ts}`, { cache: "no-store" }),
      ]);
      if (sumRes.ok) {
        const sum = await sumRes.json();
        if (typeof window.renderSummary === "function") {
          window.renderSummary(sum);
        } else {
          if (sum.sent !== undefined) setStat("ОТПРАВЛЕНО", sum.sent);
          if (sum.rejected !== undefined) setStat("ОТСЕЯНО ВЕТО", sum.rejected);
          if (sum.avg_confidence !== undefined) setStat("СР. УВЕРЕННОСТЬ", `${sum.avg_confidence}%`);
          if (sum.avg_rr !== undefined) setStat("СР. R:R (TP2)", `1:${sum.avg_rr}`);
        }
      }
      if (evRes.ok) {
        const ev = await evRes.json();
        if (typeof window.renderEvents === "function") {
          window.renderEvents(ev);
        }
      }
      if (!quiet && !scanInFlight) {
        box.textContent = "Данные обновлены";
      }
    } catch (err) {
      if (!quiet) {
        box.textContent = `Ошибка обновления: ${err && err.message ? err.message : err}`;
      }
    }
  }

  async function pollStatus(box) {
    const deadline = Date.now() + 10 * 60 * 1000;
    while (Date.now() < deadline) {
      await new Promise((r) => setTimeout(r, 1500));
      try {
        const res = await fetch(`/api/scan/status?_=${Date.now()}`, { cache: "no-store" });
        if (!res.ok) return null;
        const st = await res.json();
        const pct = typeof st.pct === "number" ? `${st.pct}% · ` : "";
        box.textContent = `${pct}${st.message || "Сканирую..."}`;
        if (!st.running) return st;
      } catch (_) {
        return null;
      }
    }
    return null;
  }

  async function startScan() {
    if (scanInFlight) return;
    scanInFlight = true;
    const box = ensureStatusBox();

    const stages = [
      [10, "Запуск фонового сканера (до 120 пар)..."],
      [25, "Сбор ликвидных и волатильных фьючерсов..."],
      [50, "Анализ свечей, стакана и фандинга..."],
      [78, "Макро, новости и 20-слойный скоринг..."],
    ];
    let i = 0;
    box.textContent = "5% · Отправляю запрос /api/scan...";
    const timer = setInterval(() => {
      if (i < stages.length) {
        const [pct, text] = stages[i++];
        box.textContent = `${pct}% · ${text}`;
      }
    }, 1000);

    try {
      let res = await fetch("/api/scan?send_tg=true", { method: "POST", cache: "no-store" });
      if (res.status === 404 || res.status === 405) {
        res = await fetch("/scan?send_tg=true", { method: "POST", cache: "no-store" });
      }

      const raw = await res.text();
      let data = {};
      try {
        data = JSON.parse(raw);
      } catch (_) {
        data = { detail: raw.slice(0, 200) };
      }

      if (res.status === 202 || data.started || data.running) {
        const finalState = await pollStatus(box);
        clearInterval(timer);
        if (finalState) {
          const top = Array.isArray(finalState.top_5) && finalState.top_5[0]
            ? ` · Лидер: ${finalState.top_5[0].symbol} (${finalState.top_5[0].confidence}%)`
            : "";
          box.textContent = `100% · ${finalState.message || "Готово"}${top}`;
        }
      } else {
        clearInterval(timer);
        if (!res.ok) {
          box.textContent = `API ${res.status}: ${data.detail || data.message || "ошибка скана"}`;
        } else {
          const top = Array.isArray(data.top_5) && data.top_5[0]
            ? `Лидер: ${data.top_5[0].symbol} (${data.top_5[0].confidence}%)`
            : (data.symbol ? `Лидер: ${data.symbol} (${data.confidence || 0}%)` : (data.message || "Готово"));
          box.textContent = `100% · ${top}`;
        }
      }
    } catch (err) {
      clearInterval(timer);
      box.textContent = `Ошибка сети: ${err && err.message ? err.message : err}`;
    } finally {
      scanInFlight = false;
      await refreshDashboard(true);
    }
  }

  document.addEventListener("click", (e) => {
    const btn = e.target && e.target.closest ? e.target.closest("button, [role='button'], a") : null;
    if (!btn) return;
    const txt = (btn.textContent || "").toLowerCase();
    if (txt.includes("сканир")) {
      e.preventDefault();
      startScan();
    } else if (txt.includes("обнов")) {
      e.preventDefault();
      refreshDashboard(false);
    }
  }, true);

  window.addEventListener("error", (e) => {
    const box = ensureStatusBox();
    box.textContent = `JS error: ${e.message || "unknown"}`;
  });

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => {
      ensureStatusBox();
      refreshDashboard(true);
    });
  } else {
    ensureStatusBox();
    refreshDashboard(true);
  }
})();
