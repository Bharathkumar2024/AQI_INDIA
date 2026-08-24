import sys
import os
from dotenv import load_dotenv

# Ensure we load the environment variables
load_dotenv()

try:
    from database import supabase, _require_database
    
    print("Testing Supabase connection...")
    
    # 1. Check if client initialized
    client = _require_database()
    print("Supabase client initialized successfully.")
    
    # 2. Try a simple query against aqi_history
    print("Attempting to query 'aqi_history' table...")
    result = client.table("aqi_history").select("location_id", count="exact").limit(1).execute()
    
    print("Connection successful!")
    print(f"Database query executed without errors. Row count: {result.count}")
    sys.exit(0)
except Exception as e:
    print(f"Connection failed: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)
