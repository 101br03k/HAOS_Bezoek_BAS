"""Constants for the Bezoek BAS integration."""
DOMAIN = "bezoekbas"
BASE_URL = "https://bezoekbas.nl"
LIST_URL = f"{BASE_URL}/home/actuele-informatie/"
REST_URL = (
    f"{BASE_URL}/wp-json/wp/v2/runway?per_page=2&orderby=date&order=desc"
)
FEED_URLS = [f"{BASE_URL}/runway/feed/", f"{BASE_URL}/feed/?post_type=runway"]
ARCHIVE_URL = f"{BASE_URL}/runway/"

CONF_SCAN_INTERVAL = "scan_interval"
DEFAULT_SCAN_INTERVAL = 10  # minutes

ATTRIBUTION = "Data: bezoekbas.nl (LVNL / Royal Schiphol Group)"
CARD_URL = "/bezoekbas/bezoekbas-card.js"
STORAGE_KEY = "bezoekbas.history"
STORAGE_VERSION = 1

EVENT_NEW = "bezoekbas_new_publication"
EVENT_UPDATED = "bezoekbas_publication_updated"
