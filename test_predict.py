import requests, json, time

print("Testing predict-location...")
start = time.time()
r = requests.post(
    "http://127.0.0.1:8000/predict-location",
    json={"latitude": 13.08, "longitude": 80.27},
    timeout=90
)
elapsed = round(time.time() - start, 1)
print(f"Status: {r.status_code}  Time: {elapsed}s")
d = r.json()
if r.status_code == 200:
    print(f"AQI: {d['prediction']['aqi']}  Category: {d['prediction']['category']}")
    print(f"Sentinel status: {d['sentinel']['sentinel_status']}")
    print(f"Weather humidity: {d['weather']['humidity_percent']}%")
    print(f"Database saved: {d.get('database', {}).get('saved')}")
else:
    print(json.dumps(d, indent=2))
