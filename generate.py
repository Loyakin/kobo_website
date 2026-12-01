import os
import tempfile
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
import icalendar
import recurring_ical_events
from PIL import Image, ImageDraw, ImageFont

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

def load_font(size, bold=False):
    candidates = (
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        ]
        if bold
        else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        ]
    )
    for path in candidates:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()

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
            notices.append(f"{label}: error ({type(e).__name__})")

    events.sort(key=lambda x: x["dt"])
    return events[:14], notices

def truncate_text(draw, text, font, max_width):
    if draw.textlength(text, font=font) <= max_width:
        return text
    while len(text) > 1 and draw.textlength(text + "...", font=font) > max_width:
        text = text[:-1]
    return text + "..."

def render():
    now = datetime.now(TIMEZONE)
    curr_temp, curr_desc, forecast = fetch_weather()
    events, notices = fetch_events()

    img = Image.new("L", (WIDTH, HEIGHT), 255)
    draw = ImageDraw.Draw(img)

    f_day_big = load_font(64, bold=True)
    f_temp_big = load_font(68, bold=True)
    f_date_sub = load_font(30, bold=False)
    f_section = load_font(28, bold=True)
    f_event_time = load_font(28, bold=True)
    f_event_title = load_font(28, bold=False)
    f_forecast_bold = load_font(26, bold=True)
    f_forecast = load_font(24, bold=False)
    f_notice = load_font(24, bold=True)
    f_tag = load_font(20, bold=True)
    f_footer = load_font(20, bold=False)

    margin = 48
    right_x = WIDTH - margin
    y = 48

    # Header: Date left, Weather right
    draw.text((margin, y), now.strftime("%A"), fill=0, font=f_day_big)
    temp_w = draw.textlength(curr_temp, font=f_temp_big)
    draw.text((right_x - temp_w, y), curr_temp, fill=0, font=f_temp_big)
    y += 74

    draw.text((margin, y), now.strftime("%d %B %Y"), fill=50, font=f_date_sub)
    desc_w = draw.textlength(curr_desc, font=f_date_sub)
    draw.text((right_x - desc_w, y), curr_desc, fill=0, font=f_date_sub)
    y += 52

    draw.line([(margin, y), (right_x, y)], fill=0, width=4)
    y += 20

    # 3-day Forecast row
    if forecast:
        col_w = (WIDTH - 2 * margin) // len(forecast)
        for idx, fc in enumerate(forecast):
            cx = margin + idx * col_w
            draw.text((cx, y), fc["day"], fill=0, font=f_forecast_bold)
            draw.text((cx, y + 32), f'{fc["min"]}° / {fc["max"]}°', fill=0, font=f_forecast)
            desc_short = truncate_text(draw, fc["desc"], f_footer, col_w - 16)
            draw.text((cx, y + 62), desc_short, fill=70, font=f_footer)
        y += 102
        draw.line([(margin, y), (right_x, y)], fill=0, width=3)
        y += 20

    # Notices (if any calendar source is missing/failing)
    for notice in notices:
        draw.rectangle([(margin, y), (right_x, y + 46)], outline=0, width=2)
        draw.text((margin + 14, y + 10), f"! {notice}", fill=0, font=f_notice)
        y += 56

    # Events list
    footer_top = HEIGHT - 60
    last_day = None
    if not events:
        draw.text((margin, y + 20), "No upcoming events for the next 3 days.", fill=70, font=f_event_title)
    else:
        for ev in events:
            if y > footer_top - 64:
                break
            if ev["day_label"] != last_day:
                y += 12
                draw.rectangle([(margin, y), (right_x, y + 44)], fill=0)
                draw.text((margin + 14, y + 7), ev["day_label"].upper(), fill=255, font=f_section)
                y += 54
                last_day = ev["day_label"]

            draw.text((margin, y + 8), ev["time"], fill=0, font=f_event_time)

            tag_text = ev["source"]
            tag_w = int(draw.textlength(tag_text, font=f_tag)) + 18
            tag_x = right_x - tag_w
            draw.rectangle([(tag_x, y + 6), (right_x, y + 36)], outline=0, width=2)
            draw.text((tag_x + 9, y + 9), tag_text, fill=0, font=f_tag)

            title_x = margin + 145
            max_title_w = tag_x - title_x - 16
            title_short = truncate_text(draw, ev["summary"], f_event_title, max_title_w)
            draw.text((title_x, y + 8), title_short, fill=0, font=f_event_title)

            y += 48
            draw.line([(margin, y), (right_x, y)], fill=180, width=1)
            y += 6

    # Footer
    draw.line([(margin, footer_top), (right_x, footer_top)], fill=0, width=2)
    upd = f'Updated {now.strftime("%H:%M:%S")}'
    upd_w = draw.textlength(upd, font=f_footer)
    draw.text((right_x - upd_w, footer_top + 12), upd, fill=80, font=f_footer)

    os.makedirs(OUTPUT_DIR, exist_ok=True)
    run_id = os.environ.get("GITHUB_RUN_ID", str(os.getpid()))
    fd, tmp_path = tempfile.mkstemp(prefix=f"kobo-dash-{run_id}-", suffix=".png", dir=OUTPUT_DIR)
    os.close(fd)

    try:
        img.save(tmp_path, format="PNG", optimize=True)
        os.replace(tmp_path, OUTPUT_FILE)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)

if __name__ == "__main__":
    render()
