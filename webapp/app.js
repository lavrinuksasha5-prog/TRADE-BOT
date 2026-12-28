(function () {
  const tg = window.Telegram && window.Telegram.WebApp;
  if (tg) {
    try {
      tg.ready();
      tg.expand();
    } catch (_) {}
  }

  let currentStatus = "ALL";
  let scanInFlight = false;
  let pollTimer = null;

  const $ = (id) => document.getElementById(id);

  function setStatus(text) {
    const box = $("scanStatusBox");
    if (box) {
      box.textContent = String(text || "");
    }
  }

  function renderSummary(data) {
    if (!data || typeof data !== "object") return;
    if ($("stat-sent")) $("stat-sent").textContent = String(data.sent ?? 0);
    if ($("stat-rejected")) $("stat-rejected").textContent = String(data.rejected ?? 0);
    if ($("stat-conf")) $("stat-conf").textContent = `${data.avg_confidence ?? 0}%`;
    if ($("stat-rr")) $("stat-rr").textContent = `1:${data.avg_rr ?? 0}`;
  }

  function renderTop5(items) {
    const root = $("top5-list");
    if (!root) return;
    if (!Array.isArray(items) || items.length === 0) {
      root.textContent = "Пока пусто — нажми «Сканировать рынок».";
      return;
    }
    root.innerHTML = items
      .slice(0, 5)
      .map((c, idx) => {
        const rank = c.rank ?? idx + 1;
        const badge = c.approved ? "SENT" : (c.reason_code || "CANDIDATE");
        return `
          <div class="top5-item">
            <div><strong>#${rank} ${c.symbol || ""}</strong> · ${c.side || ""}</div>
            <div>${Number(c.confidence || 0).toFixed(1)}% · R:R 1:${c.rr_net ?? 0} · <span>${badge}</span></div>
          </div>
        `;
      })
      .join("");
  }

  function renderEvents(rows) {
    const root = $("events-list");
    if (!root) return;
    if (!Array.isArray(rows) || rows.length === 0) {
      root.textContent = "Событий пока нет.";
      return;
    }
    root.innerHTML = rows
      .map((r) => {
        const dt = r.ts ? new Date(Number(r.ts) * 1000).toLocaleTimeString() : "";
        return `
          <div class="event-row">
            <div><strong>${r.symbol || ""}</strong> ${r.side || ""} · <span class="tag">${r.status || ""}</span></div>
            <div class="event-meta">${Number(r.confidence || 0).toFixed(1)}% · R:R ${r.rr ?? 0} · ${r.reason_code || ""} · ${dt}</div>
          </div>
        `;
      })
      .join("");
  }

  async function refreshAll(quiet = false) {
    try {
      const ts = Date.now();
      const [sumRes, evRes, stRes] = await Promise.all([
        fetch(`/api/summary?_=${ts}`, { cache: "no-store" }),
        fetch(`/api/events?status=${encodeURIComponent(currentStatus)}&limit=30&_=${ts}`, { cache: "no-store" }),
        fetch(`/api/scan/status?_=${ts}`, { cache: "no-store" }),
      ]);

      if (sumRes.ok) renderSummary(await sumRes.json());
      if (evRes.ok) renderEvents(await evRes.json());
      if (stRes.ok) {
        const st = await stRes.json();
        if (Array.isArray(st.top_5) && st.top_5.length) renderTop5(st.top_5);
        if (st.running) {
          scanInFlight = true;
          setStatus(`${st.pct ?? 0}% · ${st.message || "Сканирование..."}`);
          ensurePolling();
        } else if (!quiet && st.message) {
          setStatus(st.message);
        }
      }
    } catch (err) {
      if (!quiet) setStatus(`Ошибка обновления: ${err && err.message ? err.message : err}`);
    }
  }

  function stopPolling() {
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  function ensurePolling() {
    if (pollTimer) return;
    pollTimer = setInterval(async () => {
      try {
        const res = await fetch(`/api/scan/status?_=${Date.now()}`, { cache: "no-store" });
        if (!res.ok) return;
        const st = await res.json();
        setStatus(`${st.pct ?? 0}% · ${st.message || "Сканирую..."}`);
        if (Array.isArray(st.top_5) && st.top_5.length) renderTop5(st.top_5);
        if (!st.running) {
          stopPolling();
          scanInFlight = false;
          const btn = $("btn-scan");
          if (btn) btn.disabled = false;
          await refreshAll(true);
        }
      } catch (_) {}
    }, 1500);
  }

  async function triggerScan() {
    if (scanInFlight) {
      ensurePolling();
      return;
    }
    scanInFlight = true;
    const btn = $("btn-scan");
    if (btn) btn.disabled = true;
    setStatus("5% · Запускаю фоновый скан...");

    try {
      const res = await fetch("/api/scan?send_tg=true", { method: "POST", cache: "no-store" });
      const raw = await res.text();
      let data = {};
      try {
        data = JSON.parse(raw);
      } catch (_) {
        data = { detail: raw.slice(0, 200) };
      }

      if (!res.ok && res.status !== 202) {
        setStatus(`API ${res.status}: ${data.detail || data.message || "ошибка запуска"}`);
        scanInFlight = false;
        if (btn) btn.disabled = false;
        return;
      }

      setStatus(`${data.pct ?? 10}% · ${data.message || "Скан в фоне..."}`);
      ensurePolling();
    } catch (err) {
      setStatus(`Ошибка сети: ${err && err.message ? err.message : err}`);
      scanInFlight = false;
      if (btn) btn.disabled = false;
    }
  }

  function bindEvents() {
    const scanBtn = $("btn-scan");
    const refreshBtn = $("btn-refresh");
    if (scanBtn) scanBtn.addEventListener("click", (e) => { e.preventDefault(); triggerScan(); });
    if (refreshBtn) refreshBtn.addEventListener("click", (e) => { e.preventDefault(); refreshAll(false); });

    document.querySelectorAll(".filter-btn").forEach((b) => {
      b.addEventListener("click", () => {
        document.querySelectorAll(".filter-btn").forEach((x) => x.classList.remove("active"));
        b.classList.add("active");
        currentStatus = b.dataset.status || "ALL";
        refreshAll(true);
      });
    });
  }

  window.addEventListener("error", (e) => {
    setStatus(`JS error: ${e.message || "unknown"}`);
  });

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => { bindEvents(); refreshAll(true); });
  } else {
    bindEvents();
    refreshAll(true);
  }
})();
