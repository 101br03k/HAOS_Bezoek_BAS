"""Bezoek BAS – verwacht baangebruik Schiphol.

Everything that could fail on import is imported lazily, so the config flow
can always be loaded (an import error here causes 'Invalid handler specified').
"""
from __future__ import annotations

import logging
from pathlib import Path

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import CARD_URL, CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL, DOMAIN

_LOGGER = logging.getLogger(__name__)
PLATFORMS = ["sensor"]


async def _register_card(hass: HomeAssistant) -> None:
    data = hass.data.setdefault(DOMAIN, {})
    if data.get("_card"):
        return
    www = Path(__file__).parent / "www"
    path = str(www / "bezoekbas-card.js")
    icon = str(www / "bezoekbas-icon.png")
    try:
        try:
            from homeassistant.components.http import StaticPathConfig

            await hass.http.async_register_static_paths([
                StaticPathConfig(CARD_URL, path, False),
                StaticPathConfig("/bezoekbas/bezoekbas-icon.png", icon, True),
            ])
        except ImportError:  # HA < 2024.7
            hass.http.register_static_path(CARD_URL, path, False)
            hass.http.register_static_path("/bezoekbas/bezoekbas-icon.png", icon, True)
        from homeassistant.components.frontend import add_extra_js_url

        add_extra_js_url(hass, f"{CARD_URL}?v=1.5.0")
        data["_card"] = True
    except Exception as err:  # noqa: BLE001 - card is optional, never block setup
        _LOGGER.warning("Kon bezoekbas-card niet registreren: %s", err)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    from .coordinator import BezoekBasCoordinator

    await _register_card(hass)
    interval = entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
    coord = BezoekBasCoordinator(hass, interval)
    await coord.async_load()
    await coord.async_config_entry_first_refresh()
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coord
    entry.async_on_unload(entry.add_update_listener(_reload))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    return ok
