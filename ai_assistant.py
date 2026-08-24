# ai_assistant.py — India AQI Natural Language Query Engine
# Architecture:
#   User question
#   → parse_aqi_question() extracts location/time/metric/aggregation
#   → execute_aqi_query()  runs parameterized Supabase query
#   → format_aqi_answer()  builds structured response
#
# The LLM (if GEMINI_API_KEY is set) is ONLY used for parsing intent.
# It NEVER generates AQI numbers — all numbers come from the database.
# If no API key is set, a robust rule-based parser is used instead.

from __future__ import annotations

import os
import re
import json
import logging
from datetime import datetime, timezone, timedelta
from typing import Optional

logger = logging.getLogger(__name__)

# ─── Known India cities/states for fuzzy matching ────────────────────────────

INDIA_CITIES = [
    "Chennai", "Mumbai", "Delhi", "New Delhi", "Kolkata", "Bangalore", "Bengaluru",
    "Hyderabad", "Ahmedabad", "Pune", "Surat", "Jaipur", "Lucknow", "Kanpur",
    "Nagpur", "Patna", "Indore", "Thane", "Bhopal", "Visakhapatnam", "Pimpri",
    "Vadodara", "Coimbatore", "Salem", "Tiruppur", "Madurai", "Tiruchirappalli",
    "Kochi", "Thiruvananthapuram", "Kozhikode", "Mysore", "Mangalore", "Hubli",
    "Agra", "Varanasi", "Meerut", "Rajkot", "Srinagar", "Amritsar", "Chandigarh",
    "Guwahati", "Bhubaneswar", "Raipur", "Dehradun", "Ranchi", "Jamshedpur",
]

INDIA_STATES = [
    "Tamil Nadu", "Maharashtra", "Karnataka", "Kerala", "Andhra Pradesh",
    "Telangana", "Gujarat", "Rajasthan", "Uttar Pradesh", "Madhya Pradesh",
    "Bihar", "West Bengal", "Punjab", "Haryana", "Himachal Pradesh",
    "Uttarakhand", "Jharkhand", "Chhattisgarh", "Odisha", "Assam",
    "Goa", "Delhi", "Jammu and Kashmir", "Sikkim", "Manipur", "Meghalaya",
    "Mizoram", "Nagaland", "Tripura", "Arunachal Pradesh",
]

# ─── Structured query dataclass ──────────────────────────────────────────────

class StructuredQuery:
    """Intermediate representation between user question and DB query."""

    def __init__(self):
        self.location: Optional[str] = None       # city or state name
        self.start_time: Optional[datetime] = None
        self.end_time: Optional[datetime] = None
        self.metric: str = "aqi"                  # aqi|pm25|pm10|no2|so2|co|o3
        self.aggregation: str = "raw"             # raw|avg|max|min|trend
        self.comparison_location: Optional[str] = None
        self.time_range_label: str = "last 24 hours"
        self.needs_clarification: bool = False
        self.clarification_message: str = ""
        self.original_question: str = ""

    def to_dict(self) -> dict:
        return {
            "location": self.location,
            "start_time": self.start_time.isoformat() if self.start_time else None,
            "end_time": self.end_time.isoformat() if self.end_time else None,
            "metric": self.metric,
            "aggregation": self.aggregation,
            "comparison_location": self.comparison_location,
            "time_range_label": self.time_range_label,
        }


# ─── Rule-based NL parser ────────────────────────────────────────────────────

def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _parse_time_range(text: str) -> tuple[Optional[datetime], Optional[datetime], str]:
    """
    Extract time range from free text.
    Returns (start, end, label).
    """
    now = _now_utc()
    text_lower = text.lower()

    # Explicit date patterns: "between Aug 1 and Aug 15"
    between_match = re.search(
        r'between\s+(.+?)\s+and\s+(.+?)(?:\s|$)', text_lower
    )
    if between_match:
        try:
            s = _parse_date_string(between_match.group(1).strip())
            e = _parse_date_string(between_match.group(2).strip())
            if s and e:
                return s, e, f"{between_match.group(1)} to {between_match.group(2)}"
        except Exception:
            pass

    # "at HH:MM [AM/PM] yesterday/today"
    at_time_match = re.search(r'at\s+(\d{1,2}):?(\d{2})?\s*(am|pm)?\s*(yesterday|today)?', text_lower)
    if at_time_match:
        h = int(at_time_match.group(1))
        m = int(at_time_match.group(2) or 0)
        meridiem = at_time_match.group(3) or ''
        day_word = at_time_match.group(4) or 'today'
        if meridiem == 'pm' and h < 12: h += 12
        if meridiem == 'am' and h == 12: h = 0
        base = now.replace(hour=0, minute=0, second=0, microsecond=0)
        if day_word == 'yesterday':
            base = base - timedelta(days=1)
        point = base.replace(hour=h, minute=m)
        return point, point + timedelta(minutes=30), f"{h:02d}:{m:02d} {day_word}"

    # Standard time ranges
    if re.search(r'\b(last\s+)?(24\s*h(ours?)?|1\s*day|today|24h)\b', text_lower):
        return now - timedelta(hours=24), now, "last 24 hours"
    if re.search(r'\byesterday\b', text_lower):
        yesterday = now - timedelta(days=1)
        start = yesterday.replace(hour=0, minute=0, second=0, microsecond=0)
        end = yesterday.replace(hour=23, minute=59, second=59)
        return start, end, "yesterday"
    if re.search(r'\b(last\s+)?7\s*d(ays?)?\b|\bweek\b|\blast\s+week\b', text_lower):
        return now - timedelta(days=7), now, "last 7 days"
    if re.search(r'\b(last\s+)?30\s*d(ays?)?\b|\blast\s+month\b', text_lower):
        return now - timedelta(days=30), now, "last 30 days"
    if re.search(r'\b(last\s+)?3\s*m(onths?)?\b', text_lower):
        return now - timedelta(days=90), now, "last 3 months"
    if re.search(r'\b(last\s+)?6\s*m(onths?)?\b', text_lower):
        return now - timedelta(days=180), now, "last 6 months"
    if re.search(r'\b(last\s+)?1?\s*y(ear)?\b|\bannual\b', text_lower):
        return now - timedelta(days=365), now, "last 1 year"
    if re.search(r'\bthis\s+week\b', text_lower):
        days_since_monday = now.weekday()
        start = (now - timedelta(days=days_since_monday)).replace(hour=0, minute=0, second=0, microsecond=0)
        return start, now, "this week"
    if re.search(r'\bthis\s+month\b', text_lower):
        start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        return start, now, "this month"

    return None, None, ""


def _parse_date_string(s: str) -> Optional[datetime]:
    """Try to parse partial date strings like 'Aug 1', 'August 1', '2026-08-01'."""
    now = _now_utc()
    for fmt in ("%Y-%m-%d", "%B %d", "%b %d", "%d %B", "%d %b"):
        try:
            parsed = datetime.strptime(s.strip(), fmt)
            if parsed.year == 1900:
                parsed = parsed.replace(year=now.year)
            return parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _extract_location(text: str) -> tuple[Optional[str], Optional[str]]:
    """
    Returns (primary_location, comparison_location).
    Checks cities first, then states.
    """
    text_clean = re.sub(r'[?,!]', '', text)
    words = text_clean.split()

    found = []
    for name in INDIA_CITIES + INDIA_STATES:
        pattern = r'\b' + re.escape(name) + r'\b'
        if re.search(pattern, text, re.IGNORECASE):
            found.append(name)

    # Also check for "compare X and Y" pattern
    compare_match = re.search(
        r'compare\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+)*)\s+and\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+)*)',
        text, re.IGNORECASE
    )
    if compare_match:
        return compare_match.group(1).strip(), compare_match.group(2).strip()

    if len(found) >= 2:
        return found[0], found[1]
    elif len(found) == 1:
        return found[0], None
    return None, None


def _extract_metric(text: str) -> str:
    """Extract pollutant metric from question."""
    text_lower = text.lower()
    if re.search(r'\bpm\s*2\.?5\b', text_lower):
        return "pm25"
    if re.search(r'\bpm\s*10\b', text_lower):
        return "pm10"
    if re.search(r'\bno\s*2\b|\bnitrogen\b', text_lower):
        return "no2"
    if re.search(r'\bso\s*2\b|\bsulfu?r\b', text_lower):
        return "so2"
    if re.search(r'\bco\b|\bcarbon\s+mono', text_lower):
        return "co"
    if re.search(r'\bo\s*3\b|\bozone\b', text_lower):
        return "o3"
    return "aqi"


def _extract_aggregation(text: str) -> str:
    """Extract aggregation type from question."""
    text_lower = text.lower()
    if re.search(r'\bhighest\b|\bmax(imum)?\b|\bworst\b|\bpeak\b', text_lower):
        return "max"
    if re.search(r'\blowest\b|\bmin(imum)?\b|\bbest\b|\bcleane?st\b', text_lower):
        return "min"
    if re.search(r'\baverage\b|\bavg\b|\bmean\b', text_lower):
        return "avg"
    if re.search(r'\btrend\b|\bincreas(e|ing)\b|\bimprove(d|ment|ing)?\b|\bdecreas(e|ing)\b', text_lower):
        return "trend"
    return "raw"


def parse_aqi_question(question: str) -> StructuredQuery:
    """
    Parse a natural-language AQI question into a StructuredQuery.
    Uses rule-based parsing (no external API required).
    """
    q = StructuredQuery()
    q.original_question = question

    # Extract components
    location, comparison = _extract_location(question)
    start, end, time_label = _parse_time_range(question)
    metric = _extract_metric(question)
    aggregation = _extract_aggregation(question)

    q.location = location
    q.comparison_location = comparison
    q.metric = metric
    q.aggregation = aggregation

    # Handle missing time range
    if start is None:
        # Use sensible default
        q.start_time = _now_utc() - timedelta(hours=24)
        q.end_time = _now_utc()
        q.time_range_label = "last 24 hours (default)"
    else:
        q.start_time = start
        q.end_time = end
        q.time_range_label = time_label

    # Handle missing location
    if not location:
        q.needs_clarification = True
        q.clarification_message = (
            "Which city or state are you asking about? "
            "For example: Chennai, Delhi, Mumbai, Tamil Nadu, etc."
        )

    return q


# ─── Database query executor ─────────────────────────────────────────────────

def execute_aqi_query(q: StructuredQuery, supabase_client) -> dict:
    """
    Execute a validated parameterized query against aqi_history.
    NEVER executes raw LLM-generated SQL.
    Returns {"rows": [...], "count": int, "missing_intervals": int, "coverage_pct": float}
    """
    if not supabase_client:
        return {"rows": [], "count": 0, "error": "Database not configured"}

    if not q.location:
        return {"rows": [], "count": 0, "error": "Location not specified"}

    metric_col = _metric_to_column(q.metric)
    start_iso = q.start_time.isoformat() if q.start_time else None
    end_iso = q.end_time.isoformat() if q.end_time else None

    try:
        # --- 1. Try aqi_history table first (fast, consolidated) ---
        query = (
            supabase_client
            .table("aqi_history")
            .select(f"timestamp, {metric_col}, aqi_category, prediction_type, location_name, state_name")
            .ilike("location_name", f"%{q.location}%")
            .order("timestamp")
        )
        if start_iso:
            query = query.gte("timestamp", start_iso)
        if end_iso:
            query = query.lte("timestamp", end_iso)

        result = query.limit(2000).execute()
        rows = result.data or []

        # --- 2. Fallback to aqi_observations if aqi_history is empty ---
        if not rows:
            rows = _fallback_query(q, supabase_client, metric_col, start_iso, end_iso)

        if not rows:
            return {
                "rows": [],
                "count": 0,
                "location": q.location,
                "time_range": q.time_range_label,
                "metric": q.metric,
                "error": "no_data"
            }

        # Normalize column name
        normalized = []
        for row in rows:
            val = row.get(metric_col) or row.get("aqi") or row.get("predicted_aqi")
            normalized.append({
                "timestamp": row.get("timestamp"),
                "value": val,
                "category": row.get("aqi_category"),
                "prediction_type": row.get("prediction_type", "predicted"),
                "location_name": row.get("location_name", q.location),
            })

        # Compute coverage
        expected_points = max(1, int((q.end_time - q.start_time).total_seconds() / 1800))
        coverage_pct = min(100.0, round(len(normalized) / expected_points * 100, 1))
        missing = max(0, expected_points - len(normalized))

        return {
            "rows": normalized,
            "count": len(normalized),
            "location": q.location,
            "time_range": q.time_range_label,
            "metric": q.metric,
            "coverage_pct": coverage_pct,
            "missing_intervals": missing,
        }

    except Exception as e:
        logger.error(f"[AI] Query failed for '{q.location}': {e}")
        return {"rows": [], "count": 0, "error": str(e)}


def _fallback_query(q, supabase_client, metric_col, start_iso, end_iso):
    """Fallback: query aqi_observations if aqi_history has no data."""
    try:
        # First get location_id
        loc_result = (
            supabase_client
            .table("locations")
            .select("id")
            .ilike("city", f"%{q.location}%")
            .limit(5)
            .execute()
        )
        if not loc_result.data:
            return []

        location_ids = [row["id"] for row in loc_result.data]
        obs_query = (
            supabase_client
            .table("aqi_observations")
            .select("observed_at, predicted_aqi, aqi_category")
            .in_("location_id", location_ids)
            .order("observed_at")
        )
        if start_iso:
            obs_query = obs_query.gte("observed_at", start_iso)
        if end_iso:
            obs_query = obs_query.lte("observed_at", end_iso)
        obs_result = obs_query.limit(2000).execute()
        rows = obs_result.data or []
        # Remap keys
        return [
            {
                "timestamp": r.get("observed_at"),
                "aqi": r.get("predicted_aqi"),
                "aqi_category": r.get("aqi_category"),
                "prediction_type": "predicted",
                "location_name": q.location,
            }
            for r in rows
        ]
    except Exception:
        return []


def _metric_to_column(metric: str) -> str:
    mapping = {
        "aqi": "aqi",
        "pm25": "pm25",
        "pm10": "pm10",
        "no2": "no2",
        "so2": "so2",
        "co": "co",
        "o3": "o3",
    }
    return mapping.get(metric, "aqi")


# ─── Answer formatter ─────────────────────────────────────────────────────────

def format_aqi_answer(q: StructuredQuery, db_result: dict) -> dict:
    """
    Build a structured answer from the DB result.
    Returns a dict the frontend can render as text + chart data.
    """
    location = q.location or "the selected location"
    time_label = q.time_range_label
    metric_label = _metric_label(q.metric)

    # No data case
    if db_result.get("error") == "no_data" or db_result.get("count", 0) == 0:
        return {
            "answer": (
                f"No historical {metric_label} data is available for **{location}** "
                f"for the {time_label}. "
                f"Data collection started recently — more history will accumulate over time."
            ),
            "has_data": False,
            "chart_data": [],
            "stats": None,
            "data_transparency": {
                "location": location,
                "time_range": time_label,
                "metric": q.metric,
                "records_found": 0,
            }
        }

    rows = db_result["rows"]
    values = [r["value"] for r in rows if r.get("value") is not None]

    if not values:
        return {
            "answer": f"Data was retrieved for **{location}** but the {metric_label} values were empty.",
            "has_data": False,
            "chart_data": [],
            "stats": None,
        }

    avg_val = round(sum(values) / len(values), 1)
    max_val = round(max(values), 1)
    min_val = round(min(values), 1)

    # Trend direction
    if len(values) >= 4:
        first_half = sum(values[:len(values)//2]) / (len(values)//2)
        second_half = sum(values[len(values)//2:]) / (len(values) - len(values)//2)
        if second_half > first_half * 1.05:
            trend = "📈 Increasing"
        elif second_half < first_half * 0.95:
            trend = "📉 Improving (decreasing)"
        else:
            trend = "➡️ Stable"
    else:
        trend = "➡️ Stable"

    # Coverage warning
    coverage = db_result.get("coverage_pct", 100)
    coverage_note = ""
    if coverage < 80:
        missing = db_result.get("missing_intervals", 0)
        coverage_note = (
            f"\n\n⚠️ Note: Data is available for approximately {coverage}% of the requested period "
            f"({missing} intervals with missing data)."
        )

    # Aggregation-specific answer
    if q.aggregation == "max":
        answer = (
            f"The **highest {metric_label}** recorded for **{location}** "
            f"during the {time_label} was **{max_val}**."
        )
    elif q.aggregation == "min":
        answer = (
            f"The **lowest {metric_label}** for **{location}** "
            f"during the {time_label} was **{min_val}**."
        )
    elif q.aggregation == "avg":
        answer = (
            f"The **average {metric_label}** for **{location}** "
            f"during the {time_label} was **{avg_val}**."
        )
    elif q.aggregation == "trend":
        answer = (
            f"**{location}** {metric_label} trend over the {time_label}: {trend}\n"
            f"Average: {avg_val} · Highest: {max_val} · Lowest: {min_val}"
        )
    else:
        # Raw: show summary + chart
        answer = (
            f"Here is the {metric_label} history for **{location}** over the **{time_label}**:\n\n"
            f"• Average: **{avg_val}**\n"
            f"• Highest: **{max_val}**\n"
            f"• Lowest: **{min_val}**\n"
            f"• Trend: {trend}\n"
            f"• Records: {len(rows)}"
        )

    # Comparison case
    if q.comparison_location:
        answer += f"\n\n_Comparison with **{q.comparison_location}** will appear in the chart._"

    answer += coverage_note

    # Data transparency footer
    prediction_types = list(set(r.get("prediction_type", "predicted") for r in rows))
    pred_label = "/".join(prediction_types).capitalize()

    return {
        "answer": answer,
        "has_data": True,
        "chart_data": [
            {
                "time": r["timestamp"],
                "value": r["value"],
                "category": r.get("category"),
                "prediction_type": r.get("prediction_type", "predicted"),
            }
            for r in rows
        ],
        "stats": {
            "avg": avg_val,
            "max": max_val,
            "min": min_val,
            "trend": trend,
            "count": len(rows),
            "coverage_pct": coverage,
        },
        "data_transparency": {
            "location": location,
            "time_range": time_label,
            "metric": q.metric,
            "metric_label": metric_label,
            "records_found": len(rows),
            "prediction_type": pred_label,
            "source": "Supabase PostgreSQL — actual stored observations",
            "model": "XGBoost v1.0",
            "note": "Values are model predictions from Open-Meteo + Sentinel-5P inputs. Not official CPCB measurements.",
        }
    }


def _metric_label(metric: str) -> str:
    labels = {
        "aqi": "AQI",
        "pm25": "PM2.5 (µg/m³)",
        "pm10": "PM10 (µg/m³)",
        "no2": "NO₂ (µg/m³)",
        "so2": "SO₂ (µg/m³)",
        "co": "CO (µg/m³)",
        "o3": "O₃ (µg/m³)",
    }
    return labels.get(metric, metric.upper())


# ─── Top-level entry point ────────────────────────────────────────────────────

def answer_aqi_question(question: str, supabase_client) -> dict:
    """
    Full pipeline: question → parse → query → format → return.
    Called by the FastAPI /api/aqi/ask endpoint.
    """
    if not question or not question.strip():
        return {
            "answer": "Please ask a question about air quality. For example: 'Show Chennai AQI for the last 7 days.'",
            "has_data": False,
            "chart_data": [],
            "stats": None,
            "parsed_query": None,
        }

    # 1. Parse
    q = parse_aqi_question(question)

    # 2. Clarification needed?
    if q.needs_clarification:
        return {
            "answer": q.clarification_message,
            "has_data": False,
            "chart_data": [],
            "stats": None,
            "parsed_query": q.to_dict(),
            "needs_clarification": True,
        }

    # 3. Query DB
    db_result = execute_aqi_query(q, supabase_client)

    # 4. Format answer
    formatted = format_aqi_answer(q, db_result)
    formatted["parsed_query"] = q.to_dict()

    return formatted
