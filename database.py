import os
import logging

logger = logging.getLogger(__name__)

from datetime import datetime, timezone

from dotenv import load_dotenv
try:
    from supabase import create_client, Client
except ImportError:  # Optional for local API/map development.
    create_client = None
    Client = object

load_dotenv(override=True)


SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_SERVICE_ROLE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY")

supabase: Client | None = None
if create_client and SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY:
    supabase = create_client(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)


def _require_database() -> Client:
    if supabase is None:
        raise RuntimeError("Supabase is not configured; set SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY")
    return supabase


def get_or_create_location(
    latitude,
    longitude,
    city=None,
    village=None,
    district=None,
    state=None,
    country="India"
):
    """
    Find an existing location using latitude/longitude.
    If not found, create it.
    """

    client = _require_database()
    result = (
        client
        .table("locations")
        .select("*")
        .eq("latitude", latitude)
        .eq("longitude", longitude)
        .limit(1)
        .execute()
    )

    if result.data:
        return result.data[0]["id"]

    result = (
        client
        .table("locations")
        .insert({
            "latitude": latitude,
            "longitude": longitude,
            "city": city,
            "village": village,
            "district": district,
            "state": state,
            "country": country
        })
        .execute()
    )

    if not result.data:
        raise RuntimeError("Failed to create location")

    return result.data[0]["id"]


def save_prediction(
    latitude,
    longitude,
    aqi,
    category,
    weather=None,
    pollution=None,
    sentinel=None,
    city=None,
    village=None,
    district=None,
    state=None
):
    """
    Save one complete AQI prediction into Supabase.
    """

    now = datetime.now(timezone.utc).isoformat()

    weather = weather or {}
    pollution = pollution or {}
    sentinel = sentinel or {}

    # -----------------------------------------
    # 1. LOCATION
    # -----------------------------------------

    location_id = get_or_create_location(
        latitude=latitude,
        longitude=longitude,
        city=city,
        village=village,
        district=district,
        state=state
    )

    # -----------------------------------------
    # 2. WEATHER
    # -----------------------------------------

    weather_result = (
        supabase
        .table("weather_observations")
        .insert({
            "location_id": location_id,
            "observed_at": now,

            "humidity_percent":
                weather.get("humidity_percent"),

            "dew_point_c":
                weather.get("dew_point_c"),

            "wind_gusts_kmh":
                weather.get("wind_gusts_kmh"),

            "precipitation_mm":
                weather.get("precipitation_mm"),

            "pressure_msl_hpa":
                weather.get("pressure_msl_hpa"),

            "cloud_cover_percent":
                weather.get("cloud_cover_percent"),

            "is_raining":
                weather.get("precipitation_mm", 0) > 0,

            "heavy_rain":
                weather.get("precipitation_mm", 0) > 20,

            "source": "Open-Meteo"
        })
        .execute()
    )

    # -----------------------------------------
    # 3. POLLUTION
    # -----------------------------------------

    pollution_result = (
        supabase
        .table("pollution_observations")
        .insert({
            "location_id": location_id,
            "observed_at": now,

            "co_ugm3":
                pollution.get("co_ugm3"),

            "no2_ugm3":
                pollution.get("no2_ugm3"),

            "so2_ugm3":
                pollution.get("so2_ugm3"),

            "o3_ugm3":
                pollution.get("o3_ugm3"),

            "dust_ugm3":
                pollution.get("dust_ugm3"),

            "aod":
                pollution.get("aod"),

            "source": "Open-Meteo"
        })
        .execute()
    )

    # -----------------------------------------
    # 4. SENTINEL-5P
    # -----------------------------------------

    sentinel_time = sentinel.get(
        "sentinel_observation_time"
    )

    if sentinel_time:
        try:
            sentinel_observed_at = (
                datetime.fromisoformat(
                    sentinel_time
                ).astimezone(timezone.utc).isoformat()
            )
        except Exception:
            sentinel_observed_at = now
    else:
        sentinel_observed_at = now

    sentinel_result = (
        supabase
        .table("sentinel_observations")
        .insert({
            "location_id": location_id,
            "observed_at": sentinel_observed_at,

            "tropospheric_no2":
                sentinel.get(
                    "sentinel_tropospheric_NO2_column_number_density"
                ),

            "so2_column":
                sentinel.get(
                    "sentinel_SO2_column_number_density"
                ),

            "co_column":
                sentinel.get(
                    "sentinel_CO_column_number_density"
                ),

            "o3_column":
                sentinel.get(
                    "sentinel_O3_column_number_density"
                ),

            "hcho_column":
                sentinel.get(
                    "sentinel_tropospheric_HCHO_column_number_density"
                ),

            "source":
                sentinel.get(
                    "sentinel_source",
                    "Sentinel-5P NRTI"
                ),

            "status":
                sentinel.get(
                    "sentinel_status",
                    "Available"
                )
        })
        .execute()
    )

    # -----------------------------------------
    # 5. AQI PREDICTION
    # -----------------------------------------

    aqi_result = (
        supabase
        .table("aqi_observations")
        .insert({
            "location_id": location_id,
            "observed_at": now,

            "latitude": latitude,
            "longitude": longitude,

            "city": city,
            "village": village,
            "district": district,
            "state": state,

            "predicted_aqi": float(aqi),

            "aqi_category": category,

            "model_name": "XGBoost",

            "model_version": "1.0",

            "feature_count": 34,

            "weather_observed_at": now,

            "pollution_observed_at": now,

            "sentinel_observed_at":
                sentinel_observed_at
        })
        .execute()
    )

    if not aqi_result.data:
        raise RuntimeError(
            "AQI prediction was not saved"
        )

    aqi_observation_id = aqi_result.data[0]["id"]

    # -----------------------------------------
    # 6. BASIC ANALYSIS
    # -----------------------------------------

    pollutants = {
        "CO": pollution.get("co_ugm3", 0) or 0,
        "NO2": pollution.get("no2_ugm3", 0) or 0,
        "SO2": pollution.get("so2_ugm3", 0) or 0,
        "O3": pollution.get("o3_ugm3", 0) or 0
    }

    dominant_pollutant = max(
        pollutants,
        key=pollutants.get
    )

    analysis_result = (
        supabase
        .table("aqi_analyses")
        .insert({
            "aqi_observation_id":
                aqi_observation_id,

            "dominant_pollutant":
                dominant_pollutant,

            "health_impact":
                f"Current AQI is {round(aqi, 2)} "
                f"and classified as {category}.",

            "pollution_causes":
                f"Highest observed pollutant among "
                f"the supplied components is "
                f"{dominant_pollutant}.",

            "recommendations":
                "Monitor AQI conditions and reduce "
                "outdoor exposure when AQI increases.",

            "ai_explanation":
                f"XGBoost predicted an AQI of "
                f"{round(aqi, 2)} ({category})."
        })
        .execute()
    )

    # ─── Also upsert into consolidated aqi_history table ───────────
    try:
        save_to_aqi_history(
            location_id=location_id,
            location_name=city or village or f"{latitude:.2f},{longitude:.2f}",
            state_name=state,
            district_name=district,
            latitude=latitude,
            longitude=longitude,
            timestamp=now,
            aqi=float(aqi),
            aqi_category=category,
            pm25=pollution.get("pm25_ugm3"),
            pm10=pollution.get("pm10_ugm3") or pollution.get("dust_ugm3"),
            no2=pollution.get("no2_ugm3"),
            so2=pollution.get("so2_ugm3"),
            co=pollution.get("co_ugm3"),
            o3=pollution.get("o3_ugm3"),
            dust=pollution.get("dust_ugm3"),
        )
    except Exception as e:
        logger.warning(f"[DB] aqi_history upsert failed: {e}")

    return {
        "location_id": location_id,
        "aqi_observation_id": aqi_observation_id,
        "saved": True
    }


def get_location_history(latitude: float, longitude: float, days: int = 30):
    """
    Fetch up to `days` of historical AQI and pollutant data for a location.
    """
    from datetime import timedelta
    
    # 1. Find location_id based on exact match (or we could use a bounding box)
    result = (
        supabase
        .table("locations")
        .select("id")
        .eq("latitude", latitude)
        .eq("longitude", longitude)
        .limit(1)
        .execute()
    )

    if not result.data:
        return []

    location_id = result.data[0]["id"]
    start_date = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()

    # 2. Get AQI observations
    aqi_result = (
        supabase
        .table("aqi_observations")
        .select("observed_at, predicted_aqi, aqi_category")
        .eq("location_id", location_id)
        .gte("observed_at", start_date)
        .order("observed_at")
        .execute()
    )

    # 3. Get pollution observations
    poll_result = (
        supabase
        .table("pollution_observations")
        .select("observed_at, co_ugm3, no2_ugm3, so2_ugm3, o3_ugm3, dust_ugm3")
        .eq("location_id", location_id)
        .gte("observed_at", start_date)
        .order("observed_at")
        .execute()
    )

    # 4. Join them by time. 
    # Since they are inserted together, they share the exact same `observed_at`.
    history_map = {}

    for row in aqi_result.data:
        time_key = row["observed_at"]
        history_map[time_key] = {
            "time": time_key,
            "aqi": row["predicted_aqi"],
            "category": row["aqi_category"]
        }

    for row in poll_result.data:
        time_key = row["observed_at"]
        if time_key in history_map:
            history_map[time_key].update({
                "co": row["co_ugm3"],
                "no2": row["no2_ugm3"],
                "so2": row["so2_ugm3"],
                "o3": row["o3_ugm3"],
                "dust": row["dust_ugm3"]
            })

    # Return as sorted array
    sorted_history = [history_map[k] for k in sorted(history_map.keys())]
    return sorted_history


def get_national_history(days: int = 1):
    """
    Fetch national AQI + pollutant history across all locations.
    Returns row-level records that can be bucketed by the API layer.
    """
    from datetime import timedelta

    client = _require_database()
    start_date = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()

    aqi_result = (
        client
        .table("aqi_observations")
        .select("location_id, observed_at, predicted_aqi, aqi_category")
        .gte("observed_at", start_date)
        .order("observed_at")
        .execute()
    )

    poll_result = (
        client
        .table("pollution_observations")
        .select("location_id, observed_at, co_ugm3, no2_ugm3, so2_ugm3, o3_ugm3, dust_ugm3")
        .gte("observed_at", start_date)
        .order("observed_at")
        .execute()
    )

    history_map = {}

    for row in aqi_result.data or []:
        key = (row.get("location_id"), row.get("observed_at"))
        history_map[key] = {
            "time": row.get("observed_at"),
            "aqi": row.get("predicted_aqi"),
            "category": row.get("aqi_category"),
        }

    for row in poll_result.data or []:
        key = (row.get("location_id"), row.get("observed_at"))
        entry = history_map.setdefault(key, {"time": row.get("observed_at")})
        entry.update({
            "co": row.get("co_ugm3"),
            "no2": row.get("no2_ugm3"),
            "so2": row.get("so2_ugm3"),
            "o3": row.get("o3_ugm3"),
            "dust": row.get("dust_ugm3"),
        })

    sorted_rows = sorted(
        history_map.values(),
        key=lambda item: item.get("time") or ""
    )
    return sorted_rows


# ============================================================
# aqi_history — consolidated table functions
# ============================================================

def save_to_aqi_history(
    location_id,
    location_name: str,
    state_name: str,
    district_name: str,
    latitude: float,
    longitude: float,
    timestamp: str,
    aqi: float,
    aqi_category: str,
    pm25=None,
    pm10=None,
    no2=None,
    so2=None,
    co=None,
    o3=None,
    dust=None,
    data_source: str = "open-meteo",
    prediction_type: str = "predicted",
    model_name: str = "XGBoost",
    model_version: str = "1.0",
):
    """
    Upsert one AQI record into aqi_history.
    Safe to call multiple times — unique constraint prevents duplicates.
    """
    client = _require_database()

    def _safe_float(v):
        if v is None:
            return None
        try:
            f = float(v)
            if f != f:  # NaN check
                return None
            return f
        except (TypeError, ValueError):
            return None

    record = {
        "location_id": str(location_id) if location_id else None,
        "location_name": location_name,
        "state_name": state_name,
        "district_name": district_name,
        "latitude": _safe_float(latitude),
        "longitude": _safe_float(longitude),
        "timestamp": timestamp,
        "aqi": _safe_float(aqi),
        "aqi_category": aqi_category,
        "pm25": _safe_float(pm25),
        "pm10": _safe_float(pm10),
        "no2": _safe_float(no2),
        "so2": _safe_float(so2),
        "co": _safe_float(co),
        "o3": _safe_float(o3),
        "dust": _safe_float(dust),
        "data_source": data_source,
        "prediction_type": prediction_type,
        "model_name": model_name,
        "model_version": model_version,
        "processing_timestamp": datetime.now(timezone.utc).isoformat(),
    }

    # Upsert — on conflict (unique key) do nothing (idempotent)
    try:
        client.table("aqi_history").upsert(
            record,
            on_conflict="location_id,timestamp,data_source,model_version"
        ).execute()
    except Exception as e:
        err_str = str(e)
        if "duplicate" in err_str.lower() or "unique" in err_str.lower():
            # Already exists — this is fine
            logger.debug(f"[DB] aqi_history: duplicate record skipped for {location_name} @ {timestamp}")
        else:
            raise


def get_aqi_history(
    location_name: str,
    start_time: str,
    end_time: str,
    metric: str = "aqi",
    interval_minutes: int = 30,
    limit: int = 2000,
) -> list[dict]:
    """
    Fetch historical AQI data for a named location.
    Applies server-side time bucketing for large ranges.
    """
    from datetime import timedelta

    client = _require_database()

    metric_col = _metric_to_col(metric)

    try:
        # Search by location_name, district_name, and state_name
        # because location_name stores raw coordinates like '13.08,80.27'
        # but users ask for 'Chennai', 'Tamil Nadu', etc.
        result_loc = (
            client.table("aqi_history")
            .select(f"timestamp, {metric_col}, aqi_category, prediction_type, location_name, state_name, district_name, model_version")
            .ilike("location_name", f"%{location_name}%")
            .gte("timestamp", start_time).lte("timestamp", end_time)
            .order("timestamp").limit(limit).execute()
        )
        result_dist = (
            client.table("aqi_history")
            .select(f"timestamp, {metric_col}, aqi_category, prediction_type, location_name, state_name, district_name, model_version")
            .ilike("district_name", f"%{location_name}%")
            .gte("timestamp", start_time).lte("timestamp", end_time)
            .order("timestamp").limit(limit).execute()
        )
        result_state = (
            client.table("aqi_history")
            .select(f"timestamp, {metric_col}, aqi_category, prediction_type, location_name, state_name, district_name, model_version")
            .ilike("state_name", f"%{location_name}%")
            .gte("timestamp", start_time).lte("timestamp", end_time)
            .order("timestamp").limit(limit).execute()
        )
        # Merge and deduplicate
        seen = set()
        rows = []
        for r in (result_loc.data or []) + (result_dist.data or []) + (result_state.data or []):
            key = (r.get("location_name"), r.get("timestamp"))
            if key not in seen:
                seen.add(key)
                rows.append(r)
        rows.sort(key=lambda r: r.get("timestamp", ""))
        if len(rows) > limit:
            rows = rows[:limit]
        return [
            {
                "time": r["timestamp"],
                "value": r.get(metric_col),
                "aqi": r.get("aqi") if metric_col != "aqi" else r.get(metric_col),
                "category": r.get("aqi_category"),
                "prediction_type": r.get("prediction_type", "predicted"),
                "location": r.get("district_name") or r.get("location_name"),
                "state": r.get("state_name"),
                "model_version": r.get("model_version", "1.0"),
            }
            for r in rows
        ]
    except Exception as e:
        logger.error(f"[DB] get_aqi_history failed: {e}")
        return []


def _metric_to_col(metric: str) -> str:
    mapping = {
        "aqi": "aqi",
        "pm25": "pm25",
        "pm10": "pm10",
        "no2": "no2",
        "so2": "so2",
        "co": "co",
        "o3": "o3",
        "dust": "dust",
    }
    return mapping.get(metric.lower(), "aqi")


def get_available_locations(state: str = None, district: str = None, city: str = None, location_type: str = None, limit: int = 500) -> list[dict]:
    """
    Return list of known locations from the locations table.
    Supports filtering by state, district, city, location_type.
    """
    client = _require_database()
    try:
        query = client.table("locations").select("id, name, city, district, state, country, latitude, longitude, location_type")
        
        if state:
            query = query.ilike("state", f"%{state}%")
        if district:
            query = query.ilike("district", f"%{district}%")
        if city:
            query = query.ilike("city", f"%{city}%")
        if location_type:
            query = query.eq("location_type", location_type)
            
        result = query.limit(limit).execute()
        return result.data or []
    except Exception as e:
        logger.error(f"[DB] get_available_locations failed: {e}")
        return []


def search_location_by_name(name: str) -> list[dict]:
    """
    Fuzzy search for a location by name in both aqi_history and locations tables.
    """
    client = _require_database()
    results = []
    try:
        r = (
            client
            .table("aqi_history")
            .select("location_name, state_name, latitude, longitude")
            .ilike("location_name", f"%{name}%")
            .limit(10)
            .execute()
        )
        for row in (r.data or []):
            results.append({
                "name": row.get("location_name"),
                "state": row.get("state_name"),
                "latitude": row.get("latitude"),
                "longitude": row.get("longitude"),
            })
    except Exception:
        pass
    return results


def get_latest_india_snapshot():
    """
    Returns the latest AQI record for each active location.
    Optimized for the India map endpoint to avoid scanning full history.
    """
    client = _require_database()
    
    # We query the locations table first
    loc_res = (
        client.table("locations")
        .select("id, latitude, longitude, name, city, district, state")
        .execute()
    )
    # Only keep grid points that actually fall inside India (have a recognised Indian state)
    INDIA_STATES = {
        "Andhra Pradesh", "Arunachal Pradesh", "Assam", "Bihar", "Chhattisgarh",
        "Goa", "Gujarat", "Haryana", "Himachal Pradesh", "Jharkhand", "Karnataka",
        "Kerala", "Madhya Pradesh", "Maharashtra", "Manipur", "Meghalaya", "Mizoram",
        "Nagaland", "Odisha", "Punjab", "Rajasthan", "Sikkim", "Tamil Nadu",
        "Telangana", "Tripura", "Uttar Pradesh", "Uttarakhand", "West Bengal",
        "Delhi", "Jammu and Kashmir", "Ladakh", "Puducherry", "Chandigarh",
        "Andaman and Nicobar Islands", "Dadra and Nagar Haveli",
        "Daman and Diu", "Lakshadweep",
    }
    locations = [loc for loc in loc_res.data if loc.get("state") in INDIA_STATES]
    
    # Then we query the most recent records from aqi_history.
    # Since sweeps happen every 30 mins, querying the last 2 hours is safe to guarantee we get the latest.
    from datetime import timedelta
    two_hours_ago = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    
    hist_res = (
        client.table("aqi_history")
        .select("location_id, aqi, aqi_category, pm25, no2, timestamp, prediction_type")
        .gte("timestamp", two_hours_ago)
        .order("timestamp", desc=True)
        .execute()
    )
    
    # Map location_id -> latest history record
    latest_history = {}
    for row in hist_res.data:
        loc_id = row["location_id"]
        if loc_id not in latest_history:
            latest_history[loc_id] = row
            
    snapshot = []
    for loc in locations:
        loc_id = loc["id"]
        hist = latest_history.get(loc_id)
        if hist:
            snapshot.append({
                "location_id": loc_id,
                "lat": loc["latitude"],
                "lon": loc["longitude"],
                "location_name": loc.get("name") or loc.get("city") or f"Grid {loc_id}",
                "state": loc.get("state"),
                "aqi": hist["aqi"],
                "category": hist["aqi_category"],
                "pm25": hist["pm25"],
                "no2": hist["no2"],
                "timestamp": hist["timestamp"],
                "prediction_type": hist["prediction_type"]
            })
            
    return snapshot


def get_aqi_summary(
    location_name: str,
    days: int = 7,
) -> dict:
    """
    Return summary stats (avg/min/max/trend/count) for a location.
    """
    from datetime import timedelta

    client = _require_database()
    start = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()

    try:
        result = (
            client
            .table("aqi_history")
            .select("timestamp, aqi, prediction_type")
            .ilike("location_name", f"%{location_name}%")
            .gte("timestamp", start)
            .order("timestamp")
            .limit(2000)
            .execute()
        )
        rows = result.data or []
        if not rows:
            return {"error": "no_data", "location": location_name}

        values = [r["aqi"] for r in rows if r.get("aqi") is not None]
        if not values:
            return {"error": "no_data", "location": location_name}

        n = len(values)
        avg_aqi = round(sum(values) / n, 1)
        min_aqi = round(min(values), 1)
        max_aqi = round(max(values), 1)

        # Simple trend: compare first half avg to second half avg
        if n >= 4:
            first = sum(values[:n//2]) / (n//2)
            second = sum(values[n//2:]) / (n - n//2)
            if second > first * 1.05:
                trend = "increasing"
            elif second < first * 0.95:
                trend = "decreasing"
            else:
                trend = "stable"
        else:
            trend = "stable"

        last_updated = rows[-1]["timestamp"] if rows else None
        prediction_types = list(set(r.get("prediction_type", "predicted") for r in rows))

        return {
            "location": location_name,
            "days": days,
            "avg_aqi": avg_aqi,
            "min_aqi": min_aqi,
            "max_aqi": max_aqi,
            "trend": trend,
            "observation_count": n,
            "last_updated": last_updated,
            "prediction_type": "/".join(prediction_types),
        }
    except Exception as e:
        logger.error(f"[DB] get_aqi_summary failed: {e}")
        return {"error": str(e), "location": location_name}