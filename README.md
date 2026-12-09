# BrizLabs Micro String Lights (Home Assistant, local Bluetooth)

Custom integration v0.4.2, for BrizLabs RY micro string lights over local BLE. No cloud.

This fork of [tgmstudios/brizlabs-ha](https://github.com/tgmstudios/brizlabs-ha) fixes recovery after Bluetooth service loss. A `WriteValue` / `UnknownObject` error previously left the light marked available and subsequent commands reused its stale GATT characteristic. Failed or timed-out writes now invalidate the connection and wake the reconnect loop, which discovers fresh services. Connection checks happen under the write lock, so queued commands cannot use a client that disappeared while waiting. The integration uses Home Assistant's shared Bluetooth discovery and connection manager instead of creating its own scanner and assuming `hci0`.

A command interrupted by disconnection still reports failure; it is not silently replayed after a partial write. Once the light becomes available again, retry the command. This fix recovers the integration; it does not fix crashes in the host's `bluetoothd` daemon.

This version also ports the app-captured `scene_select` protocol from [upstream PR #1](https://github.com/tgmstudios/brizlabs-ha/pull/1), commit `8c11a07`, while retaining the fork's transport. The upstream capture was made on a 500-LED RY curtain; compatibility with other strings must be checked on the actual hardware. Tests cover the captured writes plus the connection-recovery regressions. The old inferred HS/palette protocol is removed. Unofficial, not affiliated with BrizLabs or Tuya.

## Verified behavior in this fork

### Power and brightness order in 0.4.2

A controlled comparison on December 8 found different behavior in two RY controllers. Starting from Off, a request ordered as `switch_led: true`, then `bright_value: 100` left one controller Off at brightness 100; the other became On at 100. The failing controller acknowledged both requested values, but a separate `thing.property.get` returned its actual Off state. Starting from Off and reversing the property order to `bright_value: 20`, then `switch_led: true` produced On at 20 on both controllers. The difference persisted when sending the same frames over their existing Bluetooth connections without HA scene processing. Both exposed the same GATT interface, MTU, and basic mode/settings; their firmware versions were not exposed, so a specific firmware revision has not been identified.

Version 0.4.2 sends ordinary brightness-plus-On requests with **brightness before power**. It retains the `bright_value` slider path and changes neither the effect commands nor the connection/reconnect implementation. Scenes can keep their intended brightness rather than needing a power-only entry. An already-on light can mask the old ordering bug, which explains why successful slider dimming was not sufficient coverage of turning on from Off.

All **81 tests pass locally** on Python 3.14/HA 2026.11.1, including six new checks of serialized property order from On and Off at three brightness levels. These check the actual encoded Bluetooth payload; ordinary Python dictionary comparisons would miss the order difference. The retained reconnect tests still pass. Physical validation through the installed 0.4.2 integration is recorded separately after deployment.

### Earlier scene and reconnect checks

On December 7, 2026, a BrizLabs micro string was physically observed using Home Assistant 2026.11.1 on a Raspberry Pi 4B:

- Ordinary brightness control increased the light to 100%; an app-captured scene command at 20% then visibly dimmed it.
- `C1 Steady On` produced steady warm white; `C2 Steady On` produced steady multicolor.
- After installing 0.4.1, turning the light off, reloading its integration, and applying a scene with `state: on`, `brightness: 128`, and `effect: C1 Steady On` visibly restored steady warm white. HA showed about 50% brightness; that percentage was not optically measured.

The 0.4.1 release's 75 tests passed on Python 3.14/HA 2026.11.1 [in Linux CI](https://github.com/baileyji/brizlabs-ha/actions/runs/47982063275), including the retained reconnect tests and regressions for dimming after scene selection and state handling after failed writes. Other effects, music modes, and long-term physical reliability are not established by these checks. The reconnect loop and disconnect callback remain unchanged from 0.3.1; this physical check exercised integration reload, not a host Bluetooth crash.

The manifest requires `bleak-retry-connector>=4.7.1` rather than pinning HA's shared dependency, allowing Home Assistant to select its compatible version on later upgrades. The reproducible test environment remains pinned to 4.7.1.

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

HACS installs from the latest GitHub release if one exists, otherwise from the default branch. Packaging checks (HACS validation, hassfest, tests) run in GitHub Actions.

## What changed in v0.4.0
v0.3 controlled scenes through `dreamlight_scene_mode` / `work_mode` payloads inferred from a related product. An HCI capture of the official app proved the actual protocol is different: scenes are a single `scene_select` string, `work_mode` is never written, and brightness, colour/white balance, and speed all ride inside `scene_select`. v0.4.0 replaces the old codec end to end. The palette and direction selects, `paint_segments`, HS colour, and the pixel-count number are removed (they belong to the old codec and the device ignores them). Light unique IDs are unchanged, so existing automations keep working.

## Entities
- **Light** – on/off, brightness, and an *effect* list: the 14 app scene tiles (`C1 Steady On`, `C2 Steady On`, `Color Mixture`, `Fade`, `C1 Breath`, `C2 Breath`, `C1 Flash`, `C2 Flash`, `Chasing-Flash 1`, `Chasing-Flash 2`, `Sequential`, `Alternating Flash`, `Slow-Glow`, `In Waves`), plus `Loop` and `Music`. Effect selection uses the captured scene command and preserves the current brightness unless another brightness is requested. Ordinary dimming retains the verified `bright_value` command and does not reselect a remembered scene. Reported `bright_value` takes precedence over a remembered scene's brightness.
- **White mix** (number, 0–100 %) – the colour↔white balance field of the active scene (0 = full colour, 100 = full white). Available while a scene is active.
- **Scene speed** (number, 0–4) – animation speed of the active scene; 0 is steady. Available while a scene is active.
- **Music sensitivity** (number, 0–100) – microphone sensitivity for music mode.
- **Music mode** (select) – `Rock & Roll`, `Jazz`, `Classical`, `Energy`, `Roll`, `Pop`, `Rock`, `Kpop` (`device_music` 0–7, verified by ordered capture). Usable whenever the device is connected; the selection is tracked locally because the device never reports `device_music` back.

## Services
- `brizlabs.set_scene` – `address`, `effect` (scene name), optional `brightness` (0–1000), `mix` (0–1000), `speed` (0–4), and `combine` (loop sequence as concatenated scene hex ids, e.g. `2021`; defaults to all 14 scenes).
- `brizlabs.set_properties` – send raw device properties (advanced; no validation).

## Protocol notes (`scene_select`)
Every scene change is one `thing.property.set` carrying `scene_select`: 17 hex characters — `scene(2) brightness(4) white_mix(4) speed(2) reserved(5)`. Scene ids are `20`–`2d` for the grid and `1e` for loop; brightness and mix are 0–1000; speed is 0 for the steady scenes and 1–4 otherwise; the reserved tail is always `00000`. Loop additionally writes `scene_combine` (the hex-concatenated ids to cycle). Music mode is a bare `device_music` write; on/off is `switch_led`. The tested string reports basic power, brightness, work mode, and a numeric scene identifier, but does not return `scene_select` or `device_music`. Detailed scene settings therefore track completed writes; they may be unknown after a restart or stale after changes in another app. Brightness-only commands do not depend on that remembered scene.

## Known limits
- The device accepts only one Bluetooth central at a time; the official app and Home Assistant cannot both be connected.
- Scene names come from the app's tile labels in grid order; effect names could change if a firmware/app revision reorders the grid.
- Tests use fake Bluetooth devices and captured command fixtures; run with `pip install -r requirements-test.txt` then `python -m pytest tests -q -W error::RuntimeWarning`.
- Scene/mode values are tracked after complete successful writes because these controllers do not consistently report them. A reported On or remembered effect is not optical confirmation that the LEDs are lit.
- Re-save old HA scenes without HS color/painting attributes. Use power and brightness to retain the current appearance, or select a verified effect explicitly.

## License
No license file is included and none has been chosen; visibility of this repository alone does not grant reuse rights.
