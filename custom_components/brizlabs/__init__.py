"""Local Bluetooth control for BrizLabs RY micro string lights."""

import asyncio
import logging
import time
import uuid

import voluptuous as vol
from bleak import BleakClient
from bleak.exc import BleakError
from bleak_retry_connector import establish_connection
from homeassistant.components import bluetooth
from homeassistant.core import HomeAssistant

from . import scenes
from .const import DOMAIN, NOTIFY_UUID, WRITE_UUID
from .protocol import Decoder, encode

_LOGGER = logging.getLogger(__name__)
PLATFORMS = ["light", "number", "select"]

_COLOUR_SCHEMA = vol.Schema({
    vol.Required("hue"): vol.All(vol.Coerce(float), vol.Range(min=0, max=360)),
    vol.Required("saturation"): vol.All(vol.Coerce(float), vol.Range(min=0, max=100)),
    vol.Optional("value", default=100): vol.All(vol.Coerce(float), vol.Range(min=0, max=100)),
})
SET_SCENE_SCHEMA = vol.Schema({
    vol.Required("address"): str,
    vol.Required("effect"): vol.In(sorted(scenes.SCENE_NAMES.values())),
    vol.Required("colors"): vol.All([_COLOUR_SCHEMA], vol.Length(min=1, max=scenes.MAX_COLOURS)),
    vol.Optional("speed", default=50): vol.All(vol.Coerce(int), vol.Range(min=0, max=scenes.MAX_SPEED)),
    vol.Optional("brightness"): vol.All(vol.Coerce(int), vol.Range(min=1, max=100)),
    vol.Optional("direction"): vol.In(scenes.DIRECTION_OPTIONS),
})
WRITE_TIMEOUT = 15
DISCONNECT_TIMEOUT = 10
RECONNECT_DELAY = 10


async def async_setup(hass, config):
    async def set_properties(call):
        address = call.data["address"].upper()
        device = next((d for d in hass.data.get(DOMAIN, {}).values() if d.address == address), None)
        if device is None:
            raise ValueError(f"No BrizLabs device configured at {address}")
        await device.send(call.data["properties"])

    async def paint_segments(call):
        from .light import paint_colour

        address = call.data["address"].upper()
        device = next((d for d in hass.data.get(DOMAIN, {}).values() if d.address == address), None)
        if device is None:
            raise ValueError(f"No BrizLabs device configured at {address}")
        paint = paint_colour(call.data["hue"], call.data["saturation"],
                             call.data.get("value", 100), call.data["segments"],
                             call.data.get("segment_count", 20))
        await device.send({"switch_led": True, "work_mode": "colour", "paint_colour_data": paint})

    async def set_scene(call):
        address = call.data["address"].upper()
        device = next((d for d in hass.data.get(DOMAIN, {}).values() if d.address == address), None)
        if device is None:
            raise ValueError(f"No BrizLabs device configured at {address}")
        colors = [(c["hue"], c["saturation"], c["value"]) for c in call.data["colors"]]
        await device.send(scenes.set_scene_properties(
            call.data["effect"], colors, call.data["speed"], call.data.get("brightness"),
            call.data.get("direction")))

    hass.services.async_register(DOMAIN, "set_scene", set_scene, schema=SET_SCENE_SCHEMA)
    hass.services.async_register(DOMAIN, "set_properties", set_properties,
        schema=vol.Schema({vol.Required("address"): str, vol.Required("properties"): dict}))
    hass.services.async_register(DOMAIN, "paint_segments", paint_segments,
        schema=vol.Schema({vol.Required("address"): str, vol.Required("segments"): [vol.Coerce(int)],
                           vol.Required("hue"): vol.Coerce(float),
                           vol.Required("saturation"): vol.Coerce(float),
                           vol.Optional("value", default=100): vol.Coerce(float),
                           vol.Optional("segment_count", default=20): vol.Coerce(int)}))
    return True


class BrizlabsDevice:
    def __init__(self, hass: HomeAssistant, address: str):
        self.hass = hass
        self.address = address
        self.values = {}
        self.available = False
        self.listeners = set()
        self.client = None
        self.write_char = None
        self.decoder = Decoder()
        self.lock = asyncio.Lock()
        self.task = None
        self.stop = asyncio.Event()
        self.reconnect = asyncio.Event()

    def subscribe(self, callback):
        self.listeners.add(callback)
        return lambda: self.listeners.discard(callback)

    def update(self):
        for callback in tuple(self.listeners):
            callback()

    def notification(self, _sender, data):
        message = self.decoder.feed(bytes(data))
        if not isinstance(message, dict):
            return
        if message.get("type") not in ("thing.property.report", "thing.property.get.response"):
            return
        changed = False
        for key, value in message.get("data", {}).items():
            if isinstance(value, dict) and "value" in value:
                value = value["value"]
            if self.values.get(key) != value:
                self.values[key] = value
                changed = True
        if changed:
            self.update()

    async def run(self):
        while not self.stop.is_set():
            client = None
            self.reconnect.clear()
            try:
                # Use HA's shared scanner and adapter/connection-slot selection.
                # A fabricated hci0 path can outlive a BlueZ restart.
                known = bluetooth.async_ble_device_from_address(
                    self.hass, self.address, connectable=True
                )
                if known is None:
                    raise ConnectionError(f"BrizLabs {self.address} is not in Bluetooth discovery")
                client = await establish_connection(
                    BleakClient, known, self.address,
                    disconnected_callback=self.disconnected,
                    use_services_cache=False,
                )
                self.client = client
                self.decoder = Decoder()
                self.write_char = client.services.get_characteristic(WRITE_UUID)
                notify_char = client.services.get_characteristic(NOTIFY_UUID)
                if not self.write_char or not notify_char:
                    raise RuntimeError("BrizLabs GATT characteristics are missing")
                async with asyncio.timeout(WRITE_TIMEOUT):
                    await client.start_notify(notify_char, self.notification)
                await self.get()
                if self.client is not client or not client.is_connected:
                    raise ConnectionError(f"BrizLabs {self.address} disconnected during setup")
                self.available = True
                self.update()
                while client.is_connected and not self.stop.is_set() and not self.reconnect.is_set():
                    try:
                        await asyncio.wait_for(self.reconnect.wait(), timeout=5)
                    except asyncio.TimeoutError:
                        pass
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                _LOGGER.warning("BrizLabs %s connection: %s", self.address, exc, exc_info=True)
            finally:
                # Do not replace or disconnect a client mid-fragmented message.
                async with self.lock:
                    self.available = False
                    self.client = None
                    self.write_char = None
                    self.update()
                if client:
                    try:
                        async with asyncio.timeout(DISCONNECT_TIMEOUT):
                            await client.disconnect()
                    except Exception:
                        _LOGGER.debug("BrizLabs %s disconnect failed", self.address, exc_info=True)
            if not self.stop.is_set():
                try:
                    await asyncio.wait_for(self.stop.wait(), timeout=RECONNECT_DELAY)
                except asyncio.TimeoutError:
                    pass

    def disconnected(self, client):
        """Invalidate only the current connection, including stale BlueZ objects."""
        if self.client is not client:
            return
        self.available = False
        self.client = None
        self.write_char = None
        self.reconnect.set()
        self.update()

    async def send(self, properties=None):
        message = {
            "msgId": uuid.uuid4().hex[:16],
            "ts": int(time.time()),
            "data": properties if properties is not None else [],
            "type": "thing.property.set" if properties is not None else "thing.property.get",
        }
        async with self.lock:
            client = self.client
            write_char = self.write_char
            if not client or not client.is_connected or write_char is None:
                raise ConnectionError(f"BrizLabs {self.address} is disconnected")
            try:
                async with asyncio.timeout(WRITE_TIMEOUT):
                    for packet in encode(message):
                        if self.client is not client:
                            raise ConnectionError(f"BrizLabs {self.address} disconnected during write")
                        await client.write_gatt_char(write_char, packet, response=True)
                        await asyncio.sleep(0.03)
            except (BleakError, OSError, EOFError, TimeoutError, asyncio.CancelledError):
                # is_connected can remain True after BlueZ removes a GATT object.
                # Wake the connection loop; never reuse that client/characteristic.
                self.disconnected(client)
                raise

    async def get(self):
        await self.send()


async def async_setup_entry(hass, entry):
    device = BrizlabsDevice(hass, entry.data["address"])
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = device
    device.task = hass.async_create_background_task(device.run(), f"brizlabs_{entry.entry_id}")
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass, entry):
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if not ok:
        return False
    device = hass.data[DOMAIN].pop(entry.entry_id)
    device.stop.set()
    if device.task:
        device.task.cancel()
        try:
            await device.task
        except asyncio.CancelledError:
            pass
    return ok
