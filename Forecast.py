"""Step 2: fetch the rainfall forecast from Open-Meteo for given coordinates."""
from datetime import datetime, timezone

import requests

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"


class ForecastError(Exception):
    """Raised when the forecast cannot be fetched or is unusable."""


def fetch_forecast(latitude: float, longitude: float, days: int = 3) -> dict:
    """Fetch hourly precipitation (mm) and precipitation probability (%).

    Returns a dict:
        hourly   -> {"time": [...], "precipitation": [...], "precipitation_probability": [...]}
        timezone -> timezone name of the location, e.g. "Asia/Kolkata"
        fetched_at -> UTC time (ISO text) when the data was downloaded
    Raises ForecastError with a user-friendly message on any problem.
    """
    params = {
        "latitude": latitude,
        "longitude": longitude,
        "hourly": "precipitation,precipitation_probability",
        "forecast_days": days,
        "timezone": "auto",
    }
    try:
        resp = requests.get(FORECAST_URL, params=params, timeout=15)
    except requests.Timeout as exc:
        raise ForecastError("The weather service took too long to respond. Please try again.") from exc
    except requests.RequestException as exc:
        raise ForecastError("Could not connect to the weather service. Check your internet.") from exc

    if resp.status_code == 429:
        raise ForecastError("Too many requests to the weather service. Wait a minute and retry.")
    if resp.status_code != 200:
        raise ForecastError(f"Weather service returned an error (code {resp.status_code}).")

    try:
        data = resp.json()
    except ValueError as exc:
        raise ForecastError("Weather service sent an unreadable response.") from exc

    hourly = data.get("hourly")
    if not hourly or "time" not in hourly or "precipitation" not in hourly:
        raise ForecastError("Forecast data has no rainfall information for this location.")

    return {
        "hourly": hourly,
        "timezone": data.get("timezone", "UTC"),
        "fetched_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
    }
