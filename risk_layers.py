from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, List, Literal, Tuple
import hashlib
import time

Region = Literal["CIS", "US_EU", "ASIA"]
Bias = Literal["LONG", "SHORT", "NEUTRAL"]

PANIC_KEYWORDS = (
    "hack",
    "exploit",
    "depeg",
    "delisting",
    "halt",
    "insolvency",
    "взлом",
    "делистинг",
    "остановка вывода",
)


@dataclass
class MacroEvent:
  name: str
  ts_utc: float  # Unix timestamp события
  window_before_min: int = 45
  window_after_min: int = 30


@dataclass
class AnalystPost:
  source: str
  region: Region
  symbol: str
  bias: Bias
  text: str
  ts: float


class RiskEngine:

  def __init__(self):
    self.macro_events: List[MacroEvent] = []
    self.posts: List[AnalystPost] = []
    self._seen_fp: Dict[str, float] = {}

  def session_info(self, now_utc: datetime | None = None) -> Tuple[str, float]:
    dt = now_utc or datetime.now(timezone.utc)
    h = dt.hour
    if 0 <= h < 8:
      return "ASIA", 0.95
    if 8 <= h < 13:
      return "LONDON", 1.05
    if 13 <= h < 21:
      return "NY_OVERLAP", 1.10
    return "LATE_US", 0.85

  def check_macro_veto(
      self, now_ts: float | None = None
  ) -> Tuple[bool, str]:
    t = now_ts or time.time()
    for ev in self.macro_events:
      start = ev.ts_utc - ev.window_before_min * 60
      end = ev.ts_utc + ev.window_after_min * 60
      if start <= t <= end:
        return True, f"MACRO_WINDOW:{ev.name}"
    return False, "OK"

  def check_panic_news(self, texts: List[str]) -> Tuple[bool, str]:
    for raw in texts:
      low = raw.lower()
      for kw in PANIC_KEYWORDS:
        if kw in low:
          return True, f"PANIC_NEWS:{kw}"
    return False, "OK"

  def add_post(self, post: AnalystPost) -> bool:
    now = time.time()
    self._seen_fp = {
        k: v for k, v in self._seen_fp.items() if now - v <= 6 * 3600
    }
    self.posts = [p for p in self.posts if now - p.ts <= 6 * 3600]

    norm = "".join(ch for ch in post.text.lower() if ch.isalnum())[:120]
    fp = hashlib.sha256(f"{post.symbol}:{norm}".encode()).hexdigest()[:16]
    if fp in self._seen_fp:
      return False
    self._seen_fp[fp] = now
    self.posts.append(post)
    return True

  def regional_modifier(self, symbol: str, side: Bias) -> Tuple[int, str]:
    relevant = [p for p in self.posts if p.symbol == symbol]
    if not relevant:
      return 0, "Регионы: данных нет"

    buckets: Dict[Region, List[Bias]] = {"CIS": [], "US_EU": [], "ASIA": []}
    for p in relevant:
      if p.bias != "NEUTRAL":
        buckets[p.region].append(p.bias)

    reg_state = {}
    for reg, items in buckets.items():
      if not items:
        reg_state[reg] = "NONE"
      else:
        longs = items.count("LONG")
        shorts = items.count("SHORT")
        reg_state[reg] = (
            "LONG" if longs > shorts else "SHORT" if shorts > longs else "MIX"
        )

    active = [v for v in reg_state.values() if v in ("LONG", "SHORT")]
    same = sum(1 for v in active if v == side)
    opp = sum(1 for v in active if v != side)

    tag = f"СНГ:{reg_state['CIS']} | США:{reg_state['US_EU']} | Азия:{reg_state['ASIA']}"
    if len(active) == 3 and same == 3:
      return -10, f"⚠️ Перегрев толпы ({tag})"
    if same >= 1 and opp == 0:
      return +8, f"Поддержка фона ({tag})"
    if opp > same:
      return -6, f"Конфликт с фоном ({tag})"
    return 0, f"Нейтрально ({tag})"
