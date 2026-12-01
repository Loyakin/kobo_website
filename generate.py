import os
import tempfile
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
import icalendar
import recurring_ical_events
from playwright.sync_api import sync_playwright

# --- CONFIGURATION ---
TIMEZONE = ZoneInfo("Europe/Paris")
LAT, LON = 48.1173, -1.6778  # Rennes, France
WIDTH, HEIGHT = 1072, 1448   # Adjust to your Kobo's screen resolution
OUTPUT_DIR = "docs"
OUTPUT_FILE = os.path.join(OUTPUT_DIR, "dash-9f8a2b.png")

WEATHER_CODES = {
    0: "Clear sky", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Fog", 48: "Rime fog", 51: "Light drizzle", 53: "Drizzle",
    61: "Light rain", 63: "Rain", 65: "Heavy rain", 71: "Light snow",
    80: "Rain showers", 95: "Thunderstorm"
}

MET_NO_CODES = {
    "clearsky": "Clear sky",
    "fair": "Mainly clear",
    "partlycloudy": "Partly cloudy",
    "cloudy": "Overcast",
    "fog": "Fog",
    "lightrainshowers": "Light showers",
    "rainshowers": "Rain showers",
    "heavyrainshowers": "Heavy showers",
    "lightrain": "Light rain",
    "rain": "Rain",
    "heavyrain": "Heavy rain",
    "lightsnow": "Light snow",
    "snow": "Snow",
    "thunderstorm": "Thunderstorm",
}

def get_session():
    session = requests.Session()
    retries = Retry(
        total=3,
        connect=3,
        read=3,
        backoff_factor=1.5,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET"],
    )
    session.mount("https://", HTTPAdapter(max_retries=retries))
    session.headers.update({"User-Agent": "kobo-dashboard/1.0 (github.com/Loyakin/kobo_website)"})
    return session

def _weather_from_open_meteo(session):
    url = (
        f"https://api.open-meteo.com/v1/forecast?latitude={LAT}&longitude={LON}"
        "&current=temperature_2m,weather_code&daily=temperature_2m_max,temperature_2m_min,weather_code"
        "&timezone=Europe%2FParis&forecast_days=4"
    )
    resp = session.get(url, timeout=(8, 15))
    resp.raise_for_status()
    data = resp.json()

    curr_temp = f'{round(data["current"]["temperature_2m"])}°C'
    curr_desc = WEATHER_CODES.get(data["current"]["weather_code"], "Weather")

    forecast = []
    for i in range(1, 4):
        dt = datetime.fromisoformat(data["daily"]["time"][i])
        forecast.append({
            "day": dt.strftime("%a"),
            "min": round(data["daily"]["temperature_2m_min"][i]),
            "max": round(data["daily"]["temperature_2m_max"][i]),
            "desc": WEATHER_CODES.get(data["daily"]["weather_code"][i], ""),
        })
    return curr_temp, curr_desc, forecast

def _weather_from_met_no(session):
    url = f"https://api.met.no/weatherapi/locationforecast/2.0/compact?lat={LAT}&lon={LON}"
    resp = session.get(url, timeout=(8, 15))
    resp.raise_for_status()
    timeseries = resp.json()["properties"]["timeseries"]

    now_entry = timeseries[0]["data"]
    curr_temp = f'{round(now_entry["instant"]["details"]["air_temperature"])}°C'
    raw_sym = now_entry.get("next_1_hours", {}).get("summary", {}).get("symbol_code", "")
    curr_desc = MET_NO_CODES.get(raw_sym.split("_")[0], "Weather")

    by_day = {}
    today = datetime.now(TIMEZONE).date()
    for item in timeseries:
        dt_local = datetime.fromisoformat(item["time"]).astimezone(TIMEZONE)
        d = dt_local.date()
        if d <= today:
            continue
        temp = item["data"]["instant"]["details"]["air_temperature"]
        sym = (
            item["data"].get("next_6_hours", {}).get("summary", {}).get("symbol_code")
            or item["data"].get("next_1_hours", {}).get("summary", {}).get("symbol_code", "")
        )
        by_day.setdefault(d, {"temps": [], "sym": ""})
        by_day[d]["temps"].append(temp)
        if dt_local.hour in (12, 13, 14) and sym:
            by_day[d]["sym"] = sym

    forecast = []
    for d in sorted(by_day.keys())[:3]:
        temps = by_day[d]["temps"]
        sym_base = by_day[d]["sym"].split("_")[0]
        forecast.append({
            "day": d.strftime("%a"),
            "min": round(min(temps)),
            "max": round(max(temps)),
            "desc": MET_NO_CODES.get(sym_base, ""),
        })
    return curr_temp, curr_desc, forecast

def _weather_from_wttr(session):
    url = f"https://wttr.in/{LAT},{LON}?format=j1"
    resp = session.get(url, timeout=(8, 15))
    resp.raise_for_status()
    data = resp.json()

    curr = data["current_condition"][0]
    curr_temp = f'{round(float(curr["temp_C"]))}°C'
    curr_desc = curr["weatherDesc"][0]["value"]

    forecast = []
    for day_data in data["weather"][1:4]:
        dt = datetime.fromisoformat(day_data["date"])
        midday = day_data["hourly"][len(day_data["hourly"]) // 2]
        forecast.append({
            "day": dt.strftime("%a"),
            "min": round(float(day_data["mintempC"])),
            "max": round(float(day_data["maxtempC"])),
            "desc": midday["weatherDesc"][0]["value"],
        })
    return curr_temp, curr_desc, forecast

def fetch_weather():
    session = get_session()
    providers = [
        ("Open-Meteo", _weather_from_open_meteo),
        ("MET Norway", _weather_from_met_no),
        ("wttr.in", _weather_from_wttr),
    ]
    for name, fn in providers:
        try:
            return fn(session)
        except Exception as e:
            print(f"Weather provider {name} failed: {e}")
    return "--°C", "Weather unavailable", []

def fetch_events():
    now = datetime.now(TIMEZONE)
    start_window = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end_window = start_window + timedelta(days=3)
    
    sources = [
        ("Google", os.environ.get("GOOGLE_ICS_URL", "").strip()),
        ("iCloud", os.environ.get("ICLOUD_ICS_URL", "").strip())
    ]
    
    events = []
    notices = []
    session = get_session()

    for label, url in sources:
        if not url:
            notices.append(f"{label}: link is empty")
            continue

        try:
            resp = session.get(url, timeout=(10, 25))
            resp.raise_for_status()
            cal = icalendar.Calendar.from_ical(resp.content)
            expanded = recurring_ical_events.of(cal).between(start_window, end_window)
            
            for component in expanded:
                summary = str(component.get("SUMMARY", "Busy"))
                dtstart = component.get("DTSTART").dt
                all_day = not isinstance(dtstart, datetime)
                
                if all_day:
                    dt_local = datetime.combine(dtstart, datetime.min.time(), tzinfo=TIMEZONE)
                    time_str = "All day"
                else:
                    if dtstart.tzinfo is None:
                        dtstart = dtstart.replace(tzinfo=timezone.utc)
                    dt_local = dtstart.astimezone(TIMEZONE)
                    time_str = dt_local.strftime("%H:%M")
                    
                events.append({
                    "dt": dt_local,
                    "day_label": "Today" if dt_local.date() == now.date() else dt_local.strftime("%A %d %b"),
                    "time": time_str,
                    "summary": summary,
                    "source": label
                })
        except Exception as e:
