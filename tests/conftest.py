import json
from pathlib import Path

# HA 2026.11 installs its voluptuous compatibility layer at import time.
import homeassistant  # noqa: F401
import pytest

FIXTURE = Path(__file__).parent / "fixtures" / "app-writes.json"


@pytest.fixture(scope="session")
def app_writes():
    return json.loads(FIXTURE.read_text())
