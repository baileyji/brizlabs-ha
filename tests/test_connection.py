"""Regression tests for Bluetooth service loss and fragmented writes."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from bleak.exc import BleakDBusError
import pytest

from custom_components.brizlabs import BrizlabsDevice
import custom_components.brizlabs as integration
from custom_components.brizlabs.const import WRITE_UUID
from custom_components.brizlabs.light import BrizlabsLight
from custom_components.brizlabs.protocol import Decoder
from tests.fakes import entry


def connected_device(error=None):
    device = BrizlabsDevice(SimpleNamespace(), "00:11:22:33:44:55")
    client = SimpleNamespace(is_connected=True, write_gatt_char=AsyncMock(side_effect=error))
    device.client = client
    device.write_char = object()
    device.available = True
    return device, client


@pytest.mark.parametrize("was_on", [False, True])
@pytest.mark.parametrize("brightness", [51, 128, 255])
async def test_brightness_on_wire_keeps_power_after_brightness(was_on, brightness):
    """Preserve the order verified by readback from two RY controllers.

    One controller acknowledged On/brightness but read back Off/brightness
    when power came first. Reversing the properties applied both values.
    Dict equality alone missed this regression because it ignores key order.
    """
    device, client = connected_device()
    device.values = {"switch_led": was_on, "bright_value": 50}
    await BrizlabsLight(device, entry()).async_turn_on(brightness=brightness)
    decoder = Decoder()
    messages = [decoder.feed(bytes(call.args[1])) for call in client.write_gatt_char.await_args_list]
    sent = [message for message in messages if message]
    assert len(sent) == 1
    assert list(sent[0]["data"].items()) == [
        ("bright_value", round(brightness * 100 / 255)),
        ("switch_led", True),
    ]


async def test_stale_gatt_error_invalidates_connection_even_if_bluez_says_connected():
    error = BleakDBusError("org.freedesktop.DBus.Error.UnknownObject", [
        'Method "WriteValue" on interface "org.bluez.GattCharacteristic1" does not exist'
    ])
    device, client = connected_device(error)
    changed = Mock()
    device.subscribe(changed)
    with pytest.raises(BleakDBusError):
        await device.send({"switch_led": False})
    assert not device.available
    assert device.client is None
    assert device.write_char is None
    assert device.reconnect.is_set()
    changed.assert_called()
    client.write_gatt_char.assert_awaited_once()
    with pytest.raises(ConnectionError):
        await device.send({"switch_led": False})
    client.write_gatt_char.assert_awaited_once()


async def test_waiting_command_rechecks_connection_after_obtaining_lock():
    device, client = connected_device()
    await device.lock.acquire()
    pending = asyncio.create_task(device.send({"switch_led": False}))
    await asyncio.sleep(0)
    device.client = None
    device.write_char = None
    device.lock.release()
    with pytest.raises(ConnectionError):
        await pending
    client.write_gatt_char.assert_not_awaited()


async def test_failed_scene_write_does_not_publish_requested_state():
    device, client = connected_device(BleakDBusError(
        "org.freedesktop.DBus.Error.UnknownObject", ["WriteValue object disappeared"]
    ))
    device.values = {"switch_led": False, "bright_value": 50}
    with pytest.raises(BleakDBusError):
        await device.send({"switch_led": True, "scene_select": "2000c803e80000000"})
    assert device.values == {"switch_led": False, "bright_value": 50}
    assert not device.available


async def test_successful_music_and_scene_changes_do_not_leave_stale_effect_state():
    from custom_components.brizlabs import scenes
    device, _ = connected_device()
    await device.send({"scene_select": "2000c803e80000000"})
    assert device.values["bright_value"] == 20
    assert scenes.effect_for_values(device.values) == "C1 Steady On"
    await device.send({"device_music": 0})
    assert scenes.effect_for_values(device.values) == "Music"
    await device.send({"scene_select": "2001f403e80000000"})
    assert device.values["bright_value"] == 50
    assert scenes.effect_for_values(device.values) == "C1 Steady On"


async def test_repeating_scene_after_slider_change_publishes_brightness_change():
    device, _ = connected_device()
    await device.send({"scene_select": "2000c803e80000000"})
    await device.send({"bright_value": 100})
    changed = Mock()
    device.subscribe(changed)
    await device.send({"scene_select": "2000c803e80000000"})
    assert device.values["bright_value"] == 20
    changed.assert_called_once()


def test_valueless_ack_does_not_turn_false_power_into_truthy_dictionary():
    from custom_components.brizlabs.protocol import encode
    device, _ = connected_device()
    device.values = {"switch_led": False, "bright_value": 50}
    for packet in encode({"type": "thing.property.report", "data": {"switch_led": {"ts": 1}}}):
        device.notification(None, packet)
    assert device.values == {"switch_led": False, "bright_value": 50}


async def wait_until(predicate):
    async with asyncio.timeout(3):
        while not predicate():
            await asyncio.sleep(0.001)


class FakeClient:
    def __init__(self):
        self.is_connected = True
        self.write_char, self.notify_char = object(), object()
        self.services = SimpleNamespace(get_characteristic=lambda uuid: (
            self.write_char if uuid == WRITE_UUID else self.notify_char
        ))
        self.write_gatt_char = AsyncMock()
        self.start_notify = AsyncMock()
        self.disconnect = AsyncMock(side_effect=self._disconnect)

    def _disconnect(self):
        self.is_connected = False


async def test_stale_connection_recovers_and_uses_fresh_characteristic(monkeypatch):
    device = BrizlabsDevice(SimpleNamespace(), "00:11:22:33:44:55")
    first, second = FakeClient(), FakeClient()
    discovered = object()
    lookup = Mock(return_value=discovered)
    connect = AsyncMock(side_effect=[first, second])
    monkeypatch.setattr(integration.bluetooth, "async_ble_device_from_address", lookup)
    monkeypatch.setattr(integration, "establish_connection", connect)
    monkeypatch.setattr(integration, "RECONNECT_DELAY", 0.001)
    task = asyncio.create_task(device.run())
    try:
        await wait_until(lambda: device.available)
        first.write_gatt_char.side_effect = BleakDBusError(
            "org.freedesktop.DBus.Error.UnknownObject", ["WriteValue object disappeared"]
        )
        with pytest.raises(BleakDBusError):
            await device.send({"switch_led": False})
        # is_connected never changed: recovery must be driven by the write failure.
        await wait_until(lambda: device.client is second and device.available)
        first.disconnect.assert_awaited_once()
        device.disconnected(first)  # Late callback from the old connection.
        assert device.client is second and device.available
        await device.send({"switch_led": False})
        assert all(c.args[0] is second.write_char for c in second.write_gatt_char.await_args_list)
        decoder = Decoder()
        messages = [decoder.feed(bytes(c.args[1])) for c in second.write_gatt_char.await_args_list]
        assert any(m and m.get("data") == {"switch_led": False} for m in messages)
        assert connect.await_args.args[1] is discovered
        assert connect.await_args.kwargs["use_services_cache"] is False
        lookup.assert_called_with(device.hass, device.address, connectable=True)
    finally:
        device.stop.set()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    second.disconnect.assert_awaited_once()


async def test_write_timeout_invalidates_stuck_connection(monkeypatch):
    device, client = connected_device()
    async def never_returns(*args, **kwargs):
        await asyncio.Event().wait()
    client.write_gatt_char.side_effect = never_returns
    monkeypatch.setattr(integration, "WRITE_TIMEOUT", 0.01)
    with pytest.raises(TimeoutError):
        await device.send({"switch_led": False})
    assert not device.available and device.client is None
    assert device.reconnect.is_set()


async def test_concurrent_fragmented_commands_stay_separate():
    device, client = connected_device()
    a = {"switch_led": True, "paint_colour_data": "0" * 70}
    b = {"switch_led": False}
    await asyncio.gather(device.send(a), device.send(b))
    decoder = Decoder()
    messages = [decoder.feed(bytes(c.args[1])) for c in client.write_gatt_char.await_args_list]
    assert [m["data"] for m in messages if m] == [a, b]


async def test_failed_platform_unload_preserves_running_device():
    device, _ = connected_device()
    task = asyncio.create_task(asyncio.Event().wait())
    device.task = task
    hass = SimpleNamespace(
        data={"brizlabs": {"entry": device}},
        config_entries=SimpleNamespace(async_unload_platforms=AsyncMock(return_value=False)),
    )
    try:
        assert not await integration.async_unload_entry(hass, SimpleNamespace(entry_id="entry"))
        assert hass.data["brizlabs"]["entry"] is device
        assert not device.stop.is_set() and not task.cancelled()
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
