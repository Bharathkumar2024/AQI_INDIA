import requests

def get_weather(lat, lon):

    url = f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}&current=temperature_2m,relative_humidity_2m,dew_point_2m,pressure_msl,cloud_cover,wind_gusts_10m,precipitation"

    r = requests.get(url).json()

    c = r["current"]

    return {
        "temperature_2m": c["temperature_2m"],
        "humidity_percent": c["relative_humidity_2m"],
        "dew_point_c": c["dew_point_2m"],
        "wind_gusts_kmh": c["wind_gusts_10m"],
        "precipitation_mm": c["precipitation"],
        "pressure_msl_hpa": c["pressure_msl"],
        "cloud_cover_percent": c["cloud_cover"]
    }