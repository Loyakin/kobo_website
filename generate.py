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

def get_session():
    session = requests.Session()
    retries = Retry(total=3, backoff_factor=2, status_forcelist=[429, 500, 502, 503, 504])
    session.mount("https://", HTTPAdapter(max_retries=retries))
    return session

def fetch_weather():
    url = (
        f"https://api.open-meteo.com/v1/forecast?latitude={LAT}&longitude={LON}"
        "&current=temperature_2m,weather_code&daily=temperature_2m_max,temperature_2m_min,weather_code"
        "&timezone=Europe%2FParis&forecast_days=4"
    )
    try:
        data = get_session().get(url, timeout=25).json()
        curr_temp = f'{round(data["current"]["temperature_2m"])}°C'
        curr_desc = WEATHER_CODES.get(data["current"]["weather_code"], "Weather")
        
        forecast = []
        for i in range(1, 4):
            dt = datetime.fromisoformat(data["daily"]["time"][i])
            forecast.append({
                "day": dt.strftime("%a"),
                "min": round(data["daily"]["temperature_2m_min"][i]),
                "max": round(data["daily"]["temperature_2m_max"][i]),
                "desc": WEATHER_CODES.get(data["daily"]["weather_code"][i], "")
            })
        return curr_temp, curr_desc, forecast
    except Exception:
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
            resp = session.get(url, timeout=25)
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

def render():
    now = datetime.now(TIMEZONE)
    curr_temp, curr_desc, forecast = fetch_weather()
    events, notices = fetch_events()
    
    forecast_html = "".join(
        f'<div class="f-day"><b>{f["day"]}</b><span>{f["min"]}° / {f["max"]}°</span><small>{f["desc"]}</small></div>'
        for f in forecast
    )

    notices_html = "".join(
        f'<div class="notice">! {n}</div>' for n in notices
    )
    
    events_html = ""
    last_day = None
    for ev in events:
        if ev["day_label"] != last_day:
            events_html += f'<div class="day-header">{ev["day_label"]}</div>'
            last_day = ev["day_label"]
        events_html += f'''
        <div class="event">
            <span class="ev-time">{ev["time"]}</span>
            <span class="ev-title">{ev["summary"]}</span>
            <span class="ev-tag">{ev["source"]}</span>
        </div>'''
        
    if not events_html:
        events_html = '<div class="empty">No upcoming events for the next 3 days.</div>'

    html = f"""<!DOCTYPE html>
    <html><head><meta charset="utf-8"><style>
        * {{ box-sizing: border-box; margin: 0; padding: 0; }}
        body {{
            width: {WIDTH}px; height: {HEIGHT}px;
            font-family: -apple-system, BlinkMacSystemFont, "DejaVu Sans", sans-serif;
            background: #ffffff; color: #000000;
            padding: 48px; display: flex; flex-direction: column; justify-content: space-between;
        }}
        .header {{ border-bottom: 4px solid #000; padding-bottom: 24px; display: flex; justify-content: space-between; align-items: flex-end; }}
        .date-big {{ font-size: 64px; font-weight: 800; line-height: 1.05; }}
        .date-sub {{ font-size: 32px; color: #333; margin-top: 6px; }}
        .weather-now {{ text-align: right; }}
        .temp-big {{ font-size: 72px; font-weight: 800; line-height: 1; }}
        .temp-desc {{ font-size: 28px; margin-top: 6px; }}
        .forecast {{ display: flex; justify-content: space-between; border-bottom: 3px solid #000; padding: 20px 0; }}
        .f-day {{ display: flex; flex-direction: column; font-size: 26px; }}
        .f-day small {{ color: #444; font-size: 22px; }}
        .notices {{ margin-top: 16px; }}
        .notice {{ border: 2px dashed #000; padding: 10px 14px; font-size: 24px; font-weight: 600; margin-bottom: 8px; }}
        .events {{ flex-grow: 1; padding-top: 12px; overflow: hidden; }}
        .day-header {{ font-size: 30px; font-weight: 800; text-transform: uppercase; background: #000; color: #fff; padding: 6px 14px; margin: 18px 0 12px 0; }}
        .event {{ display: flex; align-items: baseline; padding: 12px 0; border-bottom: 1px solid #bbb; font-size: 30px; }}
        .ev-time {{ width: 140px; font-weight: 700; flex-shrink: 0; }}
        .ev-title {{ flex-grow: 1; font-weight: 500; }}
        .ev-tag {{ font-size: 20px; border: 2px solid #000; padding: 2px 8px; border-radius: 4px; margin-left: 12px; }}
        .empty {{ font-size: 28px; color: #444; padding-top: 24px; }}
        .footer {{ font-size: 20px; color: #555; text-align: right; border-top: 2px solid #000; padding-top: 12px; }}
    </style></head><body>
        <div>
            <div class="header">
                <div>
                    <div class="date-big">{now.strftime("%A")}</div>
                    <div class="date-sub">{now.strftime("%d %B %Y")}</div>
                </div>
                <div class="weather-now">
                    <div class="temp-big">{curr_temp}</div>
                    <div class="temp-desc">{curr_desc}</div>
                </div>
            </div>
            <div class="forecast">{forecast_html}</div>
            <div class="notices">{notices_html}</div>
            <div class="events">{events_html}</div>
        </div>
        <div class="footer">Updated {now.strftime("%H:%M:%S")}</div>
    </body></html>"""

    os.makedirs(OUTPUT_DIR, exist_ok=True)
    run_id = os.environ.get("GITHUB_RUN_ID", str(os.getpid()))
    fd, tmp_path = tempfile.mkstemp(prefix=f"kobo-dash-{run_id}-", suffix=".png", dir=OUTPUT_DIR)
    os.close(fd)

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT}, device_scale_factor=1)
            page.set_content(html)
            page.screenshot(path=tmp_path)
            browser.close()
        os.replace(tmp_path, OUTPUT_FILE)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)

if __name__ == "__main__":
    render()
