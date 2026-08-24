import os
import json
import time
import requests
from dotenv import load_dotenv

load_dotenv(override=True)

from database import _require_database

CACHE_FILE = "geocode_cache.json"

def load_cache():
    if os.path.exists(CACHE_FILE):
        with open(CACHE_FILE, "r") as f:
            return json.load(f)
    return {}

def save_cache(cache):
    with open(CACHE_FILE, "w") as f:
        json.dump(cache, f, indent=2)

def reverse_geocode(lat, lon, cache):
    key = f"{round(lat, 4)}_{round(lon, 4)}"
    if key in cache:
        return cache[key]

    url = "https://nominatim.openstreetmap.org/reverse"
    params = {
        "lat": lat,
        "lon": lon,
        "format": "jsonv2",
        "zoom": 10  # city level
    }
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36"
    }

    try:
        time.sleep(1.5)  # Strict 1+ second delay for Nominatim
        response = requests.get(url, params=params, headers=headers, timeout=10)
        response.raise_for_status()
        data = response.json()
        address = data.get("address", {})
        
        extracted = {
            "city": address.get("city") or address.get("town") or address.get("municipality"),
            "village": address.get("village"),
            "district": address.get("state_district") or address.get("county") or address.get("district"),
            "state": address.get("state"),
            "country": address.get("country")
        }
        
        cache[key] = extracted
        save_cache(cache)
        return extracted
    except Exception as e:
        print(f"  Geocoding failed for {lat}, {lon}: {e}")
        return None

def determine_display_name(loc_id, extracted):
    if extracted.get("city"):
        return extracted["city"]
    if extracted.get("village"):
        return extracted["village"]
    if extracted.get("district"):
        return extracted["district"]
    return f"Grid {loc_id}"

def run_enrichment():
    client = _require_database()
    
    print("Fetching locations from Supabase...")
    # Fetch all locations
    result = client.table("locations").select("*").execute()
    locations = result.data
    
    print(f"Found {len(locations)} locations. Starting enrichment...")
    
    cache = load_cache()
    
    stats = {
        "total": len(locations),
        "with_city": 0,
        "with_village": 0,
        "with_district": 0,
        "with_state": 0,
        "with_country": 0,
        "missing_all": 0
    }

    for i, loc in enumerate(locations):
        loc_id = loc["id"]
        lat = loc["latitude"]
        lon = loc["longitude"]
        
        print(f"[{i+1}/{len(locations)}] Processing Grid {loc_id} ({lat}, {lon})...")
        
        extracted = reverse_geocode(lat, lon, cache)
        
        if not extracted:
            stats["missing_all"] += 1
            continue
            
        if extracted.get("city"): stats["with_city"] += 1
        if extracted.get("village"): stats["with_village"] += 1
        if extracted.get("district"): stats["with_district"] += 1
        if extracted.get("state"): stats["with_state"] += 1
        if extracted.get("country"): stats["with_country"] += 1
        
        if not any(extracted.values()):
            stats["missing_all"] += 1
            
        display_name = determine_display_name(loc_id, extracted)
        
        # Update Supabase
        update_payload = {
            "name": display_name,
            "city": extracted.get("city"),
            "village": extracted.get("village"),
            "district": extracted.get("district"),
            "state": extracted.get("state"),
            "country": extracted.get("country") or "India"
        }
        
        client.table("locations").update(update_payload).eq("id", loc_id).execute()
        
    print("\n" + "="*40)
    print(" ENRICHMENT VALIDATION REPORT")
    print("="*40)
    print(f"Total locations:             {stats['total']}")
    print(f"Locations with city/town:    {stats['with_city']}")
    print(f"Locations with village:      {stats['with_village']}")
    print(f"Locations with district:     {stats['with_district']}")
    print(f"Locations with state:        {stats['with_state']}")
    print(f"Locations with country:      {stats['with_country']}")
    print(f"Locations missing metadata:  {stats['missing_all']}")
    print("="*40)

if __name__ == "__main__":
    run_enrichment()
