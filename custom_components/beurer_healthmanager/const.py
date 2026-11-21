DOMAIN = "beurer_healthmanager"
CONF_REGION = "region"
DEFAULT_SCAN_MINUTES = 15
MIN_SCAN_MINUTES = 5
MAX_SCAN_MINUTES = 240
# Complete re-download once a day so deletions/edits of older entries are picked up.
FULL_SYNC_HOURS = 24

EVENT_NEW_MEASUREMENT = f"{DOMAIN}_new_measurement"

# Categories returned by /api/v1.1/sync that are exposed in Home Assistant.
# `myHeartFavorite` is UI state of the app and therefore skipped.
CATEGORIES: tuple[str, ...] = (
    "weight",
    "bloodPressure",
    "bloodGlucose",
    "pulseOximetry",
    "temperature",
    "ecg",
    "activity",
    "activityPulse",
    "sleep",
    "water",
    "medication",
    "medicine",
    "comment",
)

# Bookkeeping fields that never become sensors.
META_FIELDS: frozenset[str] = frozenset(
    {
        "id", "syncUpdate", "itemUpdate", "device", "comment", "medicines", "isUserUnknown",
        "slot", "userMode", "unit", "sourceOS", "type1BodyAnalysis", "type2BodyAnalysis",
        "type3BodyAnalysis", "bodyProfile",
    }
)
