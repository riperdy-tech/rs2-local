"""B4: where a company's sales are made, read from its annual report (countries.py), and what the charge does to the record, the report and the hourly look.
Made-up companies and figures; the model call is stubbed (runner.call) and nothing is fetched."""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import countries as C  # noqa: E402
import decided_value as D  # noqa: E402
import watch  # noqa: E402
from qwen_c import runner  # noqa: E402
from qwen_c.tests.test_value_country import table  # noqa: E402
from qwen_c.value import country  # noqa: E402

pytestmark = pytest.mark.country
KNOWN = set(country.REGIONS) | {"US", "BR", "AR", "PH", "DE", "IT"}
TABLE = "United States | $600 | 550\nBrazil | 300 | 280\nOther countries | 100 | 90\nTotal net sales | $1,000 | 920"
SAYS = "Net sales are attributed to countries based on the location of the customer."
TEXTS = {"B1": "We make pumps.", "G1": f"{SAYS}\n{TABLE}", "G2": "Most of our clients are located in the United States. The others are concentrated in Europe."}


def q(text, i="G1"):
    return {"id": i, "quote": text}


def answer(**change):
    a = {"rows": [{"place": "United States", "places": ["US"], "amount": "$600", "quote": q("United States | $600 | 550")},
                  {"place": "Brazil", "places": ["BR"], "amount": "300", "quote": q("Brazil | 300 | 280")},
                  {"place": "Other countries", "places": [], "amount": "100", "quote": q("Other countries | 100 | 90")}],
         "total": {"amount": "$1,000", "quote": q("Total net sales | $1,000 | 920")}, "stands_for": "customers", "stands_for_quote": q(SAYS),
         "scale": "millions", "customers_in_words": None, "earns_by": "sells_to_customers", "why": "It sells pumps.", "asset_rows": []}
    return {**a, **change}


def words(main=("US",), elsewhere=(), percent=None, quote="Most of our clients are located in the United States.", i="G2", eq=None):
    return {"main": list(main), "elsewhere": list(elsewhere), "elsewhere_percent": percent, "quote": q(quote, i), "elsewhere_quote": eq}


def test_a_full_answer_is_taken_and_its_table_of_sales_counts():
    a, problem = C.check(answer(), TEXTS, KNOWN)
    assert problem is None
    basis, rows = C.counted(a)
    assert basis == "customers" and [(r["place"], r["places"], round(r["share"], 3)) for r in rows] == [("United States", ["US"], .6), ("Brazil", ["BR"], .3), ("Other countries", [], .1)]


@pytest.mark.parametrize("change, says", [
    ({"rows": answer()["rows"][:2]}, "add up to 900, not to the total 1,000"),
    ({"rows": [dict(answer()["rows"][0], amount="610"), *answer()["rows"][1:]]}, "is not in its quote"),
    ({"rows": [dict(answer()["rows"][0], quote=q("United States | $601")), *answer()["rows"][1:]]}, "word for word"),
    ({"rows": [dict(answer()["rows"][1], places=["Brazil"]), answer()["rows"][0], answer()["rows"][2]]}, "are not ISO codes"),
    ({"rows": [dict(answer()["rows"][1], places=None), answer()["rows"][0], answer()["rows"][2]]}, "is not a list"),
    ({"total": None}, "total is missing"), ({"total": {"amount": "1,001", "quote": q("Total net sales | $1,000 | 920")}}, "the total"),
    ({"stands_for": "buyers"}, "stands_for"), ({"stands_for_quote": None}, "stands_for_quote"), ({"earns_by": "exports"}, "earns_by"),
    ({"scale": None}, "scale"), ({"customers_in_words": words(quote="All our clients are American.")}, "customers_in_words"),
    ({"customers_in_words": words(main=())}, "customers_in_words"), ({"customers_in_words": words(main=["Europe"])}, "not ISO codes"),
    ({"customers_in_words": words(percent="12")}, "is not in its quote")])
def test_an_answer_the_filing_does_not_carry_is_sent_back_with_the_reason(change, says):
    a, problem = C.check(answer(**change), TEXTS, KNOWN)
    assert a is None and says in problem


def test_a_main_market_with_a_printed_part_of_the_sales_is_not_all_of_them():
    texts = dict(TEXTS, G2="Revenue from the United States was 49.7% of our sales.")
    say = lambda **k: answer(rows=[], total=None, customers_in_words=words(quote=texts["G2"], **k))                   # noqa: E731
    assert "prints 49.7%" in C.check(say(), texts, KNOWN)[1]
    a, problem = C.check(say(percent="50.3"), texts, KNOWN)
    assert problem is None and [(r["places"], round(r["share"], 3)) for r in C.counted(a)[1]] == [(["US"], .497), ([], .503)]


def test_the_largest_markets_alone_are_no_split_and_what_the_filing_says_in_words_counts():
    a, problem = C.check(answer(rows=answer()["rows"][:1], total=None, customers_in_words=words()), TEXTS, KNOWN)
    assert problem is None and a["rows"] == [] and C.counted(a) == ("customers_in_words", [{"place": "main market, in words", "places": ["US"], "share": 1.0}])


def test_a_table_in_percent_needs_no_quoted_total_and_brackets_are_a_minus():
    texts = {"G1": "United States | 70%\nBrazil | 31%\nEliminations | (1)%\n" + SAYS}
    rows = [{"place": p, "places": k, "amount": a, "quote": q(t)} for p, k, a, t in (("United States", ["US"], "70%", "United States | 70%"), ("Brazil", ["BR"], "31", "Brazil | 31%"), ("Eliminations", [], "(1)%", "Eliminations | (1)%"))]
    a, problem = C.check(answer(rows=rows, total={"amount": 100, "quote": None}, scale="percent"), texts, KNOWN)
    assert problem is None and [r["place"] for r in a["rows"]] == ["United States", "Brazil"]


def test_a_filing_with_nothing_on_places_is_an_answer_too():
    a, problem = C.check(answer(rows=[], total=None, scale=None, stands_for="not_stated", stands_for_quote=None), TEXTS, KNOWN)
    assert problem is None and C.counted(a) == ("not_stated", [])


def test_a_country_printed_inside_a_wide_row_counts_by_itself_whatever_its_scale():
    texts = {"G1": "Americas | $800,000\nEMEA | 200,000\nTotal | 1,000,000\n(1) Net sales in the U.S. were $0.7 billion.\nGermany was 5% of our sales.\n" + SAYS}
    us = {"place": "U.S.", "places": ["US"], "amount": "0.7", "scale": "billions", "quote": q("Net sales in the U.S. were $0.7 billion.")}
    de = {"place": "Germany", "places": ["DE"], "amount": "5%", "scale": "percent", "quote": q("Germany was 5% of our sales.")}
    def got(us=us):
        rows = [{"place": "Americas", "places": ["North America", "Central and South America"], "amount": "800,000", "quote": q("Americas | 800,000"), "of_which": [us]},          # the table prints a dollar sign the quote lacks
                {"place": "EMEA", "places": ["Western Europe", "Africa"], "amount": "200,000", "quote": q("EMEA | $200,000"), "of_which": [de]}]
        return C.check(answer(rows=rows, total={"amount": "1,000,000", "quote": q("Total | 1,000,000")}, scale="thousands"), texts, KNOWN)
    a, problem = got()
    assert problem is None
    basis, rows = C.counted(a)
    assert [(r["place"], round(r["share"], 3)) for r in rows] == [("U.S.", .7), ("Americas, the rest", .1), ("Germany", .05), ("EMEA, the rest", .15)]
    assert country.points(rows, table())[1][1]["premium"] == pytest.approx((30 * .030 + 10 * .090) / 60)                 # Canada, Brazil and Argentina: not the United States
    big = dict(us, amount="1,000,000", scale=None, quote=q("Total | 1,000,000"))
    assert "more than the row's" in got(big)[1]
    rows = [{"place": "Americas", "places": ["North America"], "amount": "80", "quote": q("Americas | $800,000".replace("800,000", "80")), "of_which": [us]}, {"place": "EMEA", "places": ["Africa"], "amount": "20", "quote": q("EMEA | 20")}]
    a, problem = C.check(answer(rows=rows, total={"amount": 100}, scale="percent"), {"G1": texts["G1"] + "\nAmericas | 80\nEMEA | 20"}, KNOWN)
    assert problem is None and a["rows"][0]["of_which"] == []                                                                 # money inside a table of percentages: no share
    assert "scale 'tons'" in got(dict(us, scale="tons"))[1]


WORK = {"rows": [{"place": "Philippines", "places": ["PH"], "amount": 80.0}, {"place": "United States", "places": ["US"], "amount": 20.0}], "asset_rows": [], "earns_by": "work_done_elsewhere", "stands_for": "work_done"}
WORDS = {"main": ["US"], "elsewhere": ["Western Europe"], "elsewhere_percent": None, "quote": {"id": "G2", "quote": "Our clients are located in the United States."}}


def test_words_with_a_printed_percentage_are_checked_against_the_quote():
    texts = {"G1": "Substantially all sales are in the United States; international operations were approximately 8% of total revenues.", "G2": "The United States was 92% of revenue."}
    a, problem = C.check(answer(rows=[], total=None, scale=None, stands_for="not_stated", stands_for_quote=None,
                                customers_in_words=words(elsewhere=["BR", "DE"], percent="8%", quote=texts["G1"], i="G1")), texts, KNOWN)
    assert problem is None and C.counted(a) == ("customers_in_words", [{"place": "main market, in words", "places": ["US"], "share": .92}, {"place": "elsewhere, in words", "places": ["BR", "DE"], "share": .08}])
    a, problem = C.check(answer(rows=[], total=None, scale=None, stands_for="not_stated", stands_for_quote=None, customers_in_words=words(percent="8", quote=texts["G2"])), texts, KNOWN)
    assert problem is None                                              # the filing prints the other side: 92% at home


def test_work_done_abroad_counts_where_the_clients_are_and_the_place_of_work_only_at_half_weight():
    basis, rows = C.counted(dict(WORK, customers_in_words=WORDS))
    assert basis == "customers_in_words" and rows == [{"place": "main market, in words", "places": ["US"], "share": 1.0}]
    most = dict(WORDS, quote={"id": "G2", "quote": "Most of our clients are located in the United States."})
    assert [(r["places"], r["share"]) for r in C.counted(dict(WORK, customers_in_words=most))[1]] == [(["US"], .75), (["Western Europe"], .25)]                              # "most" is not all of them
    assert len(C.counted(dict(WORK, customers_in_words=dict(most, elsewhere=[])))[1]) == 1
    rows = C.counted(dict(WORK, customers_in_words=dict(WORDS, elsewhere_percent=20.0)))[1]                             # what is elsewhere counts by its printed percentage only
    assert [(r["places"], r["share"]) for r in rows] == [(["US"], .8), (["Western Europe"], .2)]
    basis, rows = C.counted(dict(WORK, customers_in_words=None))
    assert basis == "work_done" and [r["share"] for r in rows] == pytest.approx([.4, .1]) and C.WORK_WEIGHT == .5
    basis, rows = C.counted(dict(WORK, stands_for="customers", customers_in_words=WORDS))                     # its table is of customers: that is the split
    assert basis == "customers" and rows[0]["share"] == pytest.approx(.8)


def test_a_miner_counts_where_its_mines_are_and_others_by_their_sales():
    mine = {"rows": [{"place": "Germany", "places": ["DE"], "amount": 10.0}], "asset_rows": [{"place": "Argentina", "places": ["AR"], "amount": 3.0}, {"place": "Brazil", "places": ["BR"], "amount": 1.0}],
            "stands_for": "customers", "customers_in_words": None}
    basis, rows = C.counted(dict(mine, earns_by="natural_resources"))
    assert basis == "assets" and [(r["place"], r["share"]) for r in rows] == [("Argentina", .75), ("Brazil", .25)]
    assert C.counted(dict(mine, earns_by="sells_to_customers"))[1][0]["place"] == "Germany"
    assert C.counted(dict(mine, asset_rows=[], earns_by="natural_resources"))[0] == "customers"


def test_the_passages_hold_the_table_of_sales_and_its_note_and_stay_inside_the_limit():
    filler = [f"Paragraph {n} about pumps and how they are made, with no place in it." for n in range(3000)]
    wide = ["Mexico | Southern region | Brazil | Other markets | Total", "Net sales | 700 | 200 | 300 | 100 | 1,300"]
    lines = filler[:1000] + ["NOTE 5. GEOGRAPHIC INFORMATION", SAYS, *TABLE.split("\n")] + filler[1000:2000] + ["By region, based on the location of the customer:", *wide] + filler[2000:]
    lines[500] = "Sales in the Southern Region (which encompasses Argentina, Chile and Uruguay) were 16% of the total."
    lines += [f"Our customers in the United States, Brazil and Germany bought more in year {n}. " + "It was a year of change. " * 40 for n in range(120)]
    ps = C.passages(lines)
    text = "\n".join(x for _, x in ps)
    assert "Other countries | 100 | 90" in text and SAYS in text and "Net sales | 700 | 200 | 300 | 100 | 1,300" in text and "encompasses Argentina" in text and len(text) <= C.CAP + len(ps)
    assert [a for a, _ in ps] == sorted(a for a, _ in ps)


PKJ = {"ticker": "TEST", "cik": "1", "decision_time_utc": "2026-12-25T00:00:00Z", "evidence": [{"kind": "annual_section", "text": "We make pumps."}]}


@pytest.fixture
def desk(tmp_path, monkeypatch):
    """A main checkout with a table of premiums, a filing in the store, and a reader that gives the replies put in `replies`."""
    (tmp_path / "country_premium.json").write_text(json.dumps(table(f"{datetime.now().year}-01-01")), encoding="utf-8")
    monkeypatch.setattr(C, "folder", lambda: tmp_path)
    box = {"row": {"accession": "0001-26-000001", "form": "10-K", "report_date": "2025-12-31", "primary_document": "a.htm"}, "replies": [], "asked": []}
    monkeypatch.setattr(C, "annual_report", lambda pkj, get=None: (box["row"], "https://www.sec.gov/a.htm" if box["row"] else None))
    monkeypatch.setattr(C.P, "doc_lines", lambda raw: raw.split("\n"))
    def call(body, url, timeout):
        box["asked"].append(body["messages"])
        r = box["replies"].pop(0)
        return ("infra", None, "down") if r is None else ("reply", {"message": {"content": r if isinstance(r, str) else json.dumps(r)}}, None)
    monkeypatch.setattr(runner, "call", call)
    get = lambda url: ("\n".join([SAYS, *TABLE.split("\n")])).encode()  # noqa: E731
    def run():
        return C.ensure(PKJ, tmp_path / "raw", get=get, log=lambda *a: None)
    return box, run, tmp_path




def test_the_question_is_asked_once_per_annual_report(desk):
    box, run, folder = desk
    box["replies"] = [answer()]
    r = run()
    assert r["status"] == "read" and r["basis"] == "customers" and r["accession"] == "0001-26-000001" and len(box["asked"]) == 1
    assert country.of("TEST", folder)[0] == pytest.approx(.3 * .030 + .1 * country.premium([], table()["countries"], {"US", "BR"}))
    assert run() == r and len(box["asked"]) == 1                                        # the same report: nothing asked
    box["row"], box["replies"] = dict(box["row"], accession="0001-27-000001"), [answer()]
    assert run()["accession"] == "0001-27-000001" and len(box["asked"]) == 2


def test_a_refused_answer_is_asked_again_once_with_the_reason_and_then_written_as_unverified(desk):
    box, run, folder = desk
    box["replies"] = ["no json", answer()]
    assert run()["status"] == "read" and "not valid JSON" in box["asked"][1][1]["content"]
    box["row"], box["replies"] = dict(box["row"], accession="0001-27-000001"), [answer(total=None)] * 2
    r = run()                                                                           # the earlier report's answer stays, and the new one is not asked every day
    assert r["status"] == "read" and r["accession"] == "0001-26-000001" and r["newer_unverified"] == "0001-27-000001" and run() == r and len(box["asked"]) == 4
    (folder / "countries" / "TEST.json").unlink()
    box["replies"] = [answer(total=None)] * 2
    assert run()["status"] == "unverified" and country.of("TEST", folder)[1]["why"] == "unverified"
    box["replies"] = [answer()]                                                         # nothing on file but the refusal: asked again at the next valuation
    assert run()["status"] == "read" and len(box["asked"]) == 7


def test_a_call_without_a_reply_keeps_the_earlier_answer_and_fails_where_there_is_none(desk):
    box, run, _ = desk
    box["replies"] = [None]
    with pytest.raises(RuntimeError, match="countries call failed"):
        run()
    box["replies"] = [answer()]
    r = run()
    box["row"], box["replies"] = dict(box["row"], accession="0001-27-000001"), [None]
    assert run() == r


def test_a_company_without_an_annual_report_is_not_asked(desk):
    box, run, _ = desk
    box["row"] = None
    assert run()["status"] == "no_annual_report" and not box["asked"]


def test_a_forty_f_is_read_from_its_exhibits(monkeypatch):
    long = "Northern | 100\n" * 2000
    monkeypatch.setattr(C.P, "_split_documents", lambda raw, with_description: [("40-F", "a.htm", "cover", ""), ("EX-99.1", "b.htm", long, ""), ("EX-99.2", "c.htm", "short", "")])
    monkeypatch.setattr(C.P, "doc_lines", lambda t: t.split("\n"))
    monkeypatch.setattr(C.P, "EXHIBIT_MIN_CHARS", 20_000)
    out = C.report_lines({"form": "40-F"}, "x")
    assert out[0] == "Northern | 100" and "cover" not in out and "short" not in out


def test_the_record_tells_the_reader_what_the_rate_already_holds():
    assert D.country_line({}) == "" == D.country_line({"country": {"points": 0.0, "rows": []}}) == D.country_line({"country": {"points": .009, "rows": []}})
    prov = {"country": {"points": .0337, "rows": [{"place": "Mexico", "share": .47, "points": .011}, {"place": "Argentina", "share": .15, "points": .014}]}}
    s = D.country_line(prov)
    assert "0.0337 a year is the risk premium for the countries" in s and "Argentina 15%, Mexico 47%" in s
    assert "unbiased expected cash flows" in s and "belongs in the forecast" in s and "Do not add a safety margin" in s                               # the troubles stay in the forecast, the premium in the rate
    assert "countries" not in D.seen_by_read({"R0": 1.0, "country": 1})                                                                               # a change of the rate asks no forecast again


def test_the_hourly_look_tells_a_missing_and_an_old_table(tmp_path):
    now, f = datetime(2026, 12, 25, tzinfo=timezone.utc), tmp_path / "cache" / "country_premium.json"
    f.parent.mkdir()
    assert "cannot be used" in watch.country_premium(now, tmp_path)
    f.write_text(json.dumps(table("2026-07-01")), encoding="utf-8")
    assert watch.country_premium(now, tmp_path) is None
    f.write_text(json.dumps(table("2026-01-01")), encoding="utf-8")
    assert "newer edition" in watch.country_premium(now, tmp_path)
