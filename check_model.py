import joblib

model = joblib.load("aqi_model.pkl")
feature_names = joblib.load("feature_names.pkl")

print("\n========== MODEL CHECK ==========\n")

print("Number of features:", len(feature_names))

print("\nFeatures expected by model:\n")

for i, feature in enumerate(feature_names, 1):
    print(f"{i:02d}. {feature}")

print("\n=================================")