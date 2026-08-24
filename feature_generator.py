# feature_generator.py

from datetime import datetime
import pandas as pd


def get_season(month: int) -> int:
    """
    Keep this mapping consistent with the encoding used during training.
    Change only if your training dataset used a different mapping.
    """
    if month in [12, 1, 2]:
        return 0       # Winter
    elif month in [3, 4, 5]:
        return 1       # Summer
    elif month in [6, 7, 8, 9]:
        return 2       # Monsoon
    else:
        return 3       # Post-monsoon


def get_time_of_day(hour: int) -> int:

    if 5 <= hour < 12:
        return 0       # Morning

    elif 12 <= hour < 17:
        return 1       # Afternoon

    elif 17 <= hour < 21:
        return 2       # Evening

    else:
        return 3       # Night


def generate_features(
    lat,
    lon,
    weather,
    pollution,
    sentinel,
    city_code=0,
    state_code=0,
    festival_period=0,
    crop_burning_season=0
):

    now = datetime.now()

    month = now.month
    day = now.day
    hour = now.hour
    weekday = now.weekday()

    row = {

        # -----------------------------
        # LOCATION
        # -----------------------------

        "city": float(city_code),
        "state": float(state_code),

        "latitude": float(lat),
        "longitude": float(lon),

        # -----------------------------
        # TIME
        # -----------------------------

        "month": float(month),

        "day_name": float(weekday),

        "is_weekend": bool(weekday >= 5),

        "season": float(
            get_season(month)
        ),

        "time_of_day": float(
            get_time_of_day(hour)
        ),

        # -----------------------------
        # WEATHER
        # -----------------------------

        "humidity_percent":
            float(weather.get(
                "humidity_percent", 0
            )),

        "dew_point_c":
            float(weather.get(
                "dew_point_c", 0
            )),

        "wind_gusts_kmh":
            float(weather.get(
                "wind_gusts_kmh", 0
            )),

        "precipitation_mm":
            float(weather.get(
                "precipitation_mm", 0
            )),

        "is_raining":
            bool(
                weather.get(
                    "precipitation_mm", 0
                ) > 0
            ),

        "heavy_rain":
            bool(
                weather.get(
                    "precipitation_mm", 0
                ) > 20
            ),

        "pressure_msl_hpa":
            float(weather.get(
                "pressure_msl_hpa", 0
            )),

        "cloud_cover_percent":
            float(weather.get(
                "cloud_cover_percent", 0
            )),

        # -----------------------------
        # POLLUTION
        # -----------------------------

        "co_ugm3":
            float(pollution.get(
                "co_ugm3", 0
            )),

        "no2_ugm3":
            float(pollution.get(
                "no2_ugm3", 0
            )),

        "so2_ugm3":
            float(pollution.get(
                "so2_ugm3", 0
            )),

        "o3_ugm3":
            float(pollution.get(
                "o3_ugm3", 0
            )),

        "dust_ugm3":
            float(pollution.get(
                "dust_ugm3", 0
            )),

        "aod":
            float(pollution.get(
                "aod", 0
            )),

        # -----------------------------
        # EVENT / SEASON
        # -----------------------------

        "festival_period":
            float(festival_period),

        "crop_burning_season":
            float(crop_burning_season),

        # -----------------------------
        # SENTINEL-5P
        # -----------------------------

        "sentinel_tropospheric_NO2_column_number_density":
            float(
                sentinel.get(
                    "sentinel_tropospheric_NO2_column_number_density"
                ) or 0
            ),

        "sentinel_SO2_column_number_density":
            float(
                sentinel.get(
                    "sentinel_SO2_column_number_density"
                ) or 0
            ),

        "sentinel_CO_column_number_density":
            float(
                sentinel.get(
                    "sentinel_CO_column_number_density"
                ) or 0
            ),

        "sentinel_O3_column_number_density":
            float(
                sentinel.get(
                    "sentinel_O3_column_number_density"
                ) or 0
            ),

        "sentinel_tropospheric_HCHO_column_number_density":
            float(
                sentinel.get(
                    "sentinel_tropospheric_HCHO_column_number_density"
                ) or 0
            ),

        # -----------------------------
        # DATE FEATURES
        # -----------------------------

        "Year": float(now.year),
        "Month": float(month),
        "Day": float(day),
        "Hour": float(hour)
    }

    return pd.DataFrame([row])