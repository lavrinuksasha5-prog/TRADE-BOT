from dataclasses import dataclass
from typing import Dict, List, Tuple

from smc_engine import MarketSnapshot, compute_net_rr


@dataclass
class LayerResult:
    code: str
    passed: bool
    delta: float
    note: str


def run_20_layers(
    snap: MarketSnapshot,
    macro_veto: Tuple[bool, str],
    panic_veto: Tuple[bool, str],
    reg_mod: Tuple[int, str],
    session_mult: float,
    in_cooldown: bool,
    volume_spike: bool,
    poi_valid: bool,
) -> Dict:
    layers: List[LayerResult] = []
    hard_veto: str | None = None

    def add(code: str, passed: bool, delta: float, note: str, veto: bool = False):
        nonlocal hard_veto
        layers.append(LayerResult(code, passed, delta, note))
        if veto and hard_veto is None:
            hard_veto = code

    # 1-5: Геометрия и экономика
    add("L01_HTF_BIAS", snap.htf_aligned, 6.0 if snap.htf_aligned else -4.0, "HTF тренд")
    add("L02_STRUCTURE", snap.smc_quality >= 0.7, 8.0 if snap.smc_quality >= 0.7 else 2.0, f"SMC={snap.smc_quality:.2f}")
    add("L03_LIQUIDITY_SWEEP", snap.liquidity_sweep, 6.0 if snap.liquidity_sweep else 0.0, "Свип ликвидности")
    add("L04_POI_ZONE", poi_valid, 5.0 if poi_valid else -5.0, "Зона POI", veto=not poi_valid)
    rr_net = compute_net_rr(snap)
    add("L05_RR_NET", rr_net >= 1.3, 8.0 if rr_net >= 2.0 else 4.0, f"R:R={rr_net}", veto=rr_net < 1.3)

    # 6-9: Ордерфлоу и вход
    add("L06_CVD_DELTA", snap.delta_confirm, 8.0 if snap.delta_confirm else 0.0, "Дельта/CVD")
    add("L07_ABSORPTION", snap.absorption, 8.0 if snap.absorption else 0.0, "Поглощение")
    add("L08_VOLUME_SPIKE", volume_spike, 5.0 if volume_spike else 0.0, "Всплеск объёма")
    in_zone = snap.entry_low <= snap.price <= snap.entry_high
    entry_type = "РЫНОК" if (in_zone and snap.absorption and snap.delta_confirm and snap.spread_bps <= 5.0) else "ЛИМИТКА"
    add("L09_ENTRY_MODE", True, 3.0 if entry_type == "РЫНОК" else 2.0, f"Режим={entry_type}")

    # 10-13: Деривативы
    add("L10_OI_FLOW", snap.oi_delta_pct > 0, 6.0 if snap.oi_delta_pct > 0 else -2.0, f"OI={snap.oi_delta_pct:+.2f}%")
    fund_ok = not ((snap.side == "LONG" and snap.funding_rate > 0.0008) or (snap.side == "SHORT" and snap.funding_rate < -0.0008))
    add("L11_FUNDING", fund_ok, 6.0 if fund_ok else -12.0, f"Fund={snap.funding_rate:.5f}")
    timer_ok = snap.funding_mins_left > 10
    add("L12_FUNDING_TIMER", timer_ok, 2.0 if timer_ok else -6.0, f"До fund={snap.funding_mins_left}m")
    ls_ok = not ((snap.side == "LONG" and snap.ls_ratio > 2.2) or (snap.side == "SHORT" and snap.ls_ratio < 0.5))
    add("L13_LONG_SHORT", ls_ok, 5.0 if ls_ok else -8.0, f"LS={snap.ls_ratio:.2f}")

    # 14-15: Стакан
    add("L14_SPREAD", snap.spread_bps <= 12.0, 4.0 if snap.spread_bps <= 5.0 else 1.0, f"Spread={snap.spread_bps}bps", veto=snap.spread_bps > 12.0)
    imb_ok = (snap.side == "LONG" and snap.book_imbalance > 0.15) or (snap.side == "SHORT" and snap.book_imbalance < -0.15)
    add("L15_BOOK_IMBALANCE", imb_ok, 4.0 if imb_ok else 0.0, f"Imb={snap.book_imbalance:+.2f}")

    # 16-18: Контекст и режим
    add("L16_BTC_LEADER", snap.btc_aligned, 10.0 if snap.btc_aligned else -6.0, "BTC поводырь")
    add("L17_SESSION", session_mult >= 0.95, (session_mult - 1.0) * 40.0, f"Session x{session_mult:.2f}")
    add("L18_CHOPPINESS", snap.choppiness <= 65.0, 5.0 if snap.choppiness <= 50.0 else 0.0, f"CHOP={snap.choppiness:.1f}", veto=snap.choppiness > 65.0)

    # 19-20: Внешний мир и анти-спам
    news_ok = not macro_veto[0] and not panic_veto[0]
    veto_code = macro_veto[1] if macro_veto[0] else (panic_veto[1] if panic_veto[0] else "L19_MACRO_PANIC")
    add("L19_MACRO_PANIC", news_ok, 5.0 if news_ok else -100.0, veto_code if not news_ok else "Новости/макро чисто", veto=not news_ok)
    add("L20_REGIONS_COOLDOWN", not in_cooldown, float(reg_mod[0]), f"{reg_mod[1]}; cd={in_cooldown}", veto=in_cooldown)

    raw_score = 35.0 + sum(l.delta for l in layers)
    confidence = max(0, min(100, int(round(raw_score))))
    passed_count = sum(1 for l in layers if l.passed)

    return {
        "ok": hard_veto is None and confidence >= 60,
        "veto_code": hard_veto or ("LOW_CONFIDENCE" if confidence < 60 else "PASS"),
        "confidence": confidence,
        "layers_passed": passed_count,
        "layers_total": len(layers),
        "entry_type": entry_type,
        "rr_net": rr_net,
        "layers": layers,
    }
