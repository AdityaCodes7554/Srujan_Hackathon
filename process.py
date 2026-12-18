"""Step 3: clean the raw forecast and summarize it with Pandas."""
import pandas as pd


class ProcessingError(Exception):
    """Raised when the forecast data is unusable."""


def build_dataframe(forecast: dict) -> pd.DataFrame:
    """Turn the raw forecast into a table: time, rain_mm, rain_prob_pct.

    - Missing or negative rain values are treated as missing, counted in
      df.attrs["missing_hours"], and replaced with 0 so totals still work.
    - Probability is optional; if the API did not send it, the column is empty.
    """
    hourly = forecast.get("hourly", {})
    times = hourly.get("time", [])
    rain = hourly.get("precipitation", [])
    prob = hourly.get("precipitation_probability") or [None] * len(times)

    if not times or len(times) != len(rain) or len(times) != len(prob):
        raise ProcessingError("Forecast data is incomplete or its columns do not match.")

    df = pd.DataFrame({
        "time": pd.to_datetime(times, errors="coerce"),
        "rain_mm": pd.to_numeric(pd.Series(rain), errors="coerce"),
        "rain_prob_pct": pd.to_numeric(pd.Series(prob), errors="coerce"),
    })

    df = df.dropna(subset=["time"]).reset_index(drop=True)
    if df.empty:
        raise ProcessingError("No valid forecast times were found.")

    df.loc[df["rain_mm"] < 0, "rain_mm"] = float("nan")   # impossible value
    df.attrs["missing_hours"] = int(df["rain_mm"].isna().sum())
    df["rain_mm"] = df["rain_mm"].fillna(0.0).round(2)
    return df


def summarize(df: pd.DataFrame) -> dict:
    """Totals the later steps need."""
    peak = df.loc[df["rain_mm"].idxmax()]
    daily = (
        df.groupby(df["time"].dt.date)["rain_mm"].sum().round(2)
        .rename_axis("date").reset_index(name="rain_mm")
    )
    return {
        "total_mm": round(float(df["rain_mm"].sum()), 2),
        "max_hourly_mm": round(float(peak["rain_mm"]), 2),
        "peak_time": peak["time"],
        "rainy_hours": int((df["rain_mm"] > 0).sum()),
        "max_daily_mm": round(float(daily["rain_mm"].max()), 2),
        "daily": daily,
        "missing_hours": df.attrs.get("missing_hours", 0),
    }
