"""No test may send a Telegram message or touch the live alert state: alerts.py is pointed at the test's own folder and a recorder."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import alerts  # noqa: E402
from qwen_c.tests.conftest import _no_country_charge  # noqa: E402,F401
from qwen_c.value import distributions, tracked  # noqa: E402


@pytest.fixture(autouse=True)
def _quiet_alerts(tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(alerts, "STATE", tmp_path / "alerts.json")
    monkeypatch.setattr(alerts, "notify_telegram", lambda text: sent.append(text) or True)
    return sent


@pytest.fixture(autouse=True)
def _no_door_3(monkeypatch, request):
    """No test reads the live screener list: no name is Door 3's alone unless the test says so."""
    import qwen_ondemand
    if request.node.get_closest_marker("door3") is None:
        monkeypatch.setattr(qwen_ondemand, "door3_only", set)


@pytest.fixture(autouse=True)
def _countries_on_file(monkeypatch, request):
    """No test asks where a company sells unless its marker `country` says so."""
    if request.node.get_closest_marker("country") is None:
        import countries
        monkeypatch.setattr(countries, "ensure", lambda *a, **k: {"status": "read", "rows": []})


@pytest.fixture(autouse=True)
def _v39_steps_apart(tmp_path, monkeypatch, request):
    """No test asks Yahoo: a company has paid no dividends unless the test says so. The hand calculations written before v3.9 check the steps before the
    cash is netted against the debt; test_audit_v39 (its marker `net_cash`) checks that step itself."""
    import decided_value
    monkeypatch.setattr(distributions, "cache_dir", lambda: tmp_path / "dividends")
    monkeypatch.setattr(distributions, "yahoo_dividends", lambda symbol: [])
    if request.node.get_closest_marker("net_cash") is None:
        monkeypatch.setattr(decided_value, "net_cash", lambda b, r: (b, r))
    if request.node.get_closest_marker("tracked") is None:         # the hand calculations keep the filed tax rate and the filed cost of debt; test_tracked.py moves both
        real, check = tracked.value, tracked.recompute
        still = lambda d: dict(d, rf=None, tau_long=d["tau"])  # noqa: E731
        monkeypatch.setattr(tracked, "value", lambda d: real(still(d)))
        monkeypatch.setattr(tracked, "recompute", lambda d, v: check(still(d), v))
    if request.node.get_closest_marker("dividends") is None:
        monkeypatch.setattr(distributions, "paid_since", lambda symbol, fy0, T, *, online: ({"per_share": 0.0, "payments": [], "from": fy0, "to": str(T.date())}, None))
        monkeypatch.setattr(distributions, "split_units", lambda symbol, *, online: ([], None))


def pytest_configure(config):
    config.addinivalue_line("markers", "net_cash: the test runs decided_value.net_cash itself")
    config.addinivalue_line("markers", "tracked: the test runs tracked.value with its refinancing and its tax path")
    config.addinivalue_line("markers", "door3: the test runs qwen_ondemand.door3_only itself")
    config.addinivalue_line("markers", "country: the test runs country.of and countries.ensure themselves")
    config.addinivalue_line("markers", "dividends: the test runs distributions.paid_since or split_units itself")
