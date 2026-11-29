"""Constants for the Idaho Power integration."""

from datetime import timedelta

DOMAIN = "idaho_power"
UPDATE_INTERVAL = timedelta(hours=3)

# Persistent cookies from the website (the "remember this device" one skips the authenticator code).
CONF_COOKIES = "cookies"
