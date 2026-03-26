from __future__ import annotations

import json
import os
import smtplib
import sqlite3
import threading
import time
import uuid
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = Path(os.getenv("DB_PATH", str(BASE_DIR / "watcher.db"))).resolve()
SERPAPI_URL = "https://serpapi.com/search"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
APP_CONTACT_EMAIL = os.getenv("APP_CONTACT_EMAIL", "")
USER_AGENT = f"HotelAlertMap/1.0 ({APP_CONTACT_EMAIL})" if APP_CONTACT_EMAIL else "HotelAlertMap/1.0"
POLL_LOOP_SECONDS = max(15, int(os.getenv("POLL_LOOP_SECONDS", "60")))
SERPAPI_API_KEY = os.getenv("SERPAPI_API_KEY", "").strip()
DEFAULT_WEBHOOK_URL = os.getenv("DEFAULT_WEBHOOK_URL", "").strip()
WATCHER_ENABLED = os.getenv("RUN_WATCHER", "1").strip().lower() not in {"0", "false", "no"}

app = Flask(__name__)
app.config["JSON_SORT_KEYS"] = False

_db_lock = threading.Lock()


@dataclass
class SearchResult:
    property_token: str
    name: str
    description: str | None
    latitude: float | None
    longitude: float | None
    rating: float | None
    reviews: int | None
    hotel_class: int | None
    free_cancellation: bool
    nightly_price: float | None
    nightly_price_text: str | None
    total_price: float | None
    total_price_text: str | None
    amenities: list[str]
    thumbnail: str | None
    link: str | None
    source: str | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "property_token": self.property_token,
            "name": self.name,
            "description": self.description,
            "latitude": self.latitude,
            "longitude": self.longitude,
            "rating": self.rating,
            "reviews": self.reviews,
            "hotel_class": self.hotel_class,
            "free_cancellation": self.free_cancellation,
            "nightly_price": self.nightly_price,
            "nightly_price_text": self.nightly_price_text,
            "total_price": self.total_price,
            "total_price_text": self.total_price_text,
            "amenities": self.amenities,
            "thumbnail": self.thumbnail,
            "link": self.link,
            "source": self.source,
        }


def db_connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with _db_lock, closing(db_connect()) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS watches (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                criteria_json TEXT NOT NULL,
                notifications_json TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                last_checked_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS seen_matches (
                watch_id TEXT NOT NULL,
                property_token TEXT NOT NULL,
                last_price REAL,
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                PRIMARY KEY (watch_id, property_token)
            );

            CREATE TABLE IF NOT EXISTS events (
                id TEXT PRIMARY KEY,
                watch_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                message TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )
        conn.commit()


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def validate_bounds(bounds: dict[str, Any] | None) -> dict[str, float] | None:
    if not bounds:
        return None
    try:
        south = float(bounds["south"])
        west = float(bounds["west"])
        north = float(bounds["north"])
        east = float(bounds["east"])
    except (KeyError, TypeError, ValueError):
        raise ValueError("Invalid bounds")

    if south > north:
        south, north = north, south
    if west > east:
        west, east = east, west
    return {"south": south, "west": west, "north": north, "east": east}


# note: dateline-crossing bounds are intentionally not handled in this lightweight MVP

def point_in_bounds(lat: float | None, lng: float | None, bounds: dict[str, float] | None) -> bool:
    if bounds is None:
        return True
    if lat is None or lng is None:
        return False
    return bounds["south"] <= lat <= bounds["north"] and bounds["west"] <= lng <= bounds["east"]


def parse_property(raw: dict[str, Any]) -> SearchResult:
    gps = raw.get("gps_coordinates") or {}
    rate = raw.get("rate_per_night") or {}
    total_rate = raw.get("total_rate") or {}
    prices = raw.get("prices") or []
    source = prices[0].get("source") if prices and isinstance(prices[0], dict) else None
    property_token = raw.get("property_token") or raw.get("link") or raw.get("name")
    return SearchResult(
        property_token=str(property_token),
        name=raw.get("name") or "Unknown property",
        description=raw.get("description"),
        latitude=gps.get("latitude"),
        longitude=gps.get("longitude"),
        rating=raw.get("overall_rating"),
        reviews=raw.get("reviews"),
        hotel_class=raw.get("extracted_hotel_class"),
        free_cancellation=bool(raw.get("free_cancellation")),
        nightly_price=rate.get("extracted_lowest"),
        nightly_price_text=rate.get("lowest"),
        total_price=total_rate.get("extracted_lowest"),
        total_price_text=total_rate.get("lowest"),
        amenities=raw.get("amenities") or [],
        thumbnail=raw.get("thumbnail"),
        link=raw.get("link"),
        source=source,
    )


def call_serpapi(criteria: dict[str, Any]) -> tuple[list[SearchResult], dict[str, Any]]:
    if not SERPAPI_API_KEY:
        raise RuntimeError("SERPAPI_API_KEY is not configured.")

    query = (criteria.get("query") or "").strip()
    if not query:
        raise ValueError("Search query is required.")

    params: dict[str, Any] = {
        "engine": "google_hotels",
        "api_key": SERPAPI_API_KEY,
        "q": query,
        "check_in_date": criteria.get("check_in_date"),
        "check_out_date": criteria.get("check_out_date"),
        "adults": criteria.get("adults", 2),
        "children": criteria.get("children", 0),
        "currency": criteria.get("currency", "EUR"),
        "gl": criteria.get("gl", "ee"),
        "hl": criteria.get("hl", "en"),
        "sort_by": criteria.get("sort_by", 3),
        "no_cache": criteria.get("no_cache", False),
        "output": "json",
    }

    optional_keys = [
        "min_price",
        "max_price",
        "rating",
        "hotel_class",
        "property_types",
        "amenities",
        "brands",
        "free_cancellation",
        "special_offers",
        "eco_certified",
        "next_page_token",
    ]
    for key in optional_keys:
        value = criteria.get(key)
        if value not in (None, "", [], {}):
            params[key] = value

    response = requests.get(SERPAPI_URL, params=params, timeout=45)
    response.raise_for_status()
    payload = response.json()

    properties = payload.get("properties") or []
    parsed = [parse_property(item) for item in properties if isinstance(item, dict)]

    bounds = validate_bounds(criteria.get("bounds")) if criteria.get("bounds") else None
    if bounds:
        parsed = [item for item in parsed if point_in_bounds(item.latitude, item.longitude, bounds)]

    min_price = criteria.get("min_price")
    max_price = criteria.get("max_price")
    if min_price not in (None, ""):
        parsed = [item for item in parsed if item.nightly_price is not None and item.nightly_price >= float(min_price)]
    if max_price not in (None, ""):
        parsed = [item for item in parsed if item.nightly_price is not None and item.nightly_price <= float(max_price)]

    parsed.sort(key=lambda item: (item.nightly_price is None, item.nightly_price if item.nightly_price is not None else float("inf")))
    return parsed, payload


def notify_email(subject: str, body: str, recipient: str) -> None:
    smtp_host = os.getenv("SMTP_HOST", "").strip()
    smtp_port = int(os.getenv("SMTP_PORT", "587"))
    smtp_user = os.getenv("SMTP_USER", "").strip()
    smtp_password = os.getenv("SMTP_PASSWORD", "").strip()
    smtp_from = os.getenv("SMTP_FROM", smtp_user).strip()

    if not all([smtp_host, smtp_from, recipient]):
        return

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = smtp_from
    msg["To"] = recipient
    msg.set_content(body)

    with smtplib.SMTP(smtp_host, smtp_port, timeout=30) as smtp:
        smtp.starttls()
        if smtp_user:
            smtp.login(smtp_user, smtp_password)
        smtp.send_message(msg)


def notify_webhook(message: str, payload: dict[str, Any], url: str) -> None:
    if not url:
        return
    requests.post(
        url,
        json={
            "content": message,
            "payload": payload,
        },
        timeout=20,
    ).raise_for_status()


def create_event(watch_id: str, event_type: str, message: str, payload: dict[str, Any]) -> None:
    now = utc_now_iso()
    event_id = str(uuid.uuid4())
    with _db_lock, closing(db_connect()) as conn:
        conn.execute(
            "INSERT INTO events (id, watch_id, event_type, message, payload_json, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (event_id, watch_id, event_type, message, json.dumps(payload), now),
        )
        conn.commit()


def search_for_watch(criteria: dict[str, Any]) -> list[dict[str, Any]]:
    results, _ = call_serpapi(criteria)
    return [item.as_dict() for item in results]


def evaluate_watch(row: sqlite3.Row) -> None:
    watch_id = row["id"]
    criteria = json.loads(row["criteria_json"])
    notifications = json.loads(row["notifications_json"])

    poll_seconds = max(30, int(notifications.get("poll_seconds", POLL_LOOP_SECONDS)))
    last_checked_at = row["last_checked_at"]
    if last_checked_at:
        try:
            last_dt = datetime.fromisoformat(last_checked_at)
            elapsed = (datetime.now(timezone.utc) - last_dt).total_seconds()
            if elapsed < poll_seconds:
                return
        except Exception:
            pass

    try:
        results = search_for_watch(criteria)
    except Exception as exc:
        create_event(
            watch_id,
            "error",
            f"Watch '{row['name']}' failed: {exc}",
            {"watch_name": row["name"], "error": str(exc)},
        )
        return

    now = utc_now_iso()
    with _db_lock, closing(db_connect()) as conn:
        existing_rows = conn.execute(
            "SELECT property_token, last_price FROM seen_matches WHERE watch_id = ?",
            (watch_id,),
        ).fetchall()
        existing = {item["property_token"]: item["last_price"] for item in existing_rows}

        for result in results:
            token = result["property_token"]
            current_price = result.get("nightly_price")
            previous_price = existing.get(token)
            new_match = token not in existing
            price_drop = (
                previous_price is not None
                and current_price is not None
                and current_price < previous_price
            )

            conn.execute(
                """
                INSERT INTO seen_matches (watch_id, property_token, last_price, first_seen_at, last_seen_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(watch_id, property_token)
                DO UPDATE SET last_price = excluded.last_price, last_seen_at = excluded.last_seen_at
                """,
                (watch_id, token, current_price, now, now),
            )

            if new_match or price_drop:
                title = "New matching hotel" if new_match else "Price dropped"
                price_text = result.get("nightly_price_text") or (f"{current_price:.2f}" if current_price is not None else "Unknown price")
                message = f"{title}: {result['name']} — {price_text}"
                event_payload = {
                    "watch_id": watch_id,
                    "watch_name": row["name"],
                    "result": result,
                    "previous_price": previous_price,
                    "new_match": new_match,
                    "price_drop": price_drop,
                }
                create_event(watch_id, "match", message, event_payload)

                email_to = (notifications.get("email") or "").strip()
                if email_to:
                    try:
                        notify_email(f"Hotel alert: {title}", message, email_to)
                    except Exception as exc:
                        create_event(watch_id, "error", f"Email notification failed: {exc}", {"watch_name": row["name"]})

                webhook_url = (notifications.get("webhook_url") or DEFAULT_WEBHOOK_URL or "").strip()
                if webhook_url:
                    try:
                        notify_webhook(message, event_payload, webhook_url)
                    except Exception as exc:
                        create_event(watch_id, "error", f"Webhook notification failed: {exc}", {"watch_name": row["name"]})

        conn.execute(
            "UPDATE watches SET last_checked_at = ?, updated_at = ? WHERE id = ?",
            (now, now, watch_id),
        )
        conn.commit()


def watcher_loop() -> None:
    while True:
        try:
            with _db_lock, closing(db_connect()) as conn:
                watches = conn.execute(
                    "SELECT * FROM watches WHERE status = 'active' ORDER BY created_at DESC"
                ).fetchall()
            for row in watches:
                evaluate_watch(row)
        except Exception as exc:
            print(f"[watcher] {exc}")
        time.sleep(POLL_LOOP_SECONDS)


@app.get("/")
def home() -> str:
    return render_template("index.html")


@app.get("/api/health")
def health() -> Any:
    return jsonify({
        "ok": True,
        "serpapi_configured": bool(SERPAPI_API_KEY),
        "poll_loop_seconds": POLL_LOOP_SECONDS,
        "time": utc_now_iso(),
    })


@app.post("/api/geocode")
def geocode() -> Any:
    payload = request.get_json(force=True, silent=True) or {}
    query = (payload.get("query") or "").strip()
    if not query:
        return jsonify({"error": "Query is required."}), 400

    params = {
        "q": query,
        "format": "jsonv2",
        "limit": 5,
    }
    response = requests.get(
        NOMINATIM_URL,
        params=params,
        headers={"User-Agent": USER_AGENT, "Referer": request.host_url.rstrip("/")},
        timeout=20,
    )
    response.raise_for_status()
    data = response.json()
    items = [
        {
            "display_name": item.get("display_name"),
            "lat": float(item["lat"]),
            "lon": float(item["lon"]),
            "boundingbox": [float(v) for v in item.get("boundingbox", [])],
        }
        for item in data
    ]
    return jsonify({"results": items})


@app.post("/api/search")
def api_search() -> Any:
    payload = request.get_json(force=True, silent=True) or {}
    try:
        results, raw = call_serpapi(payload)
    except Exception as exc:
        return jsonify({"error": str(exc)}), 400

    return jsonify({
        "count": len(results),
        "results": [item.as_dict() for item in results],
        "next_page_token": raw.get("serpapi_pagination", {}).get("next_page_token") or raw.get("next_page_token"),
        "search_metadata": raw.get("search_metadata", {}),
    })


@app.get("/api/watches")
def list_watches() -> Any:
    with _db_lock, closing(db_connect()) as conn:
        rows = conn.execute("SELECT * FROM watches ORDER BY created_at DESC").fetchall()
    return jsonify({
        "watches": [
            {
                "id": row["id"],
                "name": row["name"],
                "criteria": json.loads(row["criteria_json"]),
                "notifications": json.loads(row["notifications_json"]),
                "status": row["status"],
                "last_checked_at": row["last_checked_at"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }
            for row in rows
        ]
    })


@app.post("/api/watches")
def create_watch() -> Any:
    payload = request.get_json(force=True, silent=True) or {}
    name = (payload.get("name") or "").strip() or "Untitled watch"
    criteria = payload.get("criteria") or {}
    notifications = payload.get("notifications") or {}

    try:
        validate_bounds(criteria.get("bounds")) if criteria.get("bounds") else None
        if not (criteria.get("query") or "").strip():
            raise ValueError("Query is required.")
    except Exception as exc:
        return jsonify({"error": str(exc)}), 400

    watch_id = str(uuid.uuid4())
    now = utc_now_iso()
    with _db_lock, closing(db_connect()) as conn:
        conn.execute(
            "INSERT INTO watches (id, name, criteria_json, notifications_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            (watch_id, name, json.dumps(criteria), json.dumps(notifications), now, now),
        )
        conn.commit()

    return jsonify({"ok": True, "id": watch_id})


@app.delete("/api/watches/<watch_id>")
def delete_watch(watch_id: str) -> Any:
    with _db_lock, closing(db_connect()) as conn:
        conn.execute("DELETE FROM watches WHERE id = ?", (watch_id,))
        conn.execute("DELETE FROM seen_matches WHERE watch_id = ?", (watch_id,))
        conn.commit()
    return jsonify({"ok": True})


@app.get("/api/events")
def get_events() -> Any:
    after = request.args.get("after")
    query = "SELECT * FROM events"
    params: list[Any] = []
    if after:
        query += " WHERE created_at > ?"
        params.append(after)
    query += " ORDER BY created_at ASC LIMIT 100"

    with _db_lock, closing(db_connect()) as conn:
        rows = conn.execute(query, params).fetchall()

    events = [
        {
            "id": row["id"],
            "watch_id": row["watch_id"],
            "event_type": row["event_type"],
            "message": row["message"],
            "payload": json.loads(row["payload_json"]),
            "created_at": row["created_at"],
        }
        for row in rows
    ]
    return jsonify({"events": events})


init_db()
if WATCHER_ENABLED:
    _watcher_thread = threading.Thread(target=watcher_loop, daemon=True)
    _watcher_thread.start()


if __name__ == "__main__":
    app.run(
        host=os.getenv("APP_HOST", "127.0.0.1"),
        port=int(os.getenv("APP_PORT", os.getenv("PORT", "5000"))),
        debug=False,
    )
