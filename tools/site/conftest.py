"""No test may send a Telegram message or touch the live alert state: alerts.py is pointed at the test's own folder and a recorder."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import alerts  # noqa: E402


@pytest.fixture(autouse=True)
def _quiet_alerts(tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(alerts, "STATE", tmp_path / "alerts.json")
    monkeypatch.setattr(alerts, "notify_telegram", lambda text: sent.append(text) or True)
    return sent
