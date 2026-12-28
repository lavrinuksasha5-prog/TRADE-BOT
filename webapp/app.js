(function () {
  const tg = window.Telegram && window.Telegram.WebApp;
  if (tg) {
    try {
      tg.ready();
      tg.expand();
    } catch (_) {}
  }

  function ensureStatusBox() {
    let box = document.getElementById("scanStatusBox");
    if (box) return box;

    box = document.createElement("div");
    box.id = "scanStatusBox";
    box.style.cssText =
      "margin:10px 0;padding:10px 12px;border-radius:10px;background:#161b2b;color:#dce3ff;font-size:13px;line-height:1.4;border:1px solid #2b3554;word-break:break-word;";
    box.textContent = "Готов к сканированию";

    const header = document.querySelector("header, .header, .top-bar, .hero");
    if (header && header.parentNode) {
      header.insertAdjacentElement("afterend", box);
    } else if (document.body.firstElementChild) {
      document.body.firstElementChild.insertAdjacentElement("afterend", box);
    } else {
      document.body.appendChild(box);
    }
    return box;
  }

  function setTextByLabel(labels, value) {
    const els = Array.from(document.querySelectorAll("*"));
    for (const el of els) {
      if (el.children.length > 0) continue;
      const t = (el.textContent || "").trim().toUpperCase();
      if (labels.includes(t) && el.nextElementSibling) {
        el.nextElementSibling.textContent = String(value);
        return;
      }
    }
  }

  function renderFallbackSummary(data) {
    if (!data || typeof data !== "object") return;
    if (typeof data.sent !== "undefined") setTextByLabel(["ОТПРАВЛЕНО"], data.sent);
    if (typeof data.rejected !== "undefined") setTextByLabel(["ОТСЕЯНО ВЕТО"], data.rejected);
    if (typeof data.avg_confidence !== "undefined") setTextByLabel(["СР. УВЕРЕННОСТЬ"], `${data.avg_confidence}%`);
    if (typeof data.avg_rr !== "undefined") setTextByLabel(["СР. R:R (TP2)"], `1:${data.avg_rr}`);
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
          renderFallbackSummary(sum);
        }
      }
      if (evRes.ok) {
        const ev = await evRes.json();
        if (typeof window.renderEvents === "function") {
          window.renderEvents(ev);
        }
      }
      if (!quiet && box.textContent === "Готов к сканированию") {
        box.textContent = "Данные обновлены · жми «Сканировать рынок»";
      }
    } catch (err) {
      if (!quiet) {
        box.textContent = `Ошибка обновления: ${err && err.message ? err.message : err}`;
      }
    }
  }

  async function pollScanStatus(box, timeoutMs = 180000) {
    const start = Date.now();
    while (Date.now() - start < timeoutMs) {
      await new Promise((r) => setTimeout(r, 1500));
      try {
        const res = await fetch(`/api/scan/status?_=${Date.now()}`, { cache: "no-store" });
        if (!res.ok) return null;
        const st = await res.json();
        const pct = typeof st.pct === "number" ? `${st.pct}% · ` : "";
        box.textContent = `${pct}${st.message || "Сканирование..."}`;
        if (!st.running) return st;
      } catch (_) {
        return null;
      }
    }
    return null;
  }

  async function handleScan(btn) {
    const box = ensureStatusBox();
    if (btn) btn.disabled = true;

    let pct = 5;
    const stages = [
      [15, "Загрузка контекста BTC и списка фьючерсов..."],
      [35, "Параллельный анализ графиков и стакана..."],
      [62, "Проверка макро, новостей и деривативов..."],
      [85, "20-слойный скоринг и сбор топ-5..."],
    ];
    let i = 0;
    box.textContent = `${pct}% · Запуск сканирования...`;
    const timer = setInterval(() => {
      if (i < stages.length) {
        [pct, text] = stages[i++];
        box.textContent = `${pct}% · ${text}`;
      }
    }, 900);

    try {
      const res = await fetch("/api/scan?send_tg=true", {
        method: "POST",
        cache: "no-store",
      });
      const raw = await res.text();
      let data = {};
      try {
        data = JSON.parse(raw);
      } catch (_) {
        data = { detail: raw.slice(0, 200) };
      }

      if (res.status === 202 || data.started || data.running) {
        const finalState = await pollScanStatus(box);
        clearInterval(timer);
        if (finalState) {
          box.textContent = `100% · ${finalState.message || "Скан завершён"}`;
        }
      } else {
        clearInterval(timer);
        if (!res.ok) {
          box.textContent = `Ошибка ${res.status}: ${data.detail || "сбой /api/scan"}`;
        } else if (data.found || data.symbol) {
          const conf = data.confidence ?? "";
          box.textContent = `100% · Лидер: ${data.symbol} ${conf !== "" ? `(${conf}%)` : ""}`;
        } else {
          box.textContent = `100% · ${data.message || "Скан завершён, сетапов нет"}`;
        }
      }
    } catch (err) {
      clearInterval(timer);
      box.textContent = `Ошибка сети: ${err && err.message ? err.message : err}`;
    } finally {
      if (btn) btn.disabled = false;
      await refreshDashboard(true);
    }
  }

  function bindUI() {
    const buttons = Array.from(document.querySelectorAll("button, [role='button']"));
    for (const btn of buttons) {
      if (btn.dataset.radarBound === "1") continue;
      const text = (btn.textContent || "").toLowerCase();
      if (text.includes("сканир")) {
        btn.dataset.radarBound = "1";
        btn.addEventListener("click", (e) => {
          e.preventDefault();
          e.stopPropagation();
          handleScan(btn);
        });
      } else if (text.includes("обнов")) {
        btn.dataset.radarBound = "1";
        btn.addEventListener("click", (e) => {
          e.preventDefault();
          e.stopPropagation();
          refreshDashboard(false);
        });
      }
    }
  }

  function init() {
    ensureStatusBox();
    bindUI();
    refreshDashboard(true);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
