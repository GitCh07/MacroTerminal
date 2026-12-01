"""Run: python3 test_macro_terminal.py   (no FRED key or network needed)"""
import json
import math
import random
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from functools import partial
from http.server import ThreadingHTTPServer

import macro_terminal as mt

TODAY = date(2026, 11, 13)


def monthly(n, end=date(2026, 10, 1)):
    out, y, m = [], end.year, end.month
    for _ in range(n):
        out.append(date(y, m, 1))
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    return out[::-1]


def index_series(n, rates):
    """A price-style index growing by rates[i] percent a month."""
    vals, v = [], 100.0
    for i in range(n):
        v *= 1 + rates(i) / 100
        vals.append(v)
    return monthly(n), vals


def fake_raw(today=TODAY, seed=7):
    """Synthetic FRED responses with the right shapes. Used by the tests and to draw the page offline."""
    rng = random.Random(seed)
    obs = {}

    def put(sid, dates, vals):
        obs[sid] = [{"date": d.isoformat(), "value": "%.4f" % v} for d, v in zip(dates, vals)]

    days = [today - timedelta(days=i) for i in range(12 * 366) if (today - timedelta(days=i)).weekday() < 5][::-1]
    weeks = [today - timedelta(days=7 * i + 3) for i in range(12 * 52)][::-1]
    months, quarters = monthly(144), [d for d in monthly(144) if d.month in (1, 4, 7, 10)]
    for f in mt.FACTORS:
        dates = {"d": days, "w": weeks, "m": months, "q": quarters}[f["freq"]]
        if f["kind"] == "level":
            v, vals = rng.uniform(2, 5) / f["scale"], []
            for _ in dates:
                v += rng.gauss(0, 0.02 if f["freq"] == "d" else 0.08) / f["scale"]
                vals.append(v)
        else:
            v, vals, drift = 100000.0, [], rng.uniform(0.1, 0.3)
            for i, _ in enumerate(dates):
                v *= 1 + (drift + 0.15 * math.sin(i / 9 + seed) + rng.gauss(0, 0.1)) / 100
                vals.append(v)
        put(f["id"], dates, vals)
    for i, sid in enumerate(mt.EXTRA):
        if sid not in obs:
            put(sid, days, [3.5 + 0.15 * i + 0.3 * math.sin(j / 60) for j in range(len(days))])
    obs["CPIAUCSL"][-13]["value"] = "."  # a missing month, as October 2025 really was
    put("USREC", months, [1.0 if (d.year, d.month) in ((2020, 3), (2020, 4)) else 0.0 for d in months])
    for sid, shift in (("T10Y3M", 0.0), ("T10Y2Y", 0.3)):  # a curve that inverts and recovers
        put(sid, days, [0.6 + shift + 1.4 * math.sin(j / 400.0) + rng.gauss(0, 0.03) for j in range(len(days))])
    for n, sid in enumerate(("BAMLC0A3CA", "BAMLC0A4CBBB", "BAMLH0A1HYBB")):  # ICE spreads: three years, ordered by quality
        put(sid, days[-780:], [0.7 + 0.45 * n * (1 + n) / 2 + 0.2 * (n + 1) * math.sin(j / 90.0) + rng.gauss(0, 0.01) for j in range(780)])
    release_of = {f["id"]: {"id": 100 + n, "name": f["label"] + " release"}
                  for n, f in enumerate(mt.FACTORS) if f["freq"] != "d"}
    release_dates = {str(r["id"]): [(today + timedelta(days=3 + 2 * n)).isoformat(), "2026-01-09"]
                     for n, r in enumerate(release_of.values())}
    sp, level = [], 20.0
    for i in range((today - date(1949, 12, 1)).days + 1):
        d = date(1949, 12, 1) + timedelta(days=i)
        if d.weekday() < 5:
            level *= 1 + 0.0003 + 0.008 * math.sin(i / 37.0) / 10 + rng.gauss(0, 0.006)
            sp.append([d.isoformat(), round(level, 2)])
    fed = [dict(kind="Policy release", title="Federal Reserve issues FOMC statement", date=(today - timedelta(days=17)).isoformat(),
                link="https://www.federalreserve.gov/newsevents/pressreleases/monetary.htm"),
           dict(kind="Speech", title="A sample speech title for the offline page", date=(today - timedelta(days=4)).isoformat(),
                link="https://www.federalreserve.gov/newsevents/speech/sample.htm")]
    sectors = {sym: [[d.isoformat(), 100 + (n - 5) * 0.12 * j + rng.gauss(0, 0.2)] for j, d in enumerate(days[-63:])]
               for n, sym in enumerate(mt.SECTORS)}
    raw = dict(obs=obs, errors={}, release_of=release_of, release_dates=release_dates, sp500=sp, fed=fed, sectors=sectors,
               movers=fake_movers([d for d in days if d >= date(today.year - 1, 12, 1)], rng))
    return raw


SAMPLE_NAMES = ["NVIDIA CORP", "APPLE INC", "MICROSOFT CORP", "AMAZON COM INC", "BROADCOM INC", "META PLATFORMS INC CLASS A",
                "ALPHABET INC CLASS A", "TESLA INC", "BERKSHIRE HATHAWAY INC CLASS B", "JPMORGAN CHASE & CO"]


SAMPLE_SECTORS = ["Information Technology", "Information Technology", "Information Technology", "Consumer Discretionary",
                  "Information Technology", "Communication", "Communication", "Consumer Discretionary", "Financials", "Financials",
                  "Health Care", "Industrials", "Energy", "Consumer Staples", "Utilities", "Real Estate", "Materials"]


def wiki_page(n):
    """A cut-down copy of Wikipedia's S&P 500 list: n members, the last one Berkshire's B shares."""
    head = "<tr><th>Symbol</th><th>Security</th><th>GICS Sector</th><th>GICS Sub-Industry</th><th>Headquarters Location</th><th>Date added</th><th>CIK</th><th>Founded</th></tr>"
    rows = "".join('<tr><td><a href="https://www.nyse.com/quote/XNYS:T%03d">T%03d</a></td><td><a href="/wiki/C">Company %d Inc.</a></td><td>Industrials</td>'
                   "<td>Machinery</td><td>Somewhere</td><td>2001-01-01</td><td>%010d</td><td>1900</td></tr>\n" % (k, k, k, k) for k in range(n - 1))
    rows += "<tr><td>BRK.B</td><td>Berkshire Hathaway</td><td>Financials</td><td>Insurance</td><td>Omaha</td><td>2010-02-16</td><td>0001067983</td><td>1839</td></tr>"
    return ('<html><body><table class="wikitable"><tr><td>other table</td></tr></table>'
            '<table class="wikitable sortable" id="constituents"><tbody>%s%s</tbody></table>'
            '<table id="changes"><tr><th>Symbol</th></tr><tr><td>XXX</td></tr></table></body></html>' % (head, rows))


def fake_movers(days, rng):
    """Forty made-up S&P 500 members on the given days, the first running well ahead. Shapes only, not real prices."""
    holdings, closes = [], {}
    for n in range(40):
        symbol = ["NVDA", "AAPL", "MSFT", "AMZN", "AVGO", "META", "GOOGL", "TSLA", "BRK-B", "JPM"][n] if n < 10 else "S%02d" % n
        drift = 0.004 if n == 0 else rng.uniform(-0.002, 0.002)
        level, rows = 100.0, []
        for d in days:
            level *= 1 + drift + rng.gauss(0, 0.012)
            rows.append([d.isoformat(), round(level, 2)])
        closes[symbol] = rows
        holdings.append(dict(symbol=symbol, name=SAMPLE_NAMES[n] if n < 10 else "SAMPLE COMPANY %d" % n,
                             sector=SAMPLE_SECTORS[n % len(SAMPLE_SECTORS)], weight=round(8 / (1 + n * 0.4), 3)))
    news = {"NVDA": [dict(title="A sample headline for the offline page", link="https://example.com/sample",
                          publisher="Sample Wire", date=days[-1].isoformat())]}
    return dict(holdings=holdings, holdings_date=days[-2].isoformat(), closes=closes, news=news, live=False)


class Maths(unittest.TestCase):
    def test_pct_pace_annualises(self):
        dates, vals = index_series(40, lambda i: 0.25)
        self.assertAlmostEqual(mt.pace(dates, vals, 39, 3, "pct"), (1.0025 ** 12 - 1) * 100, places=6)
        self.assertAlmostEqual(mt.pace(dates, vals, 39, 12, "pct"), (1.0025 ** 12 - 1) * 100, places=6)

    def test_pace_uses_real_months_across_a_gap(self):
        dates, vals = index_series(40, lambda i: 0.25)
        del dates[-2], vals[-2]  # one release never published
        self.assertAlmostEqual(mt.pace(dates, vals, len(vals) - 1, 3, "pct"), (1.0025 ** 12 - 1) * 100, places=6)

    def test_diff_and_level(self):
        dates = monthly(6)
        self.assertEqual(mt.pace(dates, [0, 10, 20, 30, 40, 110], 5, 3, "diff"), 30)
        self.assertEqual(mt.pace(dates, [1, 2, 3, 4, 5, 6], 5, 3, "level"), 5)

    def test_acceleration_scores_with_sign(self):
        # Noise for nine years, then three hot months: the short pace runs ahead of the long one.
        rng = random.Random(1)
        dates, vals = index_series(120, lambda i: 0.6 if i >= 117 else 0.2 + rng.gauss(0, 0.05))
        z = mt.signal(dates, vals, "m", "pct")["z"]
        self.assertGreater(z, mt.THRESHOLD)
        self.assertEqual(mt.score(z, 1), 1)
        self.assertEqual(mt.score(z, -1), -1)
        self.assertEqual(mt.score(0.2, 1), 0)

    def test_too_little_history_is_not_scored(self):
        dates, vals = index_series(20, lambda i: 0.2)
        self.assertIsNone(mt.signal(dates, vals, "m", "pct"))

    def test_probit_matches_the_ny_fed_worked_example(self):
        self.assertAlmostEqual(mt.recession_probit(-0.5), 0.414, places=3)
        self.assertLess(mt.recession_probit(2.0), 0.05)

    def test_bias_bands(self):
        self.assertEqual([mt.bias(s) for s in (0.6, 0.2, 0.0, -0.2, -0.5)],
                         ["Very bullish", "Bullish", "Neutral", "Bearish", "Very bearish"])

    def test_market_score_applies_weights_and_skips(self):
        factors = [dict(id="A", group="growth", score=1), dict(id="B", group="inflation", score=1),
                   dict(id="C", group="inflation", score=None)]
        m = dict(weights=dict(growth=1, inflation=-2), skip=[])
        self.assertAlmostEqual(mt.market_score(m, factors)[0], (1 - 2) / 3)
        self.assertAlmostEqual(mt.market_score(dict(m, skip=["B"]), factors)[0], 1.0)

    def test_combine_and_asof(self):
        a = ([date(2026, 1, 1), date(2026, 1, 2)], [4.0, 4.5])
        b = ([date(2026, 1, 2)], [4.0])
        self.assertEqual(mt.combine(a, b), ([date(2026, 1, 2)], [0.5]))
        self.assertEqual(mt.asof(*a, date(2026, 1, 1)), 4.0)
        self.assertIsNone(mt.asof(*a, date(2025, 1, 1)))


class History(unittest.TestCase):
    def test_election_days(self):
        self.assertEqual([mt.election_day(y).day for y in (1950, 2018, 2022, 2026)], [7, 6, 8, 3])

    def test_midterm_windows_on_a_known_path(self):
        # A market that gains 0.05% every weekday: every window is up, none has a drawdown, 2026 is still running.
        dates, closes, v, d = [], [], 10.0, date(1949, 12, 1)
        while d <= TODAY:
            if d.weekday() < 5:
                v *= 1.0005
                dates.append(d)
                closes.append(v)
            d += timedelta(days=1)
        m = mt.midterm_windows(dates, closes, TODAY)
        self.assertEqual((m["stats"]["n"], m["stats"]["positive"]), (19, 19))
        self.assertEqual(m["windows"][0]["year"], 1950)
        self.assertAlmostEqual(m["windows"][-1]["ret"], (1.0005 ** 261 - 1) * 100, delta=0.2)
        self.assertEqual(m["stats"]["worst_drawdown"], 0)
        self.assertEqual(len(m["stats"]["avg_path"]), 53)
        self.assertEqual((m["current"]["year"], m["current"]["days"], len(m["current"]["path"])), (2026, 10, 2))

    def test_drawdown_is_measured_inside_the_window(self):
        dates = [date(2022, 11, 7) + timedelta(days=i) for i in range(400)]
        closes = [100.0] * 400
        closes[50:60] = [80.0] * 10  # a 20% hole after the 2022 election, then a full recovery
        w = mt.midterm_windows(dates, closes, date(2023, 12, 1))["windows"][0]
        self.assertEqual((w["ret"], w["drawdown"]), (0.0, -20.0))

    def test_recession_history_is_monthly_and_ends_on_the_latest_reading(self):
        dates = [date(2026, 9, 1) + timedelta(days=i) for i in range(70)]
        d, p = mt.recession_history(dates, [1.0] * 40 + [-0.5] * 30)
        self.assertEqual(d[:2], [date(2026, 9, 1), date(2026, 10, 1)])
        self.assertEqual(d[-1], dates[-1])
        self.assertAlmostEqual(p[0], mt.recession_probit(1.0) * 100)
        self.assertAlmostEqual(p[-1], 41.4, places=1)  # the last 21 readings are all -0.5

    def test_sector_returns(self):
        days = [(date(2026, 10, 1) + timedelta(days=i)).isoformat() for i in range(43)]
        closes = {"XLK": [[d, 100.0] for d in days[:-1]] + [[days[-1], 90.0]], "XLE": [[d, 50.0] for d in days[:-1]] + [[days[-1], 55.0]],
                  "SPY": [[d, 400.0] for d in days], "XLV": []}
        got = mt.sector_returns(closes)
        self.assertEqual([(r["label"], r["ret"]) for r in got["sectors"]], [("Energy", 10.0), ("Technology", -10.0)])
        self.assertEqual((got["market"], got["date"]), (0.0, days[-1]))
        self.assertIsNone(mt.sector_returns({"XLV": []}))

    def test_every_regime_has_leanings(self):
        self.assertEqual(set(mt.LEANINGS), {name for name, _ in mt.REGIMES.values()})

    def test_recession_ranges(self):
        d = monthly(6, date(2020, 6, 1))
        self.assertEqual(mt.recession_ranges(d, [0, 0, 1, 1, 0, 0]), [["2020-03-01", "2020-04-01"]])

    def test_views(self):
        dates, vals = index_series(40, lambda i: 0.25)
        cpi = next(f for f in mt.FACTORS if f["id"] == "CPIAUCSL")
        views = mt.views_for(cpi, dates, vals)
        self.assertEqual([v["name"] for v in views], ["y/y", "3m annualised", "level"])
        self.assertAlmostEqual(views[0]["points"][-1][1], (1.0025 ** 12 - 1) * 100, places=3)
        jobs = next(f for f in mt.FACTORS if f["id"] == "PAYEMS")
        self.assertEqual(mt.views_for(jobs, dates, vals)[0]["name"], "monthly change")

    def test_feed_keeps_only_fed_links(self):
        xml = b"""<rss><channel>
          <item><title>FOMC  statement</title><link>https://www.federalreserve.gov/a.htm</link><pubDate>Wed, 28 Oct 2026 18:00:00 GMT</pubDate></item>
          <item><title>Elsewhere</title><link>https://example.com/x</link><pubDate>Wed, 28 Oct 2026 18:00:00 GMT</pubDate></item>
          <item><title>No date</title><link>https://www.federalreserve.gov/b.htm</link></item></channel></rss>"""
        items = mt.parse_feed(xml, "Policy release")
        self.assertEqual([(i["title"], i["date"]) for i in items], [("FOMC statement", "2026-10-28"), ("No date", None)])

    def test_sp500_history_with_and_without_yfinance(self):
        class Close:
            def dropna(self):
                return self

            def items(self):
                return [(datetime(1950, 1, 3) + timedelta(days=i), 16.0 + i) for i in range(1200)]

        class Fake:
            @staticmethod
            def Ticker(symbol):
                return type("T", (), {"history": lambda self, **kw: {"Close": Close()}})()

        saved = sys.modules.get("yfinance")
        try:
            sys.modules["yfinance"] = Fake
            self.assertEqual(mt.sp500_history()[0], ["1950-01-03", 16.0])
            self.assertEqual(set(mt.sector_history()), set(mt.SECTORS))
            sys.modules["yfinance"] = None  # makes the import fail
            with self.assertRaisesRegex(RuntimeError, "pip install yfinance"):
                mt.sp500_history()
        finally:
            sys.modules.pop("yfinance", None)
            if saved:
                sys.modules["yfinance"] = saved


class Movers(unittest.TestCase):
    DAYS = [date(2026, 11, 2) + timedelta(days=i) for i in range(40) if (date(2026, 11, 2) + timedelta(days=i)).weekday() < 5]

    def market(self):
        """Three stocks whose weights are their true end-of-period caps, and the index they make up."""
        shares, paths = {"AAA": 6, "BBB": 3, "CCC": 1}, {"AAA": 0.004, "BBB": -0.002, "CCC": 0.001}
        closes = {s: [[d.isoformat(), 10 * (1 + g) ** i] for i, d in enumerate(self.DAYS)] for s, g in paths.items()}
        cap = lambda i: sum(shares[s] * closes[s][i][1] for s in shares)
        weights = [dict(symbol=s, name=s + " INC", sector="Tech", weight=shares[s] * closes[s][-1][1] / cap(-1) * 100) for s in shares]
        index = [[d.isoformat(), cap(i)] for i, d in enumerate(self.DAYS)]
        return dict(holdings=weights, closes=closes), index

    def test_contributions_add_up_to_the_index_move(self):
        data, index = self.market()
        got = mt.stock_movers(data, index)
        self.assertEqual([p["key"] for p in got["periods"]], ["day", "week", "month"])  # no close from last year: no YTD
        for p in got["periods"]:
            self.assertAlmostEqual(p["total"], p["index"], places=2)
            self.assertAlmostEqual(sum(r["contrib"] for r in p["gainers"]), p["index"], places=2)
            self.assertEqual((p["up"], p["down"], p["stocks"], p["weight"]), (2, 1, 3, 100.0))
        day, week = got["periods"][0], got["periods"][1]
        self.assertEqual((day["start"], day["end"]), (self.DAYS[-2].isoformat(), self.DAYS[-1].isoformat()))
        self.assertEqual(week["start"], self.DAYS[-6].isoformat())  # seven calendar days back, a Friday to a Friday
        self.assertEqual([r["symbol"] for r in day["gainers"]], ["AAA", "CCC", "BBB"])
        self.assertEqual([r["symbol"] for r in day["adders"]], ["AAA", "CCC"])
        self.assertEqual([r["symbol"] for r in day["takers"]], ["BBB"])
        self.assertAlmostEqual(day["gainers"][0]["ret"], 0.4, places=2)

    def test_ytd_starts_at_last_years_final_close(self):
        days = [date(2025, 12, 22) + timedelta(days=i) for i in range(60) if (date(2025, 12, 22) + timedelta(days=i)).weekday() < 5]
        shares, paths = {"AAA": 6, "BBB": 3, "CCC": 1}, {"AAA": 0.004, "BBB": -0.002, "CCC": 0.001}
        closes = {s: [[d.isoformat(), 10 * (1 + g) ** i] for i, d in enumerate(days)] for s, g in paths.items()}
        cap = lambda i: sum(shares[s] * closes[s][i][1] for s in shares)
        holdings = [dict(symbol=s, name=s, sector="Tech", weight=shares[s] * closes[s][-1][1] / cap(-1) * 100) for s in shares]
        index = [[d.isoformat(), cap(i)] for i, d in enumerate(days)]
        closes["NEW"] = [r for r in closes["AAA"] if r[0] >= "2026-01-05"]  # listed this year: no YTD for it
        holdings.append(dict(symbol="NEW", name="NEW", sector="Tech", weight=0.01))
        ytd = next(p for p in mt.stock_movers(dict(holdings=holdings, closes=closes), index)["periods"] if p["key"] == "ytd")
        self.assertEqual((ytd["start"], ytd["label"]), ("2025-12-31", "YTD"))
        i0 = [d.isoformat() for d in days].index("2025-12-31")
        self.assertAlmostEqual(ytd["index"], round((cap(-1) / cap(i0) - 1) * 100, 2), places=2)
        self.assertAlmostEqual(ytd["total"], ytd["index"], places=1)
        self.assertNotIn("NEW", [r["symbol"] for r in ytd["gainers"] + ytd["losers"]])

    def test_a_stock_missing_a_day_is_left_out(self):
        data, index = self.market()
        data["closes"]["CCC"] = data["closes"]["CCC"][:-1]  # no close on the latest day
        data["closes"]["DDD"] = data["closes"]["AAA"][-3:]  # listed three days ago, and not in the holdings
        got = mt.stock_movers(data, index)
        day, month = got["periods"][0], got["periods"][2]
        self.assertEqual({r["symbol"] for r in day["gainers"]}, {"AAA", "BBB"})
        self.assertLess(day["weight"], 100)
        self.assertNotIn("DDD", [r["symbol"] for r in month["gainers"]])

    def test_sector_points_add_up_and_meet_the_macro_read(self):
        data, index = self.market()
        data["holdings"][1]["sector"] = "Utilities"
        got = mt.stock_movers(data, index)
        for p in got["periods"]:
            self.assertAlmostEqual(sum(s["points"] for s in p["sectors"]), p["total"], places=2)
        day = got["periods"][0]
        self.assertEqual([s["sector"] for s in day["sectors"]], ["Tech", "Utilities"])  # an unknown label keeps its name
        tech_ret = next(s for s in day["sectors"] if s["sector"] == "Tech")["ret"]
        self.assertTrue(0.1 < tech_ret < 0.4)  # AAA and CCC together, weighted
        reads = {"Utilities": dict(score=0.5, bias="Very bullish"), "Tech": dict(score=0.1, bias="Neutral")}
        mt.read_movers(got, reads)
        utilities = next(s for s in day["sectors"] if s["sector"] == "Utilities")
        self.assertFalse(utilities["fit"])  # the read leaned bullish and it fell
        self.assertIsNone(next(s for s in day["sectors"] if s["sector"] == "Tech")["fit"])  # neutral: no lean to meet
        self.assertEqual((day["fit"]["with_read"], day["fit"]["against"]), (0, 1))
        self.assertAlmostEqual(day["fit"]["points_against"], utilities["points"], places=2)

    def test_sector_reads_use_the_board_scoring(self):
        s = mt.build_snapshot(fake_raw(), TODAY)
        reads = {r["sector"]: r for r in s["sector_reads"]}
        self.assertEqual(list(reads), [name for name, _, _ in mt.SECTOR_MACRO])
        spx = next(m for m in s["markets"] if m["id"] == "ndx")
        self.assertEqual(reads["Information Technology"]["score"], spx["score"])  # same weights as the Nasdaq 100, same score
        self.assertEqual(mt.sector_name(" communication "), "Communication Services")
        self.assertIsNone(mt.sector_name("Cash and/or Derivatives"))
        day = s["movers"]["periods"][0]
        self.assertIn("Communication Services", [x["sector"] for x in day["sectors"]])
        self.assertTrue(all("read" in r for r in day["gainers"]))
        self.assertEqual(day["fit"]["with_read"] + day["fit"]["against"], sum(x["fit"] is not None for x in day["sectors"]))

    def test_the_sector_chart_carries_reads_and_drivers(self):
        s = mt.build_snapshot(fake_raw(), TODAY)
        tech = next(r for r in s["sectors"]["sectors"] if r["symbol"] == "XLK")
        self.assertEqual(tech["sector"], "Information Technology")  # the fund's "Technology" label, matched
        reads = {r["sector"]: r for r in s["sector_reads"]}
        self.assertEqual(tech["read"]["score"], reads["Information Technology"]["score"])
        month = next(p for p in s["movers"]["periods"] if p["key"] == "month")
        self.assertEqual(tech["drivers"], next(x for x in month["sectors"] if x["sector"] == "Information Technology")["drivers"])
        self.assertTrue(all(len(x["drivers"]) <= 3 for x in month["sectors"]))
        self.assertTrue(all(r["sector"] for r in s["sectors"]["sectors"]))

    def test_without_the_index_the_stocks_set_the_dates(self):
        data, _ = self.market()
        day = mt.stock_movers(data)["periods"][0]
        self.assertIsNone(day["index"])
        self.assertEqual(day["end"], self.DAYS[-1].isoformat())

    def test_headline_picks_are_the_biggest_contributors(self):
        data, index = self.market()
        self.assertEqual(mt.headline_picks(mt.stock_movers(data, index)), ["AAA", "CCC", "BBB"])
        self.assertEqual(mt.headline_picks(None), [])

    def test_movers_history_reads_members_values_prices_and_headlines(self):
        page = wiki_page(410)
        days = [datetime(2026, 9, 1) + timedelta(days=i) for i in range(80)]

        class Column:
            def __init__(self, g): self.g = g
            def dropna(self): return self
            def items(self): return [(d, 100 * (1 + self.g) ** i) for i, d in enumerate(days)]

        class Frame(dict):
            pass

        asked = {"screens": 0, "quotes": 0}

        class Fake:
            @staticmethod
            def EquityQuery(op, operands):
                return (op, operands)

            @staticmethod
            def screen(query, offset=0, size=250, **kw):
                asked["screens"] += 1
                everyone = [dict(symbol="T%03d" % n, marketCap=1e9 * (500 - n)) for n in range(405)] + [dict(symbol="NOTMEMBER", marketCap=9e12)]
                return {"quotes": everyone[offset:offset + size]}

            @staticmethod
            def download(symbols, **kw):
                asked.update(kw, n=len(symbols))
                return {"Close": Frame({s: Column(0.01 if s == "T000" else 0.0) for s in symbols[:-1]})}  # the last one fails

            @staticmethod
            def Ticker(symbol):
                asked["quotes"] += 1
                return type("T", (), {"fast_info": {"marketCap": 1e9}, "news": [{"content": {"title": symbol + " news", "pubDate": "2026-11-19T10:00:00Z",
                                                            "canonicalUrl": {"url": "https://example.com/" + symbol}}}]})()

        class Reply:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self, n): return page.encode("utf-8")

        saved, opener = sys.modules.get("yfinance"), mt.urllib.request.urlopen
        try:
            sys.modules["yfinance"] = Fake
            mt.urllib.request.urlopen = lambda request, **kw: Reply()
            data = mt.movers_history()
        finally:
            mt.urllib.request.urlopen = opener
            sys.modules.pop("yfinance", None)
            if saved:
                sys.modules["yfinance"] = saved
        self.assertEqual(asked["screens"], 2)  # 405 of the 410 members over two pages, then one quote for each of the rest
        self.assertEqual((asked["n"], asked["auto_adjust"]), (410, False))
        self.assertEqual(asked["quotes"], 5 + len(data["news"]))
        self.assertEqual(len(data["closes"]), 409)
        self.assertAlmostEqual(sum(h["weight"] for h in data["holdings"]), 100, places=6)
        self.assertIn("Wikipedia", data["holdings_source"])
        self.assertEqual(list(data["news"]), ["T000"])  # only T000 moved, so it is the one pick with headlines
        self.assertEqual(mt.stock_movers(data)["periods"][0]["adders"][0]["symbol"], "T000")

    def test_constituents_page(self):
        got = mt.parse_constituents(wiki_page(420))
        self.assertEqual(len(got), 420)
        self.assertEqual(got[0], dict(symbol="T000", name="Company 0 Inc.", sector="Industrials", cik="0000000000"))
        self.assertEqual(got[-1]["symbol"], "BRK-B")  # Yahoo writes the share-class dot as a dash
        with self.assertRaises(RuntimeError):
            mt.parse_constituents("<html><p>Please try again later</p></html>")
        with self.assertRaises(RuntimeError):
            mt.parse_constituents(wiki_page(20))

    def test_share_classes_are_not_counted_twice(self):
        members = [dict(symbol="GOOGL", name="Alphabet Inc. (Class A)", sector="Communication Services", cik="1652044"),
                   dict(symbol="GOOG", name="Alphabet Inc. (Class C)", sector="Communication Services", cik="1652044"),
                   dict(symbol="NWSA", name="News Corp (Class A)", sector="Communication Services", cik="1564708"),
                   dict(symbol="NWS", name="News Corp (Class B)", sector="Communication Services", cik="1564708"),
                   dict(symbol="AAA", name="AAA", sector="Industrials", cik="1"), dict(symbol="ZZZ", name="ZZZ", sector="Industrials", cik="2")]
        caps = {"GOOGL": 400.0, "GOOG": 400.0, "NWSA": 10.0, "NWS": 5.0, "AAA": 190.0}  # Alphabet: the whole company on each; News Corp: per class
        w = {h["symbol"]: h["weight"] for h in mt.member_weights(members, caps)}
        self.assertEqual(set(w), {"GOOGL", "GOOG", "NWSA", "NWS", "AAA"})  # no value, no weight
        self.assertAlmostEqual(w["GOOGL"], 200 / 605 * 100)
        self.assertAlmostEqual(w["NWS"], 5 / 605 * 100)
        self.assertAlmostEqual(sum(w.values()), 100)

    def test_a_local_copy_reads_the_movers_from_the_hosted_copy(self):
        built = mt.build_snapshot(fake_raw(), TODAY)["movers"]

        class Reply:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self, *a): return json.dumps({"movers": built}).encode()

        opener, seen = mt.urllib.request.urlopen, []
        try:
            mt.urllib.request.urlopen = lambda request, **kw: seen.append(request.full_url) or Reply()
            got = mt.hosted_movers()
        finally:
            mt.urllib.request.urlopen = opener
        self.assertEqual(seen, [mt.HOSTED_SNAPSHOT])
        raw = fake_raw()
        raw["movers"] = got
        s = mt.build_snapshot(raw, TODAY)
        self.assertEqual(s["movers"]["periods"][0]["gainers"], built["periods"][0]["gainers"])
        self.assertEqual(s["movers"]["periods"][0]["fit"], built["periods"][0]["fit"])

    def test_headlines_in_both_layouts_and_only_https(self):
        new = [{"id": "1", "content": {"title": " Nvidia  rallies ", "pubDate": "2026-11-24T14:00:00Z", "provider": {"displayName": "Reuters"},
                                       "canonicalUrl": {"url": "https://example.com/a"}, "clickThroughUrl": None}},
               {"id": "2", "content": {"title": "Older story", "pubDate": "2026-11-20T09:00:00Z", "provider": {"displayName": "AP"},
                                       "canonicalUrl": None, "clickThroughUrl": {"url": "https://example.com/b"}}},
               {"id": "3", "content": {"title": "Sneaky", "pubDate": "2026-11-25T09:00:00Z", "canonicalUrl": {"url": "javascript:alert(1)"}}}]
        got = mt.parse_news(new)
        self.assertEqual([n["title"] for n in got], ["Nvidia rallies", "Older story"])
        self.assertEqual((got[0]["publisher"], got[0]["date"], got[1]["link"]), ("Reuters", "2026-11-24", "https://example.com/b"))
        old = [{"title": "Flat layout", "link": "https://example.com/c", "publisher": "Wire", "providerPublishTime": 1795000000}]
        self.assertEqual(mt.parse_news(old)[0]["publisher"], "Wire")
        self.assertEqual(mt.parse_news(None), [])
        self.assertEqual(len(mt.parse_news(new * 3, limit=3)), 3)


class Schedule(unittest.TestCase):
    NY = mt.NEW_YORK

    def at(self, *a):
        return datetime(*a, tzinfo=self.NY)

    def test_slots_follow_the_release_times(self):
        tue = self.at(2026, 11, 17, 9, 0)
        self.assertEqual(mt.last_slot(tue), self.at(2026, 11, 17, 8, 37))
        self.assertEqual(mt.next_slot(tue), self.at(2026, 11, 17, 10, 7))
        self.assertEqual(mt.next_slot(self.at(2026, 11, 17, 18, 0)), self.at(2026, 11, 18, 8, 37))

    def test_weekends_carry_friday_evening(self):
        sat = self.at(2026, 11, 21, 12, 0)
        self.assertEqual(mt.last_slot(sat), self.at(2026, 11, 20, 17, 7))
        self.assertEqual(mt.next_slot(sat), self.at(2026, 11, 23, 8, 37))
        self.assertEqual(mt.last_slot(self.at(2026, 11, 23, 7, 0)), self.at(2026, 11, 20, 17, 7))

    @unittest.skipIf(mt.NEW_YORK is None, "no time-zone database")
    def test_times_stay_on_new_york_clock_across_daylight_saving(self):
        self.assertEqual(self.at(2026, 11, 2, 8, 37).utcoffset(), timedelta(hours=-5))
        self.assertEqual(self.at(2026, 10, 30, 8, 37).utcoffset(), timedelta(hours=-4))

    def test_workflow_runs_at_the_same_times(self):
        workflow = (mt.HERE.parent / ".github" / "workflows" / "pages.yml").read_text()
        for h, m in mt.REFRESH_AT:
            self.assertIn('cron: "%d %d * * 1-5"' % (m, h), workflow)
        self.assertEqual(workflow.count('timezone: "America/New_York"'), len(mt.REFRESH_AT))

    def test_export_writes_the_schedule_for_the_hosted_page(self):
        saved = mt.api_key, mt.fetch_all, mt.write_viz
        out = mt.HERE / "snapshot.test.json"
        try:
            mt.api_key, mt.fetch_all = (lambda: "k"), (lambda key, today: fake_raw(today))
            mt.write_viz = lambda *a: None  # replays: test_viz_frames covers them, and must not touch the real data folder
            mt.export(out)
            snap = json.loads(out.read_text())
            self.assertIn("next_refresh", snap)
            self.assertEqual(len(snap["refresh_at"]), len(mt.REFRESH_AT))
        finally:
            mt.api_key, mt.fetch_all, mt.write_viz = saved
            out.unlink(missing_ok=True)

    def test_tick_refreshes_once_then_backs_off_on_failure(self):
        calls = []
        saved = mt.get_snapshot, mt.cached_ts, mt.last_slot
        try:
            mt.last_slot = lambda now: datetime.now(self.NY) - timedelta(minutes=5)
            mt.cached_ts = lambda: time.time() - 3600  # fetched before the scheduled time: due
            mt.get_snapshot = lambda: calls.append(1) or (_ for _ in ()).throw(RuntimeError("down"))
            tried = mt.tick(0)
            self.assertEqual(len(calls), 1)
            self.assertEqual(mt.tick(tried), tried)  # a failure waits RETRY_MINUTES before trying again
            self.assertEqual(len(calls), 1)
            mt.cached_ts = lambda: time.time()  # fetched since the scheduled time: nothing to do
            self.assertEqual(mt.tick(0), 0)
            self.assertEqual(len(calls), 1)
        finally:
            mt.get_snapshot, mt.cached_ts, mt.last_slot = saved


class Snapshot(unittest.TestCase):
    def setUp(self):
        self.snap = mt.build_snapshot(fake_raw(), TODAY)

    def test_everything_is_built_and_serialisable(self):
        s = json.loads(json.dumps(self.snap))
        self.assertEqual(len(s["factors"]), len(mt.FACTORS))
        self.assertTrue(all(f["score"] in (-1, 0, 1) for f in s["factors"]))
        self.assertEqual(len(s["markets"]), len(mt.MARKETS))
        self.assertTrue(all(-1 <= m["score"] <= 1 for m in s["markets"]))
        self.assertIn(s["regime"]["name"], [r[0] for r in mt.REGIMES.values()])
        self.assertEqual(len(s["rates"]["curve"]["now"]), len(mt.CURVE))
        self.assertTrue(0 < s["recession"]["curve"]["probability"] < 1)
        self.assertTrue(s["calendar"] and s["calendar"][0]["date"] >= TODAY.isoformat())
        self.assertEqual(s["errors"], {})
        self.assertEqual(s["recessions"], [["2020-03-01", "2020-04-01"]])
        self.assertEqual(s["midterm"]["stats"]["n"], 19)
        self.assertEqual(s["midterm"]["current"]["year"], 2026)
        self.assertEqual({e["id"] for e in s["extras"]}, {e[0] for e in mt.CHART_EXTRAS})
        credit = next(e for e in s["extras"] if e["id"] == "credit")
        self.assertEqual([v["name"] for v in credit["views"]], ["Baa", "Single-A", "BBB", "BB", "Ladder"])
        self.assertEqual([line["name"] for line in credit["views"][-1]["lines"]], ["BB", "BBB", "Single-A"])
        self.assertTrue(all(v.get("points") or v.get("lines") for v in credit["views"]))
        self.assertEqual(len(s["fed"]), 2)
        self.assertEqual(len(s["regime"]["leanings"]), 3)
        self.assertEqual([m["id"] for m in s["markets"]], ["spx", "ndx", "rut", "eafe", "em", "ust", "agg", "usd", "gold"])
        self.assertEqual(len(s["sectors"]["sectors"]), len(mt.SECTORS) - 1)
        self.assertIsNotNone(s["sectors"]["market"])
        self.assertEqual([p["key"] for p in s["movers"]["periods"]], ["day", "week", "month", "ytd"])
        self.assertEqual(len(s["movers"]["periods"][0]["gainers"]), mt.MOVERS_SHOWN)
        prob = next(e for e in s["extras"] if e["id"] == "recprob")["views"][0]["points"]
        self.assertAlmostEqual(prob[-1][1], s["recession"]["curve"]["probability"] * 100, places=1)  # chart ends on the Board's figure

    def test_a_missing_credit_view_drops_alone(self):
        raw = fake_raw()
        del raw["obs"]["BAMLH0A1HYBB"]
        credit = next(e for e in mt.build_snapshot(raw, TODAY)["extras"] if e["id"] == "credit")
        self.assertEqual([v["name"] for v in credit["views"]], ["Baa", "Single-A", "BBB", "Ladder"])
        self.assertEqual([line["name"] for line in credit["views"][-1]["lines"]], ["BBB", "Single-A"])

    def test_the_optional_sources_can_be_missing(self):
        raw = fake_raw()
        del raw["sp500"], raw["fed"], raw["sectors"], raw["movers"]
        raw["errors"]["sp500"] = "needs yfinance"
        s = mt.build_snapshot(raw, TODAY)
        self.assertIsNone(s["midterm"])
        self.assertIsNone(s["sectors"])
        self.assertIsNone(s["movers"])
        self.assertEqual(s["fed"], [])
        self.assertEqual(len(s["markets"]), len(mt.MARKETS))

    def test_bad_stock_prices_cost_only_their_panel(self):
        raw = fake_raw()
        raw["movers"]["closes"]["NVDA"] = [["not a date", 1.0], ["2026-11-12", 2.0]]
        s = mt.build_snapshot(raw, TODAY)
        self.assertIsNone(s["movers"])
        self.assertIn("movers", s["errors"])
        self.assertEqual(len(s["markets"]), len(mt.MARKETS))

    def test_a_failed_series_is_reported_not_fatal(self):
        raw = fake_raw()
        del raw["obs"]["UNRATE"]
        raw["errors"]["UNRATE"] = "Bad Request"
        s = mt.build_snapshot(raw, TODAY)
        unrate = next(f for f in s["factors"] if f["id"] == "UNRATE")
        self.assertIsNone(unrate["score"])
        self.assertEqual(s["groups"]["labor"]["scored"], s["groups"]["labor"]["total"] - 1)
        self.assertEqual(s["errors"]["UNRATE"], "Bad Request")

    def test_stale_series_is_shown_but_not_scored(self):
        s = mt.build_snapshot(fake_raw(), TODAY + timedelta(days=200))
        cpi = next(f for f in s["factors"] if f["id"] == "CPIAUCSL")
        self.assertTrue(cpi["stale"])
        self.assertIsNone(cpi["score"])
        self.assertIsNotNone(cpi["value"])


class Server(unittest.TestCase):
    def get(self, path):
        try:
            with urllib.request.urlopen("http://127.0.0.1:%s%s" % (self.port, path)) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def setUp(self):
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), partial(mt.Handler, directory=str(mt.HERE / "static")))
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.saved = mt.CACHE, mt.api_key, mt.fetch_all, mt.last_slot, mt.write_viz
        mt.CACHE = mt.HERE / "cache.test.json"
        mt.write_viz = lambda *a: None  # replays: never write the real data folder from a test

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        mt.CACHE.unlink(missing_ok=True)
        mt.CACHE, mt.api_key, mt.fetch_all, mt.last_slot, mt.write_viz = self.saved

    def test_no_key_is_a_setup_answer(self):
        def no_key():
            raise mt.Setup("No FRED key found.")
        mt.api_key = no_key
        code, body = self.get("/api/snapshot")
        self.assertEqual((code, json.loads(body)["error"]), (503, "setup"))

    def test_snapshot_is_cached_and_survives_an_outage(self):
        mt.api_key = lambda: "k"
        mt.fetch_all = lambda key, today: fake_raw(today)
        code, body = self.get("/api/snapshot")
        self.assertEqual(code, 200)

        def down(key, today):
            raise RuntimeError("Could not reach FRED")
        mt.fetch_all = down
        snap = json.loads(body)
        snap["fetched_ts"] -= 3600  # an hour old, and no scheduled time since: still fresh unless a refresh is forced
        mt.CACHE.write_text(json.dumps(snap))
        mt.last_slot = lambda now: now - timedelta(hours=2)
        fresh = json.loads(self.get("/api/snapshot")[1])
        self.assertNotIn("stale_reason", fresh)
        self.assertIn("next_refresh", fresh)
        self.assertEqual(fresh["refresh_at"], ["8:37 AM", "10:07 AM", "5:07 PM"])
        mt.last_slot = lambda now: now - timedelta(minutes=30)  # a scheduled time has passed since the fetch
        self.assertEqual(json.loads(self.get("/api/snapshot")[1])["stale_reason"], "Could not reach FRED")
        self.assertEqual(json.loads(self.get("/api/snapshot?refresh=1")[1])["stale_reason"], "Could not reach FRED")

    def test_static_files_and_no_escape(self):
        self.assertEqual(self.get("/")[0], 200)
        self.assertEqual(self.get("/../macro_terminal.py")[0], 404)


if __name__ == "__main__":
    unittest.main()
