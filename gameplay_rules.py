"""Pure gameplay rules shared by command handlers (no AstrBot dependency)."""

from typing import Iterable, Tuple


def bounded_additive_multiplier(
    bonuses: Iterable[float],
    *,
    positive_cap: float,
    negative_floor: float = -0.9,
) -> float:
    """Combine additive bonuses with explicit bounds and return a multiplier."""
    total = sum(float(value or 0.0) for value in bonuses)
    total = max(float(negative_floor), min(float(positive_cap), total))
    return 1.0 + total


def bounded_probability(value: float, *, minimum: float = 0.01, maximum: float = 0.99) -> float:
    """Clamp a probability to an explicit gameplay-safe interval."""
    return max(float(minimum), min(float(maximum), float(value)))


def batch_summary(successes: int, failures: int, total_gain: int, total_cost: int) -> dict:
    """Return stable aggregate metrics for simulations and batch command output."""
    rounds = max(0, int(successes)) + max(0, int(failures))
    return {
        "rounds": rounds,
        "successes": max(0, int(successes)),
        "failures": max(0, int(failures)),
        "success_rate": (max(0, int(successes)) / rounds) if rounds else 0.0,
        "net": int(total_gain) - int(total_cost),
    }


def calculate_release_refund(pet_value: int, acquisition_cost: int, refund_rate: float) -> int:
    """Refund only a fraction of the lower of value and actual acquisition cost."""
    value = max(0, int(pet_value))
    basis = max(0, int(acquisition_cost))
    rate = max(0.0, min(1.0, float(refund_rate)))
    return int(min(value, basis) * rate)


def idle_window(last_settlement: int, now_ts: int, max_hours: int = 72, min_hours: int = 20) -> Tuple[int, int]:
    """Return claimable seconds and remaining cooldown seconds for daily idle fallback."""
    now_ts = int(now_ts)
    last_settlement = int(last_settlement or 0)
    if last_settlement <= 0:
        return 86400, 0
    elapsed = max(0, now_ts - last_settlement)
    minimum = max(1, int(min_hours)) * 3600
    if elapsed < minimum:
        return 0, minimum - elapsed
    return min(elapsed, max(1, int(max_hours)) * 3600), 0


def calculate_idle_income(
    days: float,
    pet_count: int,
    *,
    base_daily: int = 300,
    per_pet_daily: int = 120,
    multiplier: float = 1.0,
    multiplier_cap: float = 2.0,
) -> int:
    """Calculate bounded daily idle income fallback."""
    days = max(0.0, float(days))
    raw_daily = max(0, int(base_daily)) + max(0, int(pet_count)) * max(0, int(per_pet_daily))
    effective_mult = max(0.1, min(float(multiplier_cap), float(multiplier)))
    return max(0, int(raw_daily * days * effective_mult))
