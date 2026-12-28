"""Sensors for Bezoek BAS."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import ATTRIBUTION, DOMAIN
from .coordinator import BezoekBasCoordinator


def _codes(rws: list[dict]) -> str:
    return ", ".join(r["code"] for r in rws) or "–"


def _summary(slot: dict) -> str:
    if slot["landing"] or slot["takeoff"]:
        return f"Landen {_codes(slot['landing'])} · Starten {_codes(slot['takeoff'])}"
    return slot["text"][:250]


def _find_slot(data: dict | None, offset: int = 0) -> dict | None:
    if not data:
        return None
    now = dt_util.now()
    slots = data.get("slots", [])
    for idx, slot in enumerate(slots):
        start, end = datetime.fromisoformat(slot["start"]), datetime.fromisoformat(slot["end"])
        if offset == 0 and start <= now < end:
            return slot
        if offset == 1 and start > now:
            return slot
    return None


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    coord: BezoekBasCoordinator = hass.data[DOMAIN][entry.entry_id]
    add([
        PublicationSensor(coord, entry),
        SlotSensor(coord, entry, "nu", 0, "mdi:airport"),
        SlotSensor(coord, entry, "volgend", 1, "mdi:clock-fast"),
    ])


class _Base(CoordinatorEntity[BezoekBasCoordinator], SensorEntity):
    _attr_has_entity_name = True
    _attr_attribution = ATTRIBUTION

    def __init__(self, coord: BezoekBasCoordinator, entry: ConfigEntry, key: str) -> None:
        super().__init__(coord)
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)}, name="Bezoekbas",
            manufacturer="BAS / LVNL / Schiphol", entry_type=DeviceEntryType.SERVICE,
            configuration_url="https://bezoekbas.nl/home/actuele-informatie/",
        )


class PublicationSensor(_Base):
    """The latest publication with all parsed details (used by the card)."""

    _attr_icon = "mdi:airplane-clock"
    _attr_name = "Laatste publicatie"
    _unrecorded_attributes = frozenset({"slots", "alternatives", "weather", "maintenance",
                                        "notes", "disclaimer", "intro"})

    def __init__(self, coord, entry) -> None:
        super().__init__(coord, entry, "publicatie")

    @property
    def native_value(self) -> str | None:
        return (self.coordinator.data or {}).get("title")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        d = self.coordinator.data or {}
        return {k: d.get(k) for k in (
            "url", "published", "modified", "is_update", "edited", "revised", "weather",
            "maintenance", "intro", "notes", "disclaimer", "slots", "alternatives",
            "changes_vs_previous", "changes_in_update", "previous_url",
            "source", "content_source", "partial", "candidates", "slot_count")} | {"slot_count": len(d.get("slots") or [])}


class SlotSensor(_Base):
    """Current or next runway combination; re-evaluated every minute."""

    def __init__(self, coord, entry, key: str, offset: int, icon: str) -> None:
        super().__init__(coord, entry, f"baangebruik_{key}")
        self._offset = offset
        self._attr_icon = icon
        self._attr_name = f"Baangebruik {key}"

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(async_track_time_change(self.hass, self._tick, second=0))

    @callback
    def _tick(self, _now) -> None:
        self.async_write_ha_state()

    @property
    def native_value(self) -> str | None:
        slot = _find_slot(self.coordinator.data, self._offset)
        return _summary(slot) if slot else "Geen verwachting"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        slot = _find_slot(self.coordinator.data, self._offset)
        if not slot:
            return {"notes": (self.coordinator.data or {}).get("notes")}
        return {
            "start": slot["start"], "end": slot["end"],
            "van": slot["start_time"], "tot": slot["end_time"],
            "landen": [r["code"] for r in slot["landing"]],
            "starten": [r["code"] for r in slot["takeoff"]],
            "landen_banen": [r["name"] for r in slot["landing"]],
            "starten_banen": [r["name"] for r in slot["takeoff"]],
            "omschrijving": slot["text"],
            "mogelijk_alternatief": bool(slot.get("alternatives")),
            "alternatieven": [a["text"] for a in slot.get("alternatives", [])],
            "gewijzigd": bool(slot.get("changes")),
            "wijzigingen": slot.get("changes", []),
        }
