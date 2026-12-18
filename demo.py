"""Sample forecast with a heavy-rain event, so the app can be demonstrated on a dry day."""
from datetime import datetime, timedelta

_EVENT_MM = [5, 9, 14, 18, 14, 9, 5]       # 74 mm over 7 hours
_EVENT_START_HOUR = 14


def make_demo_forecast(days: int = 3) -> dict:
    start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    event_day = 1 if days > 1 else 0
    times, rain, prob = [], [], []
    for i in range(days * 24):
        t = start + timedelta(hours=i)
        times.append(t.strftime("%Y-%m-%dT%H:00"))
        day, hour = divmod(i, 24)
        k = hour - _EVENT_START_HOUR
        if day == event_day and 0 <= k < len(_EVENT_MM):
            rain.append(float(_EVENT_MM[k])); prob.append(90)
        else:
            rain.append(0.0); prob.append(10)
    return {
        "hourly": {"time": times, "precipitation": rain, "precipitation_probability": prob},
        "timezone": "Demo",
        "fetched_at": "sample data (not a real forecast)",
    }
