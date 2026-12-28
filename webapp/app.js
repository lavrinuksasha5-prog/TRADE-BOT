async function runScan() {
  const statusEl = document.getElementById("scanStatus");
  const btn = document.getElementById("scanBtn");
  if (btn) btn.disabled = true;

  const steps = [
    [10, "Подключение к Bybit / OKX..."],
    [25, "Сбор контекста BTC (1H)..."],
    [45, "Анализ ETH / SOL / BNB / XRP..."],
    [68, "Проверка стакана, спреда и фандинга..."],
    [84, "Расчёт R:R и 20-слойного скоринга..."],
  ];

  let idx = 0;
  if (statusEl) statusEl.textContent = `5% · Запуск сканера...`;
  const timer = setInterval(() => {
    if (idx < steps.length && statusEl) {
      const [pct, text] = steps[idx++];
      statusEl.textContent = `${pct}% · ${text}`;
    }
  }, 650);

  try {
    const resp = await fetch("/api/scan?send_tg=true", { method: "POST" });
    const data = await resp.json();
    clearInterval(timer);

    if (!resp.ok) {
      if (statusEl) statusEl.textContent = `Ошибка API (${resp.status}): ${data.detail || "сбой"}`;
    } else if (data.found) {
      if (statusEl) statusEl.textContent = `100% · Найден сетап: ${data.symbol || ""} (${data.confidence || 0}%)`;
    } else {
      if (statusEl) statusEl.textContent = "100% · Проверено. Подходящего сетапа сейчас нет (отсеяно вето/порогом)";
    }
  } catch (err) {
    clearInterval(timer);
    if (statusEl) statusEl.textContent = `Ошибка сети: ${err.message}`;
  } finally {
    if (btn) btn.disabled = false;
    if (typeof loadDashboard === "function") loadDashboard();
  }
}
