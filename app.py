# app.py — India AQI Intelligence Backend
# FastAPI + XGBoost + Weather + Sentinel-5P

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel
from fastapi.middleware.cors import CORSMiddleware
from database import (
    save_prediction, get_location_history, get_national_history,
    get_aqi_history, get_available_locations, get_aqi_summary,
    search_location_by_name, get_latest_india_snapshot
)
from ai_assistant import answer_aqi_question
from database import supabase as _supabase_client

import joblib
import pandas as pd
import requests
import time
import os
import threading
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout
from datetime import datetime, timezone

from typing import Optional

from weather import get_weather
from pollution import get_pollution
from sentinel import get_sentinel
from feature_generator import generate_features
from core_logic import get_aqi_category, validate_comparison_cities


# ============================================================
# PATHS
# ============================================================

MODEL_PATH = "aqi_model.pkl"
FEATURE_PATH = "feature_names.pkl"


# ============================================================
# LOAD MODEL
# ============================================================

print("Loading XGBoost model...")
model = joblib.load(MODEL_PATH)

print("Loading feature names...")
feature_names = joblib.load(FEATURE_PATH)

print(f"Model features loaded: {len(feature_names)}")


# ============================================================
# SENTINEL TIMEOUT WRAPPER
# ============================================================

_SENTINEL_TIMEOUT = 25  # seconds — hard cap so server never hangs
_sentinel_executor = ThreadPoolExecutor(max_workers=4)

SENTINEL_FALLBACK = {
    "sentinel_tropospheric_NO2_column_number_density": 0,
    "sentinel_SO2_column_number_density": 0,
    "sentinel_CO_column_number_density": 0,
    "sentinel_O3_column_number_density": 0,
    "sentinel_tropospheric_HCHO_column_number_density": 0,
    "sentinel_observation_time": None,
    "sentinel_source": "Sentinel-5P NRTI",
    "sentinel_status": "Unavailable — using fallback"
}

def get_sentinel_safe(lat: float, lon: float) -> dict:
    """Call get_sentinel() in a thread with a hard timeout.
    Returns fallback zeros instead of blocking forever."""
    try:
        future = _sentinel_executor.submit(get_sentinel, lat, lon)
        return future.result(timeout=_SENTINEL_TIMEOUT)
    except FuturesTimeout:
        print(f"[WARN] Sentinel timed out ({_SENTINEL_TIMEOUT}s) for ({lat}, {lon})")
        return {**SENTINEL_FALLBACK, "sentinel_status": "Timeout — fallback values used"}
    except Exception as e:
        print(f"[WARN] Sentinel error ({lat}, {lon}): {e}")
        return {**SENTINEL_FALLBACK, "sentinel_status": f"Error: {str(e)[:80]}"}


# ============================================================
# IN-MEMORY CACHE
# ============================================================

# {cache_key: {"data": ..., "ts": unix_time}}
_cache = {}
CACHE_TTL = 1800  # 30 minutes
_local_history = {}
_search_cache = {}
SEARCH_CACHE_TTL = 900
_sweeper_started = False


def _cache_key(lat, lon, precision=2):
    return f"{round(lat, precision)}_{round(lon, precision)}"


def _get_cached(key):
    entry = _cache.get(key)
    if entry and (time.time() - entry["ts"]) < CACHE_TTL:
        return entry["data"]
    return None


def _set_cache(key, data):
    _cache[key] = {"data": data, "ts": time.time()}


def _record_local_history(lat, lon, result):
    key = _cache_key(lat, lon)
    _local_history.setdefault(key, []).append({
        "time": result["generated_at"],
        "aqi": result["prediction"]["aqi"],
        "category": result["prediction"]["category"],
        "pm25": result["pollution"].get("pm25_ugm3"),
        "pm10": result["pollution"].get("pm10_ugm3", result["pollution"].get("dust_ugm3")),
        "co": result["pollution"].get("co_ugm3"),
        "no2": result["pollution"].get("no2_ugm3"),
        "so2": result["pollution"].get("so2_ugm3"),
        "o3": result["pollution"].get("o3_ugm3"),
    })


def _get_search_cached(query):
    entry = _search_cache.get(query)
    if entry and (time.time() - entry["ts"]) < SEARCH_CACHE_TTL:
        return entry["data"]
    return None


def _to_float_or_none(value):
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _bucket_start(timestamp: datetime, interval_minutes: int) -> datetime:
    minute_bucket = (timestamp.minute // interval_minutes) * interval_minutes
    return timestamp.replace(minute=minute_bucket, second=0, microsecond=0)


def _aggregate_history_rows(rows: list[dict], interval_minutes: int = 30) -> list[dict]:
    """Aggregate raw history rows into fixed time buckets (default 30 min)."""
    if interval_minutes < 5 or interval_minutes > 1440:
        interval_minutes = 30

    buckets: dict[str, dict] = {}

    for row in rows:
        raw_time = row.get("time")
        if not raw_time:
            continue
        try:
            dt = datetime.fromisoformat(str(raw_time).replace("Z", "+00:00"))
        except ValueError:
            continue

        bucket_dt = _bucket_start(dt, interval_minutes)
        bucket_key = bucket_dt.isoformat()

        entry = buckets.setdefault(bucket_key, {
            "time": bucket_key,
            "aqi_sum": 0.0,
            "aqi_count": 0,
            "co_sum": 0.0,
            "co_count": 0,
            "no2_sum": 0.0,
            "no2_count": 0,
            "so2_sum": 0.0,
            "so2_count": 0,
            "o3_sum": 0.0,
            "o3_count": 0,
            "pm25_sum": 0.0,
            "pm25_count": 0,
            "pm10_sum": 0.0,
            "pm10_count": 0,
            "dust_sum": 0.0,
            "dust_count": 0,
        })

        aqi = _to_float_or_none(row.get("aqi"))
        if aqi is not None:
            entry["aqi_sum"] += aqi
            entry["aqi_count"] += 1

        co = _to_float_or_none(row.get("co"))
        if co is not None:
            entry["co_sum"] += co
            entry["co_count"] += 1

        no2 = _to_float_or_none(row.get("no2"))
        if no2 is not None:
            entry["no2_sum"] += no2
            entry["no2_count"] += 1

        so2 = _to_float_or_none(row.get("so2"))
        if so2 is not None:
            entry["so2_sum"] += so2
            entry["so2_count"] += 1

        o3 = _to_float_or_none(row.get("o3"))
        if o3 is not None:
            entry["o3_sum"] += o3
            entry["o3_count"] += 1

        pm25 = _to_float_or_none(row.get("pm25"))
        if pm25 is not None:
            entry["pm25_sum"] += pm25
            entry["pm25_count"] += 1

        pm10 = _to_float_or_none(row.get("pm10"))
        if pm10 is not None:
            entry["pm10_sum"] += pm10
            entry["pm10_count"] += 1

        dust = _to_float_or_none(row.get("dust"))
        if dust is not None:
            entry["dust_sum"] += dust
            entry["dust_count"] += 1

    output = []
    for key in sorted(buckets.keys()):
        b = buckets[key]
        output.append({
            "time": b["time"],
            "aqi": round(b["aqi_sum"] / b["aqi_count"], 2) if b["aqi_count"] else None,
            "category": get_aqi_category(b["aqi_sum"] / b["aqi_count"]) if b["aqi_count"] else None,
            "co": round(b["co_sum"] / b["co_count"], 4) if b["co_count"] else None,
            "no2": round(b["no2_sum"] / b["no2_count"], 4) if b["no2_count"] else None,
            "so2": round(b["so2_sum"] / b["so2_count"], 4) if b["so2_count"] else None,
            "o3": round(b["o3_sum"] / b["o3_count"], 4) if b["o3_count"] else None,
            "pm25": round(b["pm25_sum"] / b["pm25_count"], 4) if b["pm25_count"] else None,
            "pm10": round(b["pm10_sum"] / b["pm10_count"], 4) if b["pm10_count"] else None,
            "dust": round(b["dust_sum"] / b["dust_count"], 4) if b["dust_count"] else None,
        })
    return output


# ============================================================
# FASTAPI
# ============================================================

app = FastAPI(
    title="India Air Quality Intelligence API",
    version="3.0",
    description="Real-time AQI prediction using XGBoost + Weather + Sentinel-5P"
)


# ============================================================
# CORS
# ============================================================

_cors_origins = [origin.strip() for origin in os.getenv("AQI_CORS_ORIGINS", "http://127.0.0.1:3000,http://localhost:3000,http://127.0.0.1:3001,http://localhost:3001").split(",") if origin.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ============================================================
# REQUEST MODEL
# ============================================================

class LocationInput(BaseModel):
    latitude: float
    longitude: float
    city: Optional[str] = None
    village: Optional[str] = None
    district: Optional[str] = None
    state: Optional[str] = None


# ============================================================
# AQI CATEGORY
# ============================================================

# ============================================================
# HOME
# ============================================================

@app.get("/")
def home():
    return {
        "status": "Running",
        "service": "India Air Quality Intelligence",
        "model": "XGBoost",
        "features": len(feature_names),
        "endpoints": [
            "/predict-location",
            "/geocode",
            "/search",
                "/metro-cities",
                "/compare",
            "/india-grid",
            "/health",
            "/location-history"
        ]
    }


# ============================================================
# HEALTH
# ============================================================

@app.get("/health")
def health():
    return {
        "status": "healthy",
        "model_loaded": model is not None,
        "feature_count": len(feature_names),
        "cache_entries": len(_cache),
        "timestamp": datetime.now().isoformat()
    }


# ============================================================
# REVERSE GEOCODING
# ============================================================

@app.get("/geocode")
def reverse_geocode(lat: float = Query(...), lon: float = Query(...)):
    """Reverse geocode coordinates to place name using Nominatim."""
    try:
        url = "https://nominatim.openstreetmap.org/reverse"
        params = {
            "lat": lat,
            "lon": lon,
            "format": "json",
            "zoom": 10,
            "addressdetails": 1
        }
        headers = {"User-Agent": "IndiaAQIIntelligence/3.0"}
        r = requests.get(url, params=params, headers=headers, timeout=10)
        r.raise_for_status()
        data = r.json()

        addr = data.get("address", {})
        place = (
            addr.get("village")
            or addr.get("town")
            or addr.get("city")
            or addr.get("county")
            or addr.get("state_district")
            or "Unknown"
        )
        district = (
            addr.get("county")
            or addr.get("state_district")
            or addr.get("district")
            or ""
        )
        state = addr.get("state", "")
        country = addr.get("country", "India")

        return {
            "place": place,
            "district": district,
            "state": state,
            "country": country,
            "display_name": data.get("display_name", ""),
            "latitude": lat,
            "longitude": lon
        }

    except Exception as e:
        return {
            "place": f"{round(lat, 4)}°N, {round(lon, 4)}°E",
            "district": "",
            "state": "",
            "country": "India",
            "display_name": "",
            "latitude": lat,
            "longitude": lon,
            "error": str(e)
        }


# ============================================================
# LOCATION SEARCH
# ============================================================

@app.get("/search")
def search_location(q: str = Query(..., min_length=2)):
    """Search Indian locations using Nominatim geocoding."""
    normalized_query = " ".join(q.strip().lower().split())
    cached = _get_search_cached(normalized_query)
    if cached is not None:
        return {"results": cached, "query": q, "from_cache": True}
    try:
        url = "https://nominatim.openstreetmap.org/search"
        params = {
            "q": f"{q}, India",
            "format": "json",
            "addressdetails": 1,
            "limit": 8,
            "countrycodes": "in"
        }
        headers = {"User-Agent": "IndiaAQIIntelligence/3.0"}
        r = requests.get(url, params=params, headers=headers, timeout=5)
        r.raise_for_status()
        results = r.json()

        places = []
        for item in results:
            addr = item.get("address", {})
            place = (
                addr.get("village")
                or addr.get("town")
                or addr.get("city")
                or addr.get("county")
                or item.get("name", "Unknown")
            )
            places.append({
                "place": place,
                "district": addr.get("county") or addr.get("state_district") or "",
                "state": addr.get("state", ""),
                "country": addr.get("country", "India"),
                "latitude": float(item["lat"]),
                "longitude": float(item["lon"]),
                "display_name": item.get("display_name", "")
            })

        _search_cache[normalized_query] = {"data": places, "ts": time.time()}
        return {"results": places, "query": q, "from_cache": False}

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Search failed: {str(e)}")


# ============================================================
# CORE PREDICTION FUNCTION
# ============================================================

def _predict_for_location(lat: float, lon: float, city: str = None, village: str = None, district: str = None, state: str = None):
    """Core function: fetch data, generate features, run XGBoost.
    Weather + Pollution + Sentinel run in PARALLEL to minimize latency.
    Second call to same location returns from cache instantly.
    """

    # Check cache first — instant return
    key = _cache_key(lat, lon)
    cached = _get_cached(key)
    if cached:
        cached["from_cache"] = True
        return cached

    # ── Parallel fetch: Weather + Pollution + Sentinel ─────────
    with ThreadPoolExecutor(max_workers=3) as pool:
        future_weather    = pool.submit(get_weather,  lat, lon)
        future_pollution  = pool.submit(get_pollution, lat, lon)
        future_sentinel   = pool.submit(get_sentinel_safe, lat, lon)

        # Weather (fast, must succeed)
        try:
            weather = future_weather.result(timeout=15)
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Weather API failed: {str(e)}")

        # Pollution (fast, must succeed)
        try:
            pollution = future_pollution.result(timeout=15)
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Pollution API failed: {str(e)}")

        # Sentinel (slow — already has its own 25s internal timeout via get_sentinel_safe)
        try:
            sentinel = future_sentinel.result(timeout=40)
        except Exception:
            sentinel = {**SENTINEL_FALLBACK, "sentinel_status": "Parallel fetch failed — fallback"}

    # Generate features
    df = generate_features(lat=lat, lon=lon, weather=weather, pollution=pollution, sentinel=sentinel)

    # Validate
    missing = [col for col in feature_names if col not in df.columns]
    if missing:
        raise HTTPException(status_code=500, detail={"error": "Missing model features", "missing": missing})

    df = df[feature_names]

    # Predict
    try:
        prediction = model.predict(df)
        aqi = float(prediction[0])
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Model prediction failed: {str(e)}")

    category = get_aqi_category(aqi)

    # ==========================================
    # SAVE RESULT TO SUPABASE
    # ==========================================
    try:
        database_result = save_prediction(
            latitude=lat,
            longitude=lon,
            aqi=aqi,
            category=category,
            weather=weather,
            pollution=pollution,
            sentinel=sentinel,
            city=city,
            village=village,
            district=district,
            state=state
        )
    except Exception as e:
        print(f"[WARN] Supabase save failed: {e}")
        database_result = {"saved": False, "location_id": None, "aqi_observation_id": None}

    result = {
        "location": {"latitude": lat, "longitude": lon},
        "prediction": {"aqi": round(aqi, 2), "category": category},
        "weather": weather,
        "pollution": pollution,
        "sentinel": sentinel,
        "model": {"name": "XGBoost", "feature_count": len(feature_names)},
        "database": {
            "saved": database_result.get("saved", False),
            "location_id": database_result.get("location_id"),
            "aqi_observation_id": database_result.get("aqi_observation_id")
        },
        "generated_at": datetime.now().isoformat(),
        "source_timestamp": weather.get("time", datetime.now().isoformat()),
        "processing_timestamp": datetime.now().isoformat(),
        "prediction_type": "predicted",
        "model_version": "XGBoost v1.0",
        "status": "success",
        "from_cache": False
    }

    _set_cache(key, result)
    _record_local_history(lat, lon, result)
    return result


# ============================================================
# PREDICT LOCATION ENDPOINT
# ============================================================

@app.post("/predict-location")
def predict_location(data: LocationInput):
    lat = data.latitude
    lon = data.longitude

    if not (6.0 <= lat <= 37.5 and 68.0 <= lon <= 97.5):
        raise HTTPException(status_code=400, detail="Coordinates are outside India.")

    return _predict_for_location(
        lat=lat, 
        lon=lon, 
        city=data.city, 
        village=data.village, 
        district=data.district, 
        state=data.state
    )


# ============================================================
# HISTORY ENDPOINT
# ============================================================

@app.get("/location-history")
def location_history(lat: float, lon: float, days: int = 30, interval_minutes: int = 30):
    """
    Fetch historical AQI and pollution data from Supabase for a location.
    """
    try:
        history = get_location_history(lat, lon, days)
        if not history:
            history = _local_history.get(_cache_key(lat, lon), [])
        return {"status": "success", "data": _aggregate_history_rows(history, interval_minutes)}
    except Exception as e:
        local_rows = _local_history.get(_cache_key(lat, lon), [])
        return {"status": "local", "data": _aggregate_history_rows(local_rows, interval_minutes)}


@app.get("/pollutant-history")
def pollutant_history(lat: float, lon: float, days: int = 30, interval_minutes: int = 30):
    """Return stored pollutant observations for the selected location."""
    if days < 1 or days > 365:
        raise HTTPException(status_code=400, detail="Days must be between 1 and 365.")
    try:
        history = get_location_history(lat, lon, days)
        if not history:
            history = _local_history.get(_cache_key(lat, lon), [])
        bucketed = _aggregate_history_rows(history, interval_minutes)
        return {
            "status": "success",
            "data": [
                {
                    "time": row.get("time"),
                    "pm25": row.get("pm25"),
                    "pm10": row.get("pm10", row.get("dust")),
                    "pm25": row.get("pm25"),
                    "pm10": row.get("pm10", row.get("dust")),
                    "no2": row.get("no2"),
                    "o3": row.get("o3"),
                    "so2": row.get("so2"),
                    "co": row.get("co"),
                }
                for row in bucketed
            ],
        }
    except Exception as e:
        local = _local_history.get(_cache_key(lat, lon), [])
        bucketed_local = _aggregate_history_rows(local, interval_minutes)
        return {"status": "local", "data": [
            {key: row.get(key) for key in ("time", "pm25", "pm10", "no2", "o3", "so2", "co")}
            for row in bucketed_local
        ]}


@app.get("/india-history")
def india_history(days: int = 1, interval_minutes: int = 30):
    """
    National aggregate history. Each point is mean AQI/pollutants across India grid for the time bucket.
    """
    if days < 1 or days > 30:
        raise HTTPException(status_code=400, detail="Days must be between 1 and 30.")

    try:
        rows = get_national_history(days)
        return {"status": "success", "data": _aggregate_history_rows(rows, interval_minutes)}
    except Exception:
        local_rows = []
        for values in _local_history.values():
            local_rows.extend(values)
        return {"status": "local", "data": _aggregate_history_rows(local_rows, interval_minutes)}


@app.get("/india-pollutant-history")
def india_pollutant_history(days: int = 1, interval_minutes: int = 30):
    if days < 1 or days > 30:
        raise HTTPException(status_code=400, detail="Days must be between 1 and 30.")

    try:
        rows = get_national_history(days)
        bucketed = _aggregate_history_rows(rows, interval_minutes)
    except Exception:
        local_rows = []
        for values in _local_history.values():
            local_rows.extend(values)
        bucketed = _aggregate_history_rows(local_rows, interval_minutes)

    return {
        "status": "success",
        "data": [
            {
                "time": row.get("time"),
                "pm25": row.get("pm25"),
                "pm10": row.get("pm10", row.get("dust")),
                "no2": row.get("no2"),
                "o3": row.get("o3"),
                "so2": row.get("so2"),
                "co": row.get("co"),
            }
            for row in bucketed
        ],
    }


def _background_sweeper_loop():
    while True:
        started = datetime.now().isoformat()
        print(f"[SWEEPER] {started} - starting India 30-minute sweep")
        success = 0
        errors = 0
        for lat, lon in INDIA_GRID_POINTS:
            try:
                _predict_for_location(lat, lon)
                success += 1
            except Exception as exc:
                errors += 1
                print(f"[SWEEPER] Failed ({lat},{lon}): {exc}")
            time.sleep(1)
        print(f"[SWEEPER] complete: success={success}, errors={errors}")
        time.sleep(1800)


@app.on_event("startup")
def startup_background_sweeper():
    global _sweeper_started
    enable_sweeper = os.getenv("AQI_ENABLE_BACKGROUND_SWEEPER", "true").lower() in ("1", "true", "yes")
    if not enable_sweeper or _sweeper_started:
        return
    worker = threading.Thread(target=_background_sweeper_loop, daemon=True, name="india-grid-sweeper")
    worker.start()
    _sweeper_started = True
    print("[SWEEPER] Background 30-minute India sweeper started")


# ============================================================
# GET ENDPOINT (for easy browser/frontend calls)
# ============================================================

@app.get("/predict-location")
def predict_location_get(lat: float = Query(...), lon: float = Query(...)):
    if not (6.0 <= lat <= 37.5 and 68.0 <= lon <= 97.5):
        raise HTTPException(status_code=400, detail="Coordinates are outside India.")
    return _predict_for_location(lat, lon)


# ============================================================
# METRO CITIES SNAPSHOT
# ============================================================

METRO_CITIES = {
    "Ahmedabad": (23.0225, 72.5714),
    "Bangalore": (12.9716, 77.5946),
    "Chennai": (13.0827, 80.2707),
    "Hyderabad": (17.3850, 78.4867),
    "Kolkata": (22.5726, 88.3639),
    "Mumbai": (19.0760, 72.8777),
    "New Delhi": (28.6139, 77.2090),
    "Pune": (18.5204, 73.8567),
}


@app.get("/metro-cities")
def metro_cities():
    """Return the latest AQI snapshot for the predefined metro cities."""
    def fetch_city(item):
        name, (lat, lon) = item
        try:
            result = _predict_for_location(lat, lon, city=name)
            return name, {
                "aqi": result["prediction"]["aqi"],
                "temp": result["weather"].get("temperature_2m"),
                "humidity": result["weather"].get("humidity_percent"),
            }
        except Exception:
            return name, None

    with ThreadPoolExecutor(max_workers=len(METRO_CITIES)) as pool:
        results = dict(pool.map(fetch_city, METRO_CITIES.items()))
    return {"status": "success", "data": results}


@app.get("/compare")
def compare_cities(cities: str = Query(..., description="Comma-separated metro city names")):
    """Return live AQI snapshots for two to five configured metro cities."""
    try:
        requested = validate_comparison_cities(cities.split(","), METRO_CITIES)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    def fetch_city(name):
        lat, lon = METRO_CITIES[name]
        result = _predict_for_location(lat, lon, city=name)
        return name, {
            "latitude": lat,
            "longitude": lon,
            "aqi": result["prediction"]["aqi"],
            "category": result["prediction"]["category"],
            "temp": result["weather"].get("temperature_2m"),
            "humidity": result["weather"].get("humidity_percent"),
            "generated_at": result["generated_at"],
        }

    try:
        with ThreadPoolExecutor(max_workers=len(requested)) as pool:
            results = dict(pool.map(fetch_city, requested))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Comparison data unavailable: {exc}")
    return {"status": "success", "data": results}


# ============================================================
# INDIA GRID — NATIONAL AQI MAP
# ============================================================

# Grid cache
_grid_cache = {"data": None, "ts": 0}
GRID_TTL = 3600  # 1 hour

# India bounding box grid points (approx 1.5° spacing = ~60 points)
INDIA_GRID_POINTS = []
for _lat in [8.0, 9.5, 11.0, 12.5, 14.0, 15.5, 17.0, 18.5, 20.0, 21.5, 23.0, 24.5, 26.0, 27.5, 29.0, 30.5, 32.0, 34.0]:
    for _lon in [72.5, 74.0, 75.5, 77.0, 78.5, 80.0, 81.5, 83.0, 84.5, 86.0, 87.5, 89.0, 91.5, 94.0]:
        # Basic India polygon filter (rough)
        if 6.5 <= _lat <= 36.5 and 68.5 <= _lon <= 97.0:
            INDIA_GRID_POINTS.append((_lat, _lon))


@app.get("/india-grid")
def india_grid():
    """
    Returns AQI predictions for a spatial grid across India.
    Cached for 1 hour to avoid API hammering.
    """
    now = time.time()

    # Return cached grid if fresh
    cached_points = _grid_cache["data"]
    cache_has_component_fields = bool(cached_points) and (
        "pollution" in cached_points[0] and "sentinel" in cached_points[0]
    )

    if cached_points and (now - _grid_cache["ts"]) < GRID_TTL and cache_has_component_fields:
        return {
            "status": "success",
            "from_cache": True,
            "updated_at": datetime.fromtimestamp(_grid_cache["ts"]).isoformat(),
            "points": cached_points
        }

    points = []
    errors = 0

    for lat, lon in INDIA_GRID_POINTS:
        try:
            result = _predict_for_location(lat, lon)
            points.append({
                "lat": lat,
                "lon": lon,
                "aqi": result["prediction"]["aqi"],
                "category": result["prediction"]["category"],
                "pollution": {
                    "co_ugm3": result["pollution"].get("co_ugm3"),
                    "no2_ugm3": result["pollution"].get("no2_ugm3"),
                    "so2_ugm3": result["pollution"].get("so2_ugm3"),
                    "o3_ugm3": result["pollution"].get("o3_ugm3"),
                    "pm25_ugm3": result["pollution"].get("pm25_ugm3"),
                    "pm10_ugm3": result["pollution"].get("pm10_ugm3"),
                },
                "sentinel": {
                    "sentinel_tropospheric_NO2_column_number_density": result["sentinel"].get("sentinel_tropospheric_NO2_column_number_density"),
                    "sentinel_SO2_column_number_density": result["sentinel"].get("sentinel_SO2_column_number_density"),
                    "sentinel_CO_column_number_density": result["sentinel"].get("sentinel_CO_column_number_density"),
                    "sentinel_O3_column_number_density": result["sentinel"].get("sentinel_O3_column_number_density"),
                    "sentinel_tropospheric_HCHO_column_number_density": result["sentinel"].get("sentinel_tropospheric_HCHO_column_number_density"),
                }
            })
        except Exception:
            errors += 1
            continue

    _grid_cache["data"] = points
    _grid_cache["ts"] = now

    return {
        "status": "success",
        "from_cache": False,
        "updated_at": datetime.now().isoformat(),
        "points": points,
        "total": len(points),
        "errors": errors
    }


# ============================================================
# NEW: /api/aqi/* ENDPOINTS
# ============================================================

class AskRequest(BaseModel):
    question: str


def _days_to_interval_minutes(days: int) -> int:
    """Pick a sensible aggregation interval based on requested range."""
    if days <= 1:
        return 30          # 30-min points for 24h
    elif days <= 7:
        return 60          # hourly for 7 days
    elif days <= 30:
        return 180         # 3-hourly for 30 days
    elif days <= 90:
        return 360         # 6-hourly for 3 months
    elif days <= 180:
        return 720         # 12-hourly for 6 months
    else:
        return 1440        # daily for 1 year


@app.get("/api/aqi/latest")
def api_aqi_latest(lat: float = Query(None), lon: float = Query(None), location: str = Query(None)):
    """
    Latest AQI for a specific location (by coords or name).
    Shows data type (predicted/observed) and freshness.
    """
    try:
        if lat is not None and lon is not None:
            # We try to get metadata from DB if it exists
            result = _predict_for_location(lat, lon)
            return {
                "status": "success",
                "location_id": result["database"]["location_id"],
                "location_name": result.get("location_name", ""),
                "city": result.get("city", ""),
                "district": result.get("district", ""),
                "state": result.get("state", ""),
                "latitude": lat,
                "longitude": lon,
                "aqi": result["prediction"]["aqi"],
                "category": result["prediction"]["category"],
                "pm25": result["pollution"].get("pm25_ugm3"),
                "pm10": result["pollution"].get("pm10_ugm3") or result["pollution"].get("dust_ugm3"),
                "no2": result["pollution"].get("no2_ugm3"),
                "so2": result["pollution"].get("so2_ugm3"),
                "co": result["pollution"].get("co_ugm3"),
                "o3": result["pollution"].get("o3_ugm3"),
                "timestamp": result["generated_at"],
                "source_timestamp": result.get("sentinel", {}).get("sentinel_observation_time") or result["generated_at"],
                "processing_timestamp": result["generated_at"],
                "prediction_type": "predicted",
                "model_version": "XGBoost v1.0",
                "data_source": "Open-Meteo + Sentinel-5P",
                "from_cache": result.get("from_cache", False),
            }
        raise HTTPException(status_code=400, detail="Provide lat+lon or location name")
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/aqi/india")
def api_aqi_india():
    """
    Latest India-wide AQI snapshot directly from the historical DB.
    Returns grid points with AQI, category, coords, and data type.
    """
    try:
        points = get_latest_india_snapshot()
        return {
            "status": "success",
            "updated_at": datetime.now().isoformat(),
            "from_cache": False,
            "prediction_type": "predicted",
            "model_version": "XGBoost v1.0",
            "data_source": "Open-Meteo + Sentinel-5P",
            "note": "Values are ML predictions, not official CPCB ground measurements.",
            "points": points,
            "total": len(points),
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/aqi/history")
def api_aqi_history(
    location: str = Query(..., description="City or location name"),
    start: str = Query(None, description="Start date (YYYY-MM-DD or ISO)"),
    end: str = Query(None, description="End date (YYYY-MM-DD or ISO)"),
    metric: str = Query("aqi", description="aqi|pm25|pm10|no2|so2|co|o3"),
    interval: int = Query(None, description="Aggregation interval in minutes (auto if omitted)"),
    days: int = Query(None, description="Shortcut: number of days back from now"),
):
    """
    Historical AQI/pollutant data for a named location.
    Supports: 24H, 7D, 30D, 3M, 6M, 1Y, custom date range.
    Server-side aggregation applied automatically for large ranges.
    """
    if metric not in ("aqi", "pm25", "pm10", "no2", "so2", "co", "o3"):
        raise HTTPException(status_code=400, detail="Invalid metric. Use: aqi, pm25, pm10, no2, so2, co, o3")

    now = datetime.now(timezone.utc) if hasattr(datetime.now(timezone.utc), 'utcoffset') else datetime.utcnow().replace(tzinfo=__import__('datetime').timezone.utc)

    # Resolve time range
    if days is not None:
        if not 1 <= days <= 365:
            raise HTTPException(status_code=400, detail="days must be between 1 and 365")
        from datetime import timedelta as _td
        start_dt = now - _td(days=days)
        end_dt = now
    elif start and end:
        try:
            start_dt = datetime.fromisoformat(start.replace("Z", "+00:00"))
            end_dt = datetime.fromisoformat(end.replace("Z", "+00:00"))
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD or ISO 8601.")
        if (end_dt - start_dt).days > 365:
            raise HTTPException(status_code=400, detail="Date range cannot exceed 1 year.")
    else:
        from datetime import timedelta as _td
        start_dt = now - _td(days=1)
        end_dt = now
        days = 1

    days_requested = int((end_dt - start_dt).total_seconds() / 86400) + 1
    interval_mins = interval if interval else _days_to_interval_minutes(days_requested)

    try:
        rows = get_aqi_history(
            location_name=location,
            start_time=start_dt.isoformat(),
            end_time=end_dt.isoformat(),
            metric=metric,
        )

        if not rows:
            return {
                "status": "no_data",
                "location": location,
                "metric": metric,
                "start": start_dt.isoformat(),
                "end": end_dt.isoformat(),
                "data": [],
                "message": f"No historical {metric.upper()} data found for '{location}' in the requested range.",
            }

        # Apply server-side aggregation for large ranges
        aggregated = _aggregate_history_rows(
            [{"time": r["time"], metric: r.get("value"), **r} for r in rows],
            interval_minutes=interval_mins
        )

        # Add prediction_type to each row
        pred_types = list(set(r.get("prediction_type", "predicted") for r in rows))

        return {
            "status": "success",
            "location": location,
            "metric": metric,
            "start": start_dt.isoformat(),
            "end": end_dt.isoformat(),
            "interval_minutes": interval_mins,
            "prediction_type": "/".join(pred_types),
            "model": "XGBoost v1.0",
            "data_source": "Open-Meteo + Sentinel-5P",
            "note": "ML predictions, not official CPCB measurements.",
            "record_count": len(aggregated),
            "data": [
                {
                    "time": row["time"],
                    "value": row.get(metric) or row.get("aqi"),
                    "category": row.get("category"),
                    "pm25": row.get("pm25"),
                    "pm10": row.get("pm10") or row.get("dust"),
                    "no2": row.get("no2"),
                    "so2": row.get("so2"),
                    "co": row.get("co"),
                    "o3": row.get("o3"),
                }
                for row in aggregated
            ],
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"History query failed: {str(e)}")


@app.get("/api/aqi/locations")
def api_aqi_locations(
    state: str = Query(None), 
    district: str = Query(None),
    city: str = Query(None),
    location_type: str = Query(None),
    limit: int = Query(500)
):
    """
    Return list of known locations that have AQI history in the database.
    """
    if limit > 500:
        limit = 500
    try:
        locations = get_available_locations(
            state=state, 
            district=district, 
            city=city, 
            location_type=location_type, 
            limit=limit
        )
        return {
            "status": "success",
            "count": len(locations),
            "locations": locations,
        }
    except Exception as e:
        return {
            "status": "error",
            "message": str(e)
        }


@app.get("/api/aqi/summary")
def api_aqi_summary(location: str = Query(...), days: int = Query(7)):
    """
    Summary stats for a location: avg/min/max/trend/count/last_updated.
    """
    if not 1 <= days <= 365:
        raise HTTPException(status_code=400, detail="days must be between 1 and 365")
    try:
        summary = get_aqi_summary(location_name=location, days=days)
        if summary.get("error") == "no_data":
            return {
                "status": "no_data",
                "location": location,
                "days": days,
                "message": f"No AQI history found for '{location}' in the last {days} days.",
            }
        summary["status"] = "success"
        summary["data_source"] = "Open-Meteo + Sentinel-5P"
        summary["note"] = "ML predictions, not official CPCB measurements."
        return summary
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/aqi/ask")
def api_aqi_ask(body: AskRequest):
    """
    AI assistant: natural-language AQI question → database → real data answer.
    The LLM is ONLY used to parse intent. All numerical values come from the database.
    Fabrication is architecturally impossible: the assistant queries before answering.
    """
    question = body.question.strip()
    if not question:
        raise HTTPException(status_code=400, detail="Question cannot be empty")
    if len(question) > 500:
        raise HTTPException(status_code=400, detail="Question too long (max 500 chars)")

    try:
        result = answer_aqi_question(question, _supabase_client)
        return {
            "status": "success",
            "question": question,
            **result,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"AI assistant error: {str(e)}")