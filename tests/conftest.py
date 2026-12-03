import json
from pathlib import Path

# HA 2026.11 installs its voluptuous compatibility layer at import time.
import homeassistant  # noqa: F401
import pytest

FIXTURE = Path(__file__).parent / "fixtures" / "scene-capture.json"


@pytest.fixture(scope="session")
def capture():
    return json.loads(FIXTURE.read_text())


ORDERED = Path(__file__).parent / "fixtures" / "ordered-presets-capture.json"


@pytest.fixture(scope="session")
def ordered():
    return json.loads(ORDERED.read_text())
