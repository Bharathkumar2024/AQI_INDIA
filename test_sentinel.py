from sentinel import get_sentinel


lat = 11.275
lon = 77.607

print("\n======================================")
print(" SENTINEL-5P RESULT")
print("======================================")

data = get_sentinel(lat, lon)

for key, value in data.items():
    print(f"{key}: {value}")

print("======================================")