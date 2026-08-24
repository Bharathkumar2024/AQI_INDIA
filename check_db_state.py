import os
from dotenv import load_dotenv

load_dotenv(override=True)

try:
    from database import _require_database
    client = _require_database()
    
    print("Checking locations table...")
    loc_result = client.table("locations").select("id", count="exact").limit(1).execute()
    print(f"Locations count: {loc_result.count}")
    
    print("Checking locations metadata (nulls)...")
    loc_meta = client.table("locations").select("*").is_("city", "null").is_("district", "null").limit(5).execute()
    print(f"Locations with null metadata (sample): {len(loc_meta.data)}")
    
    print("Checking aqi_history table...")
    hist_result = client.table("aqi_history").select("id", count="exact").limit(1).execute()
    print(f"History count: {hist_result.count}")
    
except Exception as e:
    print(f"Error checking DB: {e}")
