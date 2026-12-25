"""No test reads the live answers on where a company sells (qwen_c/value/country.py): the charge is 0 unless the test's marker `country` says otherwise."""
import pytest


def pytest_configure(config):
    config.addinivalue_line("markers", "country: the test runs country.of itself")


@pytest.fixture(autouse=True)
def _no_country_charge(request, monkeypatch):
    if request.node.get_closest_marker("country") is None:
        from qwen_c.value import country
        monkeypatch.setattr(country, "of", lambda ticker, folder: (0.0, {"version": country.COUNTRY_VERSION, "points": 0.0, "debt_points": 0.0, "rows": [], "why": None}))
