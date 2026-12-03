# BrizLabs Micro String Lights (Home Assistant, local Bluetooth)

Custom integration v0.3.1, for BrizLabs RY micro string lights over local BLE. No cloud.

This fork of [tgmstudios/brizlabs-ha](https://github.com/tgmstudios/brizlabs-ha) fixes recovery after Bluetooth service loss. A `WriteValue` / `UnknownObject` error previously left the light marked available and subsequent commands reused its stale GATT characteristic. Failed or timed-out writes now invalidate the connection and wake the reconnect loop, which discovers fresh services. Connection checks happen under the write lock, so queued commands cannot use a client that disappeared while waiting. The integration uses Home Assistant's shared Bluetooth discovery and connection manager instead of creating its own scanner and assuming `hci0`.

A command interrupted by disconnection still reports failure; it is not silently replayed after a partial write. Once the light becomes available again, retry the command. This fix recovers the integration; it does not fix crashes in the host's `bluetoothd` daemon.

**Validation:** 248 automated tests against Home Assistant 2026.11.1 / Python 3.14, including stale GATT objects, reconnecting to a fresh characteristic, queued/concurrent writes, write timeouts, and unloading. The new transport has not yet been verified on physical lights. Original scene behavior and limitations are retained. Unofficial, not affiliated with BrizLabs or Tuya.

## Installation
### HACS (custom repository)
Requires [HACS](https://www.hacs.dev/). This repository is **not** in the HACS default catalog, so add it manually:

[![Open your Home Assistant instance and open this repository in HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=baileyji&repository=brizlabs-ha&category=integration)

1. HACS → ⋮ (top right) → **Custom repositories**, or use the badge above.
2. Repository: `https://github.com/baileyji/brizlabs-ha`, Type: **Integration**, then **Add**.
3. Find **BrizLabs Micro String Lights** in HACS, **Download**, and restart Home Assistant.
4. Settings → Devices & services → **Add integration** → BrizLabs Micro String Lights.
Requires Home Assistant Bluetooth discovery. This fork is tested on Home Assistant 2026.11.1. Existing BrizLabs integration entries and entity IDs are preserved when replacing the component; do not delete and re-pair working lights. If HACS already manages the upstream repository, switch its repository management to this fork so an upstream update cannot overwrite the fix.

### Manual
Copy `custom_components/brizlabs` into your Home Assistant `config/custom_components/` directory, restart, then add the integration.

HACS installs from the latest GitHub release if one exists, otherwise from the default branch. Packaging checks (HACS validation, hassfest, tests) run in GitHub Actions; the integration has not been installed through HACS on a live Home Assistant by the author.

## Entities
- **Light** – on/off, brightness, HS colour, and an *effect* list (scenes + music modes). Choosing a scene effect sends its first captured (app default) palette and speed.
- **Scene palette** (select) – the 15 app preset palettes (global, offered for every scene): Green gradient, Rainbow 1, Rainbow 2, Rainbow 3, Red, Green, Blue, Cyan, Purple, Orange, Purple + Orange, White + Red, Red + Green, White + Blue, White + Red + Green. Labels are descriptive (app swatches are unlabeled). Older captured palettes that are not presets (e.g. the 7-colour Rainbow) remain as extra options. If the lights show a palette that was not captured (e.g. from `set_scene`), it appears as read-only `Custom: …`; re-selecting it does nothing. Only available while a scene is active. Changing it keeps scene, speed and brightness. The entry updates only when the device reports back.
- **Scene speed** (number, 0–100) – speed byte of the active scene; only available in scene mode.
- **Scene direction** (select, v0.3) – `Left` / `Right`; header byte 0 of the scene payload (0 = Right, 1 = Left). Palette and speed changes preserve it. Only available in scene mode.
- **Music mode** (select) – `Rock & Roll`, `Jazz`, `Classical`, `Energy`, `Roll`, `Pop`, `Rock`, `Kpop` (device_music 0–7, verified by ordered capture). The light effect list also still accepts `Music 0`…`Music 7` and legacy `Music` (= 7).
- **Music sensitivity** and **Pixel count** (numbers) – shown when the device reports them.

## Services
- `brizlabs.set_scene` – `address`, `effect` (scene name), `colors` (1–7 × `{hue 0-360, saturation 0-100, value 0-100}`), optional `speed` (default 50), `brightness` (1–100), `direction` (`Left`/`Right`, default Right).
- `brizlabs.paint_segments` – colour chosen zero-based segments (`address`, `segments`, `hue`, `saturation`, `value`, `segment_count`).
- `brizlabs.set_properties` – send raw device properties (advanced; no validation).

## Provisional names
Scene names come from the app's tile labels, mapped to scene IDs by the **order tapped during capture**, not confirmed against documentation. Some names may be wrong (e.g. `Fall`/`Fade`/`Jump`, IDs 08/07/06); `Scene 16` had no readable label in the screenshot. Music names are verified (v0.3). Scene labels remain provisional. The 4-byte header (direction, scene id, change mode, speed) and 10-byte colour units are inferred from captures. A custom two-color scene was accepted and reported by the device; other combinations and the full 1–7 colour range remain unverified.

## Known limits
- Names may change in later versions, which would change effect names in automations.
- Tests use fake devices and synthetic fixtures; run with `pip install -r requirements-test.txt` then `python -m pytest tests -q -W error::RuntimeWarning`.

## License
No license file is included and none has been chosen; visibility of this repository alone does not grant reuse rights.
