"""Rainfall Forecast Analysis - SINGLE-FILE version (no other project files needed).
Run with:  streamlit run app.py
Needs:     pip install streamlit requests pandas
"""
import os
import re
import smtplib
import ssl
import requests
import pandas as pd
import streamlit as st
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage



# ======================= Step 1: location lookup =======================
GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"


def search_locations(query: str, max_results: int = 5) -> list[dict]:
    """Return matching places as dicts: name, region, country, latitude, longitude.

    Returns an empty list if nothing matches. Raises RuntimeError on network/API failure.
    """
    query = query.strip()
    if len(query) < 2:
        return []
    try:
        resp = requests.get(
            GEOCODING_URL,
            params={"name": query, "count": max_results, "language": "en", "format": "json"},
            timeout=10,
        )
        resp.raise_for_status()
    except requests.RequestException as exc:
        raise RuntimeError(f"Could not reach the location service: {exc}") from exc

    results = resp.json().get("results", [])
    return [
        {
            "name": r.get("name", ""),
            "region": r.get("admin1", ""),
            "country": r.get("country", ""),
            "latitude": r["latitude"],
            "longitude": r["longitude"],
        }
        for r in results
    ]


def label(place: dict) -> str:
    """Human-readable label, e.g. 'Pune, Maharashtra, India'."""
    parts = [place["name"], place["region"], place["country"]]
    return ", ".join(p for p in parts if p)


# ======================= Step 2: fetch forecast ========================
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


# ======================= Step 3: process data ==========================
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


# ======================= Step 4: assess rainfall =======================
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


# ======================= Demo data =====================================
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


# ======================= Step 5: heavy-rain alert + email ==============
SAFETY_TIPS = [
    "Avoid travelling through low-lying or waterlogged areas.",
    "Move vehicles and valuables away from flood-prone spots.",
    "Keep phones charged and emergency contacts handy.",
    "Follow instructions from your local authority and official weather warnings.",
]


class AlertError(Exception):
    """Raised when the alert email cannot be sent."""


def check_alert(daily: pd.DataFrame, summary: dict, threshold_mm: float) -> dict:
    """Alert triggers when any day's forecast rain reaches the alert threshold."""
    hit = daily[daily["rain_mm"] >= threshold_mm]
    worst = daily.loc[daily["rain_mm"].idxmax()]
    return {
        "triggered": not hit.empty,
        "threshold_mm": threshold_mm,
        "days": [(str(r["date"]), float(r["rain_mm"])) for _, r in hit.iterrows()],
        "worst_date": str(worst["date"]),
        "worst_mm": float(worst["rain_mm"]),
        "peak_hour_mm": summary["max_hourly_mm"],
        "peak_time": summary["peak_time"],
    }


def build_email(place: str, alert: dict, fetched_at: str, demo: bool = False) -> tuple[str, str]:
    """Subject and plain-text body for the alert email."""
    tag = "[DEMO - sample data] " if demo else ""
    subject = f"{tag}Heavy rainfall alert for {place}"
    lines = [
        f"{tag}HEAVY RAINFALL ALERT - {place}",
        "",
        f"Forecast rain of {alert['worst_mm']} mm is expected on {alert['worst_date']}, "
        f"which reaches the alert limit of {alert['threshold_mm']} mm per day.",
        f"Heaviest hour: {alert['peak_hour_mm']} mm around "
        f"{alert['peak_time'].strftime('%d %b %Y, %H:%M')}.",
        "",
        "Days at or above the limit:",
    ]
    lines += [f"  - {d}: {mm} mm" for d, mm in alert["days"]]
    lines += ["", "Precautions:"] + [f"  - {tip}" for tip in SAFETY_TIPS]
    lines += [
        "",
        f"Forecast data last updated: {fetched_at}.",
        "This is an automated forecast estimate, not an official warning, and the "
        "alert limit is a project setting, not a universal standard.",
    ]
    return subject, "\n".join(lines)


def valid_email(address: str) -> bool:
    return bool(re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", address.strip()))


def get_email_settings() -> dict | None:
    """Read SMTP login from .streamlit/secrets.toml ([email]) or environment variables."""
    try:
        sec = st.secrets["email"]
        if sec.get("sender") and sec.get("password"):
            return {"sender": sec["sender"], "password": sec["password"],
                    "host": sec.get("host", "smtp.gmail.com"), "port": int(sec.get("port", 465))}
    except Exception:
        pass
    sender, password = os.getenv("RAIN_ALERT_EMAIL"), os.getenv("RAIN_ALERT_PASSWORD")
    if sender and password:
        return {"sender": sender, "password": password,
                "host": os.getenv("RAIN_ALERT_SMTP_HOST", "smtp.gmail.com"),
                "port": int(os.getenv("RAIN_ALERT_SMTP_PORT", "465"))}
    return None


def send_email(settings: dict, recipient: str, subject: str, body: str) -> None:
    """Send one email over SMTP. Raises AlertError with a friendly message on failure."""
    if not valid_email(recipient):
        raise AlertError("Please enter a valid email address.")
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = settings["sender"], recipient.strip(), subject
    msg.set_content(body)
    try:
        if settings["port"] == 465:
            server = smtplib.SMTP_SSL(settings["host"], 465,
                                      context=ssl.create_default_context(), timeout=20)
        else:
            server = smtplib.SMTP(settings["host"], settings["port"], timeout=20)
            server.starttls(context=ssl.create_default_context())
        with server:
            server.login(settings["sender"], settings["password"])
            server.send_message(msg)
    except smtplib.SMTPAuthenticationError as exc:
        raise AlertError("Email login failed. For Gmail, use an App Password "
                         "(requires 2-step verification), not your normal password.") from exc
    except smtplib.SMTPRecipientsRefused as exc:
        raise AlertError("The email server rejected the recipient address.") from exc
    except smtplib.SMTPException as exc:
        raise AlertError(f"The email could not be sent ({exc.__class__.__name__}).") from exc
    except OSError as exc:
        raise AlertError("Could not connect to the email server. Check your internet.") from exc


# ======================= Streamlit page ================================
st.set_page_config(page_title="Rainfall Forecast Analysis", page_icon="🌧️", layout="wide")
st.title("🌧️ Rainfall Forecast Analysis")

# ---- Sidebar: settings ------------------------------------------------------
st.sidebar.header("Settings")
demo = st.sidebar.checkbox("Demo mode (sample heavy-rain data)", value=False)
st.sidebar.subheader("Rainfall limits (mm per day)")
moderate_min = st.sidebar.number_input(
    "Moderate rain starts at", min_value=0.1, value=DEFAULT_THRESHOLDS["moderate_min_mm"], step=0.5)
heavy_min = st.sidebar.number_input(
    "Heavy rain starts at", min_value=0.1, value=DEFAULT_THRESHOLDS["heavy_min_mm"], step=0.5)
st.sidebar.caption(
    "Defaults follow IMD 24-hour categories (heavy rain: 64.5 mm or more). "
    "These limits are not a universal standard - change them to match your local guidance.")
thresholds = {"moderate_min_mm": moderate_min, "heavy_min_mm": heavy_min}
st.sidebar.subheader("Alert")
alert_threshold = st.sidebar.number_input(
    "Alert when a day's rain reaches (mm)", min_value=0.1,
    value=DEFAULT_THRESHOLDS["heavy_min_mm"], step=0.5)

# ---- Step 1: Input location -------------------------------------------------
st.subheader("1. Select location")
selected = None
if demo:
    selected = {"name": "Demo City", "region": "Sample data", "country": "",
                "latitude": 0.0, "longitude": 0.0}
    st.info("Demo mode is ON: the data below is sample data, not a real forecast.")
else:
    query = st.text_input("Enter a city or area", placeholder="e.g. Pune")
    if query:
        try:
            matches = search_locations(query)
        except RuntimeError as err:
            st.error(str(err))
            matches = []

        if not matches:
            st.warning("No matching location found. Try a different spelling or a nearby city.")
        else:
            selected = st.selectbox("Did you mean:", matches, format_func=label)

if selected:
    st.session_state["location"] = selected
    st.success(f"Selected: {label(selected)}  "
               f"({selected['latitude']:.3f}, {selected['longitude']:.3f})")
else:
    st.info("Enter a location to continue.")

# ---- Step 2: Fetch forecast -------------------------------------------------
if selected:
    st.subheader("2. Fetch forecast")
    days = st.slider("Forecast period (days)", min_value=1, max_value=7, value=3)

    try:
        if demo:
            forecast = make_demo_forecast(days)
        else:
            with st.spinner("Fetching forecast..."):
                forecast = fetch_forecast(selected["latitude"], selected["longitude"], days)
        st.session_state["forecast"] = forecast
        n = len(forecast["hourly"]["time"])
        st.success(f"Forecast received: {n} hourly records "
                   f"(timezone {forecast['timezone']}, fetched {forecast['fetched_at']})")
        with st.expander("Preview raw data"):
            st.write({k: v[:6] for k, v in forecast["hourly"].items()})

        # ---- Step 3: Process data -------------------------------------------
        st.subheader("3. Process data")
        try:
            df = build_dataframe(forecast)
            summary = summarize(df)
            st.session_state["df"] = df
            st.session_state["summary"] = summary

            if summary["missing_hours"]:
                st.warning(f"{summary['missing_hours']} hour(s) had missing rainfall data "
                           "and were counted as 0 mm.")

            c1, c2, c3 = st.columns(3)
            c1.metric("Total rain expected", f"{summary['total_mm']} mm")
            if summary["max_hourly_mm"] > 0:
                c2.metric("Heaviest hour", f"{summary['max_hourly_mm']} mm",
                          summary["peak_time"].strftime("%d %b, %H:%M"), delta_color="off")
            else:
                c2.metric("Heaviest hour", "No rain expected")
            c3.metric("Hours with rain", summary["rainy_hours"])

            # ---- Step 4: Assess rainfall ------------------------------------
            st.subheader("4. Rainfall prediction")
            try:
                result = assess(summary, thresholds)
                st.session_state["assessment"] = result

                text = (f"Rainfall category: **{result['category']}** - wettest day "
                        f"{result['basis_date']} with {result['basis_mm']} mm expected.")
                if result["category"] == HEAVY:
                    st.error(text)
                elif result["category"] == MODERATE:
                    st.warning(text)
                else:
                    st.success(text)

                st.write("Category for each day")
                st.dataframe(result["daily"], hide_index=True)

                max_prob = df["rain_prob_pct"].max()
                if max_prob == max_prob:  # not NaN
                    st.caption(f"Highest chance of rain in any hour: {int(max_prob)}%. "
                               "Chance of rain (%) and rainfall amount (mm) are different things.")
                st.caption(f"Limits used: moderate from {thresholds['moderate_min_mm']} mm/day, "
                           f"heavy from {thresholds['heavy_min_mm']} mm/day. "
                           "Forecasts are estimates, not guarantees.")

                # ---- Step 5: Heavy rainfall alert -------------------------
                st.subheader("5. Heavy rainfall alert")
                place = label(selected)
                alert = check_alert(result["daily"], summary, alert_threshold)
                st.session_state["alert"] = alert
                if alert["triggered"]:
                    st.error(f"🚨 **HEAVY RAINFALL ALERT - {place}**: {alert['worst_mm']} mm is "
                             f"forecast on {alert['worst_date']} (alert limit: "
                             f"{alert_threshold} mm/day).")
                    st.write("**Precautions**")
                    for tip in SAFETY_TIPS:
                        st.write(f"- {tip}")
                else:
                    st.success(f"No heavy-rainfall alert. Highest daily forecast is "
                               f"{alert['worst_mm']} mm, below the {alert_threshold} mm/day limit.")

                st.markdown("**Email notification**")
                recipient = st.text_input("Send alert to (email address)", key="alert_email",
                                          placeholder="name@example.com")
                subject, body_text = build_email(place, alert, forecast["fetched_at"], demo)
                with st.expander("Preview email"):
                    st.text(f"Subject: {subject}\n\n{body_text}")

                email_settings = get_email_settings()
                if email_settings is None:
                    with st.expander("How to set up email sending"):
                        st.markdown(
                            "Create a file `.streamlit/secrets.toml` next to `app.py`:\n"
                            "```toml\n[email]\nsender = \"you@gmail.com\"\n"
                            "password = \"your-app-password\"\n```\n"
                            "For Gmail, create an **App Password** (Google Account → Security → "
                            "2-Step Verification → App passwords). Never share or commit this file. "
                            "Restart the app afterwards.")
                can_send = alert["triggered"] and email_settings and valid_email(recipient or "")
                if not alert["triggered"]:
                    st.caption("Emails are only sent when an alert is triggered.")
                elif recipient and not valid_email(recipient):
                    st.caption("Enter a valid email address to enable sending.")

                sent_key = f"{place}|{alert['worst_date']}|{alert['worst_mm']}|{recipient}"
                sent = st.session_state.setdefault("sent_alerts", {})
                if st.button("Send alert email", disabled=not can_send):
                    try:
                        with st.spinner("Sending email..."):
                            send_email(email_settings, recipient, subject, body_text)
                        sent[sent_key] = datetime.now().strftime("%H:%M")
                        st.success(f"Alert email sent to {recipient}.")
                    except AlertError as err:
                        st.error(str(err))
                elif sent_key in sent:
                    st.caption(f"An alert for this forecast was already sent to {recipient} "
                               f"at {sent[sent_key]}.")
            except ThresholdError as err:
                st.error(str(err))

            with st.expander("Hourly table"):
                st.dataframe(df, hide_index=True)
        except ProcessingError as err:
            st.error(str(err))
    except ForecastError as err:
        st.error(str(err))

# Step 6 (charts and final display) will be added next.
