"""Step 4: classify forecast rainfall as No/Light, Moderate or Heavy.

Default limits follow IMD (India Meteorological Department) 24-hour categories:
heavy rain starts at 64.5 mm/day; moderate starts at 15.6 mm/day.
These are only defaults - they are configurable and must be checked against
the guidance your project or local authority uses.
"""

NO_LIGHT = "No / Light"
MODERATE = "Moderate"
HEAVY = "Heavy"

DEFAULT_THRESHOLDS = {"moderate_min_mm": 15.6, "heavy_min_mm": 64.5}


class ThresholdError(ValueError):
    """Raised when the configured thresholds do not make sense."""


def validate_thresholds(t: dict) -> None:
    if t["moderate_min_mm"] <= 0:
        raise ThresholdError("The moderate limit must be greater than 0 mm.")
    if t["heavy_min_mm"] <= t["moderate_min_mm"]:
        raise ThresholdError("The heavy limit must be higher than the moderate limit.")


def classify(rain_mm: float, t: dict = DEFAULT_THRESHOLDS) -> str:
    """Category for one daily rainfall total in mm."""
    if rain_mm >= t["heavy_min_mm"]:
        return HEAVY
    if rain_mm >= t["moderate_min_mm"]:
        return MODERATE
    return NO_LIGHT


def assess(summary: dict, t: dict = DEFAULT_THRESHOLDS) -> dict:
    """Classify each day and the whole period (based on the wettest day)."""
    validate_thresholds(t)
    daily = summary["daily"].copy()
    daily["category"] = daily["rain_mm"].apply(lambda mm: classify(mm, t))
    worst = daily.loc[daily["rain_mm"].idxmax()]
    return {
        "category": classify(float(worst["rain_mm"]), t),
        "basis_mm": float(worst["rain_mm"]),
        "basis_date": worst["date"],
        "daily": daily,
        "thresholds": dict(t),
    }