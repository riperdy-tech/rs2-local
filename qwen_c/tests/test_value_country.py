"""B4: the charge for the countries a company earns in (country.py), its place in the required return (coe.py) and Damodaran's table (tools/country_premium.py).
Made-up figures and names; no network."""
import io
import json
import sys
import urllib.error
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import country_premium as CP  # noqa: E402
from qwen_c.value import coe, country, desk  # noqa: E402

pytestmark = pytest.mark.country
T = datetime(2026, 12, 25, tzinfo=timezone.utc)
SOME = {"US": ("North America", 300.0, .002), "CA": ("North America", 20.0, .0), "DE": ("Western Europe", 40.0, .0), "IT": ("Western Europe", 20.0, .024),
        "BR": ("Central and South America", 30.0, .032), "AR": ("Central and South America", 10.0, .092), "PH": ("Asia", 5.0, .022), "UA": ("Eastern Europe", 2.0, .152)}


def table(asof="2026-07-01", **change):
    c = {k: {"name": k, "region": r, "gdp": g, "premium": p, "default": p / 2} for k, (r, g, p) in SOME.items()}
    c.update({f"X{n:03d}": {"name": f"x{n}", "region": "Africa", "gdp": 1.0, "premium": .05, "default": .025} for n in range(120)})
    c.update(change)
    return {"version": "v", "asof": asof, "editions": ["2026-01", "2026-07"], "countries": c}


def rows(*xs):
    return [{"place": p, "places": k, "share": s} for p, k, s in xs]


def test_the_points_are_the_shares_times_the_premium_over_the_united_states():
    pts, out = country.points(rows(("Home", ["US"], .5), ("Brazil", ["BR"], .3), ("Italy", ["IT"], .2)), table())
    assert pts == pytest.approx(.3 * .030 + .2 * .022)
    assert [round(x["premium"], 4) for x in out] == [0.0, .030, .022]
    assert [x["debt_points"] for x in out] == pytest.approx([0.0, .3 * .015, .2 * .011])                     # the default spreads, half the premiums here, for the lenders


def test_a_country_safer_than_the_united_states_is_no_credit():
    assert country.points(rows(("Germany", ["DE"], 1.0)), table())[0] == 0.0


def test_a_region_is_weighted_by_gdp_and_leaves_out_the_countries_other_rows_name():
    t = table()
    whole = country.points(rows(("South America", ["Central and South America"], 1.0)), t)[0]
    assert whole == pytest.approx((30 * .030 + 10 * .090) / 40)
    pts, out = country.points(rows(("Argentina", ["AR"], .5), ("Rest of South America", ["Central and South America"], .5)), t)
    assert out[1]["premium"] == pytest.approx(.030) and pts == pytest.approx(.5 * .090 + .5 * .030)


def test_a_place_without_a_name_takes_the_world_less_the_named_countries_and_a_part_of_the_united_states_is_the_united_states():
    t = table()
    left = {k: x for k, x in t["countries"].items() if k not in ("US", "BR")}
    want = country.UNNAMED * sum(x["gdp"] * max(x["premium"] - .002, 0) for x in left.values()) / sum(x["gdp"] for x in left.values())
    _, out = country.points(rows(("United States", ["US"], .6), ("Brazil", ["BR"], .2), ("Other", [], .2)), t)
    assert out[2]["premium"] == pytest.approx(want)
    assert country.points(rows(("Puerto Rico", ["PR"], 1.0)), t)[0] == 0.0
    _, out = country.points(rows(("North America", ["North America"], .6), ("Africa", ["Africa"], .1), ("Foreign", [], .3)), t)                        # nor the regions other rows name
    left = {k: x for k, x in t["countries"].items() if x["region"] not in ("North America", "Africa")}
    assert out[2]["premium"] == pytest.approx(country.UNNAMED * sum(x["gdp"] * max(x["premium"] - .002, 0) for x in left.values()) / sum(x["gdp"] for x in left.values()))
    every = rows(*((r, [r], .1) for r in sorted({x["region"] for x in t["countries"].values()})), ("Other", [], .1))
    world = country.UNNAMED * sum(x["gdp"] * max(x["premium"] - .002, 0) for x in t["countries"].values()) / sum(x["gdp"] for x in t["countries"].values())
    assert country.points(every, t)[1][-1]["premium"] == pytest.approx(world)                                                                         # every region named: the world
    most = rows(*((r, [r], .1) for r in sorted({x["region"] for x in t["countries"].values()} - {"Eastern Europe"})), ("Other", [], .1))
    assert country.points(most, t)[1][-1]["premium"] == pytest.approx(world)                                                                          # or all but a small one


@pytest.mark.parametrize("doc, says", [
    (table("2025-07-01"), "is of 2025-07-01"), (table(US={"name": "US", "region": "North America", "gdp": 300.0, "premium": .05, "default": .02}), "United States 0.05"),
    (table(BR={"name": "BR", "region": "Mars", "gdp": 1.0, "premium": .03, "default": .02}), "unusable ['BR']"), ({"asof": "2026-07-01"}, "reads wrong")])
def test_a_table_that_is_old_or_reads_wrong_is_not_used(doc, says):
    with pytest.raises(country.TableUnusable, match=says.replace("[", r"\[").replace("]", r"\]")):
        country.usable(doc, date(2026, 12, 25))


def put(folder, doc=None, **answers):
    (folder / "countries").mkdir(exist_ok=True)
    (folder / "country_premium.json").write_text(json.dumps(doc or table(f"{date.today().year}-01-01")), encoding="utf-8")
    for t, a in answers.items():
        (folder / "countries" / f"{t}.json").write_text(json.dumps(a), encoding="utf-8")


def test_a_company_not_read_or_without_a_split_has_no_charge_and_says_why(tmp_path):
    put(tmp_path, AAA={"status": "read", "basis": "customers", "rows": rows(("Brazil", ["BR"], 1.0))}, BBB={"status": "not_stated", "rows": []}, CCC={"status": "unverified", "rows": []})
    pts, rec = country.of("AAA", tmp_path)
    assert pts == pytest.approx(.030) == rec["points"] and rec["debt_points"] == pytest.approx(.015) and rec["why"] is None and rec["basis"] == "customers" and rec["table"]["editions"]
    put(tmp_path, EEE={"status": "read", "rows": rows(("Argentina", ["AR"], .5), ("Home", ["US"], .5))}, FFF={"status": "read", "rows": rows(("Argentina", ["AR"], .2), ("Home", ["US"], .8))})
    assert [country.of(t, tmp_path)[1]["em_borrower"] for t in ("EEE", "FFF", "BBB")] == [True, False, False]                       # 4.4 points: old coupons are no guide to what its lenders ask
    assert [(country.of(t, tmp_path)[0], country.of(t, tmp_path)[1]["why"]) for t in ("BBB", "CCC", "DDD")] == [(0.0, "not_stated"), (0.0, "unverified"), (0.0, "not_read")]


@pytest.fixture
def rate(tmp_path, monkeypatch):
    monkeypatch.setattr(coe, "closure_path", lambda: tmp_path / "reference_closure.json")
    monkeypatch.setattr(coe, "market_premium", lambda *a, **k: (0.043, "2026-12-15", None))
    monkeypatch.setattr(coe.rs2_data, "anchor_risk_free_rate", lambda: (0.045, "x(2026-12-01)"))
    monkeypatch.setattr(coe.rs2_data, "anchor_terminal_g", lambda: (0.0375, "y(2026-12-01)"))
    monkeypatch.setattr(coe.rs2_data, "coe_loading", lambda s: (1.2, 1.3, "z"))
    monkeypatch.setattr(coe.rs2_data, "reference_closure", lambda *a, **k: (0.05, "2026-12-15", None))
    monkeypatch.delenv(coe.ARCHIVAL_ENV, raising=False)
    own = lambda b: lambda *a, **k: {"beta_own": b, "beta_se": .01, "days": 1000, "first_day": "a", "last_day": "b", "why": None}  # noqa: E731
    return lambda ticker, beta=1.0: coe.cost_of_equity("Technology", T, ticker=ticker, own_beta=own(beta))


def test_the_charge_is_added_to_the_required_return_whatever_the_beta(tmp_path, rate):
    put(tmp_path, AAA={"status": "read", "basis": "customers", "rows": rows(("Brazil", ["BR"], 1.0))}, BBB={"status": "read", "basis": "customers", "rows": rows(("Home", ["US"], 1.0))})
    for beta in (.6, 1.0, 1.9):
        (with_, p), (without, q) = rate("AAA", beta), rate("BBB", beta)
        assert with_ - without == pytest.approx(.030)
        assert p["country"]["points"] == pytest.approx(.030) and q["country"]["points"] == 0.0
    r, p = rate("CCC")
    assert r == pytest.approx(rate("BBB")[0]) and "country_not_read" in p["stamps"] and p["version"] == coe.COE_OWN_VERSION == "m3q.coe.v7"


def test_no_company_is_valued_without_a_usable_table(tmp_path, rate):
    with pytest.raises(desk.DeskRefusal, match="country_premium"):
        rate("AAA")


def edition(monkeypatch, premiums, date_cell=None, gdp_us=28_000_000.0, extra=()):
    """A file in the shape of his: the table by region with its header, subtotal rows and all the countries."""
    import openpyxl
    region = {v: "Africa" for v in CP.ISO}
    region.update({"United States": "North America", "Brazil": "Central and South America", "Poland": "Eastern Europe & Russia"})
    wb = openpyxl.Workbook()
    s = wb.active
    s.title = CP.SHEET
    s.append(["Country", "GDP (in millions)", "Moody's rating", "Adj. Default Spread", "Equity Risk Premium", "Country Risk Premium", "Region"])
    for n in CP.ISO:
        s.append([n, gdp_us if n == "United States" else 500_000.0, "B1", premiums.get(n, .03) / 2, .05, premiums.get(n, .03), region[n]])
    s.append(["Africa", 1e6, None, None, .05, .03, None])
    for x in extra:
        s.append(x)
    d = wb.create_sheet("ERPs by country")
    d.append(["Date of update:", date_cell])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def test_the_table_is_the_mean_of_his_two_newest_editions(monkeypatch):
    new, old = edition(monkeypatch, {"Brazil": .030, "United States": .002}), edition(monkeypatch, {"Brazil": .036, "United States": .002}, datetime(2026, 1, 5))
    files = {"datasets/ctrypremJuly26.xlsx": new, "datasets/ctryprem.xlsx": old}
    asked = []
    def get(url):
        asked.append(url)
        return files[url.removeprefix(CP.BASE)]
    doc = CP.combine(CP.editions(date(2026, 12, 25), get))
    assert doc["editions"] == ["2026-01", "2026-07"] and doc["asof"] == "2026-07-01" and len(asked) == 2
    assert doc["countries"]["BR"]["premium"] == pytest.approx(.033) and doc["countries"]["BR"]["default"] == pytest.approx(.0165) and doc["countries"]["PL"]["region"] == "Eastern Europe" and len(doc["countries"]) == len(CP.ISO)


def test_a_country_that_jumps_between_the_editions_is_told_once_with_the_companies_that_sell_there(tmp_path, monkeypatch):
    a, b = CP.parse(edition(monkeypatch, {"Brazil": .070, "Poland": .030})), CP.parse(edition(monkeypatch, {"Brazil": .270, "Poland": .079}))
    out, sent = tmp_path / "country_premium.json", []
    put(tmp_path, AAA={"rows": rows(("Brazil", ["BR"], .04))}, BBB={"rows": rows(("Region", ["BR", "PL"], 1.0))})
    out.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(CP, "OUT", out)
    monkeypatch.setattr(CP, "editions", lambda today: {f"{today.year}-01": a, f"{today.year}-07": b})
    monkeypatch.setattr(CP, "notify", lambda text: sent.append(text) or True)
    assert CP.main(["--update"]) == 0 == CP.main(["--update"]) and len(sent) == 1
    assert "Brazil 7.0 to 27.0 points (sells there: AAA)" in sent[0] and "Poland" not in sent[0]


def test_before_july_the_two_newest_are_january_and_last_july(monkeypatch):
    files = {"datasets/ctryprem.xlsx": edition(monkeypatch, {}, datetime(2027, 1, 5)), "datasets/ctrypremJuly26.xlsx": edition(monkeypatch, {})}
    def get(url):
        p = url.removeprefix(CP.BASE)
        if p not in files:
            raise urllib.error.HTTPError(url, 404, "Not Found", None, None)
        return files[p]
    assert sorted(CP.editions(date(2027, 3, 1), get)) == ["2026-07", "2027-01"]


def test_an_edition_that_no_longer_reads_as_it_did_is_refused_and_the_last_table_stays(tmp_path, monkeypatch, capsys):
    with pytest.raises(ValueError, match="without a code"):
        CP.parse(edition(monkeypatch, {}, extra=[["Atlantis", 1e6, "B1", .01, .05, .03, "Africa"]]))
    with pytest.raises(ValueError, match="does not fit"):
        CP.combine({"2026-01": CP.parse(edition(monkeypatch, {}, gdp_us=28_000.0)), "2026-07": CP.parse(edition(monkeypatch, {}, gdp_us=28_000.0))})
    out = tmp_path / "country_premium.json"
    out.write_text("{\"kept\": 1}", encoding="utf-8")
    monkeypatch.setattr(CP, "OUT", out)
    monkeypatch.setattr(CP, "editions", lambda today: (_ for _ in ()).throw(OSError("no network")))
    assert CP.main(["--update"]) == 1 and json.loads(out.read_text(encoding="utf-8")) == {"kept": 1} and "stays as it is" in capsys.readouterr().out
