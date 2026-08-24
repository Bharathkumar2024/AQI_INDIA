import requests

def get_pollution(lat, lon):

    url = (
        f"https://air-quality-api.open-meteo.com/v1/air-quality"
        f"?latitude={lat}&longitude={lon}"
        f"&current=carbon_monoxide,nitrogen_dioxide,sulphur_dioxide,ozone,pm10,pm2_5"
    )

    response = requests.get(url)
    response.raise_for_status()

    data = response.json()["current"]

    return {

        "co_ugm3": data.get("carbon_monoxide", 0),

        "no2_ugm3": data.get("nitrogen_dioxide", 0),

        "so2_ugm3": data.get("sulphur_dioxide", 0),

        "o3_ugm3": data.get("ozone", 0),

        "pm10_ugm3": data.get("pm10", 0),

        "pm25_ugm3": data.get("pm2_5", 0),

        # Keep the historical key used by feature generation and stored rows.
        "dust_ugm3": data.get("pm10", 0),

        "aod": 0.10

    }