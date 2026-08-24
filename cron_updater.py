import sys
import io
import time
import traceback
from datetime import datetime
from app import _predict_for_location
from database import _require_database

# Force UTF-8 stdout so non-ASCII district/city names don't crash on Windows
if hasattr(sys.stdout, 'buffer'):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')

def sweep_india_grid():
    """
    Loops through all points in INDIA_GRID_POINTS and generates predictions.
    This automatically saves the real-time data to Supabase.
    """
    client = _require_database()
    print("Fetching active locations from database...")
    result = client.table("locations").select("*").execute()
    INDIA_STATES = {
        "Andhra Pradesh", "Arunachal Pradesh", "Assam", "Bihar", "Chhattisgarh",
        "Goa", "Gujarat", "Haryana", "Himachal Pradesh", "Jharkhand", "Karnataka",
        "Kerala", "Madhya Pradesh", "Maharashtra", "Manipur", "Meghalaya", "Mizoram",
        "Nagaland", "Odisha", "Punjab", "Rajasthan", "Sikkim", "Tamil Nadu",
        "Telangana", "Tripura", "Uttar Pradesh", "Uttarakhand", "West Bengal",
        "Delhi", "Jammu and Kashmir", "Ladakh", "Puducherry", "Chandigarh",
        "Andaman and Nicobar Islands", "Dadra and Nagar Haveli", "Daman and Diu", "Lakshadweep",
    }
    locations = [loc for loc in result.data if loc.get("state") in INDIA_STATES]
    
    total_points = len(locations)
    print(f"\n[{datetime.now().isoformat()}] Starting India grid sweep ({total_points} locations)...")
    
    success_count = 0
    error_count = 0
    
    for i, loc in enumerate(locations):
        lat, lon = loc["latitude"], loc["longitude"]
        safe_name = (loc.get('name') or loc.get('district') or 'Unknown').encode('ascii', 'replace').decode()
        print(f"  [{i+1}/{total_points}] Processing {safe_name} ({lat}, {lon})...", end="", flush=True)
        try:
            # Pass full metadata from the database so we never reverse-geocode on the fly
            result = _predict_for_location(
                lat=lat, 
                lon=lon, 
                city=loc.get("city"),
                village=loc.get("village"),
                district=loc.get("district"),
                state=loc.get("state")
            )
            
            # Print the result summary
            aqi = result.get("prediction", {}).get("aqi", "?")
            saved = result.get("database", {}).get("saved", False)
            print(f" OK (AQI: {aqi}, Saved to DB: {saved})")
            success_count += 1
            
        except Exception as e:
            print(f" ERROR: {str(e)}")
            error_count += 1
            
        # Optional: Add a small delay between requests to avoid completely hammering Open-Meteo/Earth Engine
        time.sleep(2)

    print(f"[{datetime.now().isoformat()}] Sweep complete! Success: {success_count}, Errors: {error_count}")


if __name__ == "__main__":
    print("==================================================")
    print(" INDIA AQI AUTOMATED BACKGROUND SWEEPER STARTED   ")
    print("==================================================")
    
    if "--once" in sys.argv:
        print("Running one-time sweep (GitHub Actions mode)...")
        try:
            sweep_india_grid()
        except Exception as e:
            print(f"Critical error in sweep loop: {e}")
            traceback.print_exc()
            sys.exit(1)
        sys.exit(0)

    # Run indefinitely
    while True:
        try:
            sweep_india_grid()
        except Exception as e:
            print(f"Critical error in sweep loop: {e}")
            traceback.print_exc()
            
        # Wait 30 minutes so persistent history receives fresh observations.
        wait_seconds = 1800
        print(f"\nWaiting {wait_seconds} seconds before next sweep...\n")
        time.sleep(wait_seconds)
