"""The unit a value per share is quoted in: a filing counts its shares before a split that came later (2026-12-25), and an ADS is a fraction or a multiple of a share."""
import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1])]
import gemini_ondemand as G  # noqa: E402
import qwen_site  # noqa: E402
from qwen_c.value import distributions  # noqa: E402


def test_the_unit_is_the_nearest_of_one_a_split_and_an_ads_ratio():
    unit = qwen_site.shares_per_filed
    assert unit(1.0) == 1.0 == unit(1.3) == unit(0.75)                                 # dilution and buybacks stay in the value a share
    assert unit(1.44, [1.5]) == 1.5 and unit(1.44) == 1.0                              # a 3 for 2 split is only known from the record of splits
    assert unit(0.95, [1.5]) == 1.0 and unit(1.02, [8.0]) == 1.0                       # the filing already counts the shares after it
    assert unit(7.57, [8.0]) == 8.0 == unit(7.57) and unit(5.7, [2.0, 6.0]) == 6.0     # bought-back shares do not make it a 7.57 for 1 split
    assert unit(0.4984) == 0.5 and unit(0.1003) == pytest.approx(0.1) and unit(19.99) == 20.0 and unit(2.5) == 2.5


def test_a_split_since_the_filing_moves_the_values_and_is_said():
    def row():
        return {"equity_value": 5000.0, "filed_shares": 100.0, "value_per_filed_share": {"bear": 40.0, "base": 50.0, "bull": 60.0}}
    asked, r, same = [], row(), row()
    qwen_site.quote_units({"AAA": (r, {}), "BBB": (same, {})}, {"AAA": {"price": 20.0, "marketCap": 20.0 * 144}, "BBB": {"price": 20.0, "marketCap": 20.0 * 95}}, lambda t: asked.append(t) or [1.5])
    assert asked == ["AAA"] and r["value_base"] == pytest.approx(50 / 1.5) and "x1.5" in r["share_unit_note"]
    assert same["value_base"] == 50.0 and same["share_unit_note"] is None


def test_a_value_per_filed_share_is_set_beside_the_price_of_a_filed_share(monkeypatch):
    """An ADS of 25 shares at $50: an item worth $0.40 a share is a fifth of the $2 a share costs, not 1% of $50 (2026-12-31)."""
    import decided_value as D
    asked, splits = [], []
    monkeypatch.setattr(D.distributions, "split_units", lambda t, online: (asked.append(t) or splits, None))
    price = lambda quoted, filed=1000.0: D.filed_price("AAA", 50.0, 50.0 * quoted, filed, online=False)      # noqa: E731
    assert price(40.0) == pytest.approx(2.0) and price(2000.0) == pytest.approx(100.0) and price(1440.0) == 50.0      # 25 shares an ADS; two ADSs a share; 44% more shares and no split on record
    splits.append(1.5), asked.clear()
    assert price(1440.0) == pytest.approx(75.0) and asked == ["AAA"]                   # a 3 for 2 split since the filing
    asked.clear()
    assert price(1060.0) == 50.0 and asked == []                                       # dilution alone: the quoted price, and the record of splits is not asked
    assert D.filed_price("AAA", None, 1.0, 1.0, online=False) is None and D.filed_price("AAA", 50.0, None, 1.0, online=False) == 50.0
    monkeypatch.setattr(D.distributions, "split_units", lambda t, online: (None, "no record"))
    assert price(1440.0) == 50.0


def test_an_equity_value_of_zero_is_a_value():
    row = {"equity_value": 0.0, "filed_shares": 100.0, "value_per_filed_share": {"bear": 0.0, "base": 0.0, "bull": 0.0}}
    qwen_site.quote_units({"AAA": (row, {})}, {"AAA": {"price": 20.0, "marketCap": 20.0 * 100}})
    assert (row["value_base"], row["value_bear"], row["value_bull"], row["upside"]) == (0.0, 0.0, 0.0, -1.0)


@pytest.mark.dividends
def test_the_splits_are_read_newest_first_and_a_spin_off_is_none(tmp_path):
    rows = [("2025-03-01", 3.0), ("2026-02-01", 1.067), ("2026-09-01", 1.5), ("2026-10-01", 0.2)]
    got, why = distributions.split_units("AAA", online=True, fetch=lambda s: rows, root=tmp_path)
    assert why is None and got == pytest.approx([0.2, 0.3, 0.9])
    assert distributions.split_units("AAA", online=False, root=tmp_path)[0] == got and json.loads((tmp_path / "AAA.json").read_text(encoding="utf-8"))["splits"][0][1] == 3.0
    boom = lambda s: (_ for _ in ()).throw(ValueError("no price record"))              # noqa: E731
    assert distributions.split_units("BBB", online=True, fetch=boom, root=tmp_path) == (None, "split_download_failed:ValueError")
    assert distributions.split_units("BBB", online=False, root=tmp_path) == (None, "no_split_record_offline")


def test_the_publisher_asks_the_split_record_and_goes_on_without_it(monkeypatch):
    said = []
    monkeypatch.setattr(G, "log", said.append)
    monkeypatch.setattr(distributions, "split_units", lambda t, *, online: ([1.5], None) if t == "AAA" else (None, "split_download_failed:ValueError"))
    assert G.splits("AAA") == [1.5] and not said
    assert G.splits("BBB") == () and "split_download_failed" in said[0]
