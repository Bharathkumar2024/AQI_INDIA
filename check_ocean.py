from database import supabase

INDIA_STATES = {
    "Andhra Pradesh", "Arunachal Pradesh", "Assam", "Bihar", "Chhattisgarh",
    "Goa", "Gujarat", "Haryana", "Himachal Pradesh", "Jharkhand", "Karnataka",
    "Kerala", "Madhya Pradesh", "Maharashtra", "Manipur", "Meghalaya", "Mizoram",
    "Nagaland", "Odisha", "Punjab", "Rajasthan", "Sikkim", "Tamil Nadu",
    "Telangana", "Tripura", "Uttar Pradesh", "Uttarakhand", "West Bengal",
    "Delhi", "Jammu and Kashmir", "Ladakh", "Puducherry", "Chandigarh",
    "Andaman and Nicobar Islands", "Dadra and Nagar Haveli", "Daman and Diu",
    "Lakshadweep", "Northern Province"  # Northern Province is Sri Lanka - will be filtered
}

res = supabase.table('locations').select('id, latitude, longitude, city, state, country').execute()
non_india = []
india_count = 0
for loc in res.data:
    s = loc.get('state') or ''
    c = loc.get('country') or ''
    if not s:
        print(f"NO STATE: id={loc['id']} ({loc['latitude']},{loc['longitude']}) country={c}")
        non_india.append(loc['id'])
    elif s not in INDIA_STATES:
        print(f"NON-INDIA: id={loc['id']} ({loc['latitude']},{loc['longitude']}) state={s}, country={c}")
        non_india.append(loc['id'])
    else:
        india_count += 1

print(f"\nIndia locations: {india_count}")
print(f"Non-India / Ocean locations: {len(non_india)}")
print(f"Non-India IDs: {non_india}")
