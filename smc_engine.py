from dataclasses import dataclass
from typing import List, Literal, Tuple


@dataclass
class MarketSnapshot:
    symbol: str
    side: Literal["LONG", "SHORT"]
    tf_base: str
    price: float
    entry_low: float
    entry_high: float
    sl: float
    tps: List[float]
    htf_aligned: bool
    smc_quality: float
    liquidity_sweep: bool
    choppiness: float
    spread_bps: float
    book_imbalance: float
    delta_confirm: bool
    absorption: bool
    funding_rate: float
    funding_mins_left: int
    oi_delta_pct: float
    ls_ratio: float
    btc_aligned: bool
    taker_fee_pct: float = 0.05
    slippage_pct: float = 0.03


def compute_net_rr(snap: MarketSnapshot) -> float:
    entry_mid = (snap.entry_low + snap.entry_high) / 2
    cost = (snap.taker_fee_pct + snap.slippage_pct) / 100.0 * entry_mid
    if snap.side == "LONG":
        risk = max(1e-9, (entry_mid - snap.sl) + cost)
        reward = max(0.0, (snap.tps[1] - entry_mid) - cost)
    else:
        risk = max(1e-9, (snap.sl - entry_mid) + cost)
        reward = max(0.0, (entry_mid - snap.tps[1]) - cost)
    return round(reward / risk, 2)


def evaluate_snapshot(
    snap: MarketSnapshot,
    macro_veto: Tuple[bool, str],
    panic_veto: Tuple[bool, str],
    reg_mod: Tuple[int, str],
) -> dict:
    rr_net = compute_net_rr(snap)

    if macro_veto[0]:
        return {"ok": False, "confidence": 0, "reason_code": macro_veto[1], "rr_net": rr_net}
    if panic_veto[0]:
        return {"ok": False, "confidence": 0, "reason_code": panic_veto[1], "rr_net": rr_net}
    if snap.spread_bps > 12.0:
        return {"ok": False, "confidence": 0, "reason_code": "WIDE_SPREAD", "rr_net": rr_net}
    if snap.choppiness > 65.0:
        return {"ok": False, "confidence": 0, "reason_code": "CHOPPY_RANGE", "rr_net": rr_net}
    if rr_net < 1.3:
        return {"ok": False, "confidence": 0, "reason_code": "LOW_NET_RR", "rr_net": rr_net}

    score = 0.0
    reasons: List[str] = []

    score += snap.smc_quality * 20
    if snap.htf_aligned:
        score += 5
        reasons.append("HTF тренд совпадает")
    if snap.liquidity_sweep:
        score += 5
        reasons.append("Был свип ликвидности перед зоной")

    if snap.delta_confirm:
        score += 10
        reasons.append("CVD/дельта подтверждает")
    if snap.absorption:
        score += 10
        reasons.append("Поглощение в POI")
    imb_ok = (snap.side == "LONG" and snap.book_imbalance > 0.15) or (
        snap.side == "SHORT" and snap.book_imbalance < -0.15
    )
    if imb_ok:
        score += 5
        reasons.append(f"Дисбаланс стакана ({snap.book_imbalance:+.2f})")

    crowded = (snap.side == "LONG" and (snap.funding_rate > 0.0008 or snap.ls_ratio > 2.2)) or (
        snap.side == "SHORT" and (snap.funding_rate < -0.0008 or snap.ls_ratio < 0.5)
    )
    if not crowded:
        score += 12
        reasons.append("Фандинг/LS без перегрева")
    else:
        score -= 12
        reasons.append("⚠️ Перегрев по фандингу/LS")

    if snap.oi_delta_pct > 0:
        score += 8
        reasons.append(f"OI растёт ({snap.oi_delta_pct:+.1f}%)")

    if snap.funding_mins_left <= 10:
        score -= 5
        reasons.append(f"⚠️ До фандинга {snap.funding_mins_left} мин")

    if snap.btc_aligned:
        score += 15
        reasons.append("BTC/контекст поддерживает")
    else:
        reasons.append("⚠️ Конфликт с BTC")

    score += reg_mod[0]
    reasons.append(reg_mod[1])

    confidence = max(0, min(100, int(round(score))))
    if confidence < 60:
        return {"ok": False, "confidence": confidence, "reason_code": "LOW_CONFIDENCE", "rr_net": rr_net}

    in_zone = snap.entry_low <= snap.price <= snap.entry_high
    if in_zone and snap.absorption and snap.delta_confirm and snap.spread_bps <= 5.0:
        entry_type = "РЫНОК"
        entry_desc = f"~{snap.price} (спред {snap.spread_bps:.1f} б.п.)"
    else:
        entry_type = "ЛИМИТКА"
        entry_desc = f"{snap.entry_low} – {snap.entry_high}"

    horizon = {
        "15m": "Скальп / Интрадей (1–6 ч)",
        "1h": "Интрадей / Свинг (4–24 ч)",
        "4h": "Свинг (1–5 дней)",
        "1d": "Долгосрок (от 1 нед)",
    }.get(snap.tf_base, "Интрадей")

    return {
        "ok": True,
        "confidence": confidence,
        "reason_code": "PASS",
        "rr_net": rr_net,
        "entry_type": entry_type,
        "entry_desc": entry_desc,
        "horizon": horizon,
        "reasons": reasons,
    }
