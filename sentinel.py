import ee
from datetime import datetime, timedelta


# ============================================================
# CONFIGURATION
# ============================================================

EE_PROJECT = "cedar-setup-502809-q2"

SEARCH_DAYS = 7
MAX_IMAGES = 20
BUFFER_METERS = 5000


# ============================================================
# INITIALIZE EARTH ENGINE
# ============================================================

try:
    ee.Initialize(project=EE_PROJECT)
    print("Earth Engine initialized successfully.")

except Exception as e:
    print("Earth Engine initialization failed.")
    print(e)
    raise


# ============================================================
# SENTINEL-5P PRODUCTS
# ============================================================

PRODUCTS = {

    "NO2": {
        "collection": "COPERNICUS/S5P/NRTI/L3_NO2",
        "band": "tropospheric_NO2_column_number_density",
        "output": "sentinel_tropospheric_NO2_column_number_density"
    },

    "SO2": {
        "collection": "COPERNICUS/S5P/NRTI/L3_SO2",
        "band": "SO2_column_number_density",
        "output": "sentinel_SO2_column_number_density"
    },

    "CO": {
        "collection": "COPERNICUS/S5P/NRTI/L3_CO",
        "band": "CO_column_number_density",
        "output": "sentinel_CO_column_number_density"
    },

    "O3": {
        "collection": "COPERNICUS/S5P/NRTI/L3_O3",
        "band": "O3_column_number_density",
        "output": "sentinel_O3_column_number_density"
    },

    "HCHO": {
        "collection": "COPERNICUS/S5P/NRTI/L3_HCHO",
        "band": "tropospheric_HCHO_column_number_density",
        "output": "sentinel_tropospheric_HCHO_column_number_density"
    }
}


# ============================================================
# DEFAULT RESULT
# ============================================================

def create_empty_result():

    return {

        "sentinel_tropospheric_NO2_column_number_density": None,

        "sentinel_SO2_column_number_density": None,

        "sentinel_CO_column_number_density": None,

        "sentinel_O3_column_number_density": None,

        "sentinel_tropospheric_HCHO_column_number_density": None,

        "sentinel_observation_time": None,

        "sentinel_source": "Sentinel-5P NRTI",

        "sentinel_status": "No valid data"
    }


# ============================================================
# GET VALUE FROM EXACT PIXEL
# ============================================================

def get_exact_value(image, band, point):

    try:

        result = (
            image
            .select(band)
            .reduceRegion(
                reducer=ee.Reducer.first(),
                geometry=point,
                scale=1113,
                bestEffort=True,
                maxPixels=100000
            )
            .getInfo()
        )

        if not result:
            return None

        value = result.get(band)

        if value is None:
            return None

        return float(value)

    except Exception as e:

        print(
            f"Exact pixel error [{band}]: {e}"
        )

        return None


# ============================================================
# BUFFER FALLBACK
# ============================================================

def get_buffer_value(image, band, point):

    try:

        region = point.buffer(BUFFER_METERS)

        result = (
            image
            .select(band)
            .reduceRegion(
                reducer=ee.Reducer.mean(),
                geometry=region,
                scale=1113,
                bestEffort=True,
                maxPixels=100000
            )
            .getInfo()
        )

        if not result:
            return None

        value = result.get(band)

        if value is None:
            return None

        return float(value)

    except Exception as e:

        print(
            f"Buffer error [{band}]: {e}"
        )

        return None


# ============================================================
# GET LATEST VALID VALUE
# ============================================================

def get_latest_value(
    collection_id,
    band,
    lat,
    lon
):

    point = ee.Geometry.Point([
        float(lon),
        float(lat)
    ])

    now = datetime.utcnow()

    start = now - timedelta(
        days=SEARCH_DAYS
    )

    start_date = start.strftime(
        "%Y-%m-%d"
    )

    end_date = (
        now + timedelta(days=1)
    ).strftime(
        "%Y-%m-%d"
    )

    collection = (
        ee.ImageCollection(collection_id)
        .filterDate(
            start_date,
            end_date
        )
        .filterBounds(point)
        .select(band)
        .sort(
            "system:time_start",
            False
        )
    )

    count = collection.size().getInfo()

    print(
        f"Collection: {collection_id}"
    )

    print(
        f"Images found: {count}"
    )

    if count == 0:

        return {
            "value": None,
            "time": None,
            "method": None
        }

    number_to_check = min(
        count,
        MAX_IMAGES
    )

    image_list = collection.toList(
        number_to_check
    )

    # ========================================================
    # CHECK RECENT IMAGES
    # ========================================================

    for i in range(number_to_check):

        image = ee.Image(
            image_list.get(i)
        )

        # ----------------------------------------------------
        # EXACT PIXEL
        # ----------------------------------------------------

        value = get_exact_value(
            image,
            band,
            point
        )

        method = "exact_pixel"

        # ----------------------------------------------------
        # BUFFER
        # ----------------------------------------------------

        if value is None:

            value = get_buffer_value(
                image,
                band,
                point
            )

            method = "5km_buffer"

        # ----------------------------------------------------
        # VALID VALUE
        # ----------------------------------------------------

        if value is not None:

            timestamp = (
                image
                .get("system:time_start")
                .getInfo()
            )

            if timestamp:

                observation_time = (
                    datetime.utcfromtimestamp(
                        timestamp / 1000
                    )
                    .strftime(
                        "%Y-%m-%d %H:%M:%S"
                    )
                )

            else:

                observation_time = None

            print(
                f"VALID {band}: {value}"
            )

            print(
                f"Method: {method}"
            )

            print(
                f"Time: {observation_time}"
            )

            return {

                "value": value,

                "time":
                    observation_time,

                "method":
                    method
            }

    # ========================================================
    # NO VALID DATA
    # ========================================================

    print(
        f"NO VALID DATA: {band}"
    )

    return {

        "value": None,

        "time": None,

        "method": None
    }


# ============================================================
# MAIN FUNCTION
# ============================================================

def get_sentinel(
    lat,
    lon
):

    result = create_empty_result()

    # ========================================================
    # VALIDATE COORDINATES
    # ========================================================

    lat = float(lat)
    lon = float(lon)

    if not (
        6.0 <= lat <= 37.5
        and
        68.0 <= lon <= 97.5
    ):

        result["sentinel_status"] = (
            "Location outside India"
        )

        return result

    # ========================================================
    # FETCH PRODUCTS
    # ========================================================

    valid_products = 0

    observation_times = []

    for product_name, config in PRODUCTS.items():

        print(
            "\n----------------------------------------"
        )

        print(
            f"Fetching {product_name}"
        )

        print(
            "----------------------------------------"
        )

        data = get_latest_value(

            collection_id=
                config["collection"],

            band=
                config["band"],

            lat=lat,

            lon=lon
        )

        output_name = config["output"]

        # ----------------------------------------------------
        # VALUE
        # ----------------------------------------------------

        result[output_name] = data["value"]

        # ----------------------------------------------------
        # TIME
        # ----------------------------------------------------

        if data["time"]:

            observation_times.append(
                data["time"]
            )

        # ----------------------------------------------------
        # STATUS
        # ----------------------------------------------------

        if data["value"] is not None:

            valid_products += 1

        print(
            f"{output_name}: "
            f"{data['value']}"
        )

    # ========================================================
    # OBSERVATION TIME
    # ========================================================

    if observation_times:

        result["sentinel_observation_time"] = max(
            observation_times
        )

    # ========================================================
    # STATUS
    # ========================================================

    if valid_products == 5:

        result["sentinel_status"] = (
            "All Sentinel-5P products available"
        )

    elif valid_products > 0:

        result["sentinel_status"] = (
            f"{valid_products}/5 "
            "Sentinel-5P products available"
        )

    else:

        result["sentinel_status"] = (
            "No Sentinel-5P products available"
        )

    return result