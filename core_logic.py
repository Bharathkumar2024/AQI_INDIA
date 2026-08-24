from typing import Iterable


def get_aqi_category(aqi: float) -> str:
    if aqi <= 50:
        return "Good"
    if aqi <= 100:
        return "Moderate"
    if aqi <= 150:
        return "Unhealthy for Sensitive Groups"
    if aqi <= 200:
        return "Unhealthy"
    if aqi <= 300:
        return "Very Unhealthy"
    return "Hazardous"


def validate_comparison_cities(cities: Iterable[str], configured: dict[str, tuple[float, float]]) -> list[str]:
    requested = [city.strip() for city in cities if city.strip()]
    if len(requested) < 2 or len(requested) > 5:
        raise ValueError("Select between 2 and 5 cities.")
    unknown = [city for city in requested if city not in configured]
    if unknown:
        raise ValueError(f"Unknown metro city: {', '.join(unknown)}")
    return requested