"""화면용 자료가 끝난 시험 결과와 같은지 확인. 추적 코드는 쓰지 않음."""
import csv
import json
import re
from decimal import Decimal
from pathlib import Path

import duckdb
import pytest
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
FINAL, DASH = ROOT / "results/final", ROOT / "dashboard_data"
E = 10 ** 18
rows = lambda p: list(csv.DictReader(open(p, encoding="utf-8")))
S = json.loads((DASH / "summary.json").read_text(encoding="utf-8"))
VERDICT = (FINAL / "verdict.md").read_text(encoding="utf-8")
needs_parquet = pytest.mark.skipif(not (FINAL / "edges.parquet").exists(), reason="edges.parquet는 공개 폴더에 없음")

needs_controls = pytest.mark.skipif(not (FINAL / "controls.csv").exists(), reason="results/final/controls.csv는 비교 지갑의 전체 주소가 있어 공개 폴더에 없음")


def test_totals_same_as_final():
    for r in rows(FINAL / "sums.csv"):
        assert S["wei"][r["rule"]] == {k: r[f"{k}_wei"] for k in ("hub", "hop", "held", "dust", "fee", "total")}
    for rule in ("haircut", "fifo"):
        for k in ("hub", "hop", "held"):
            assert abs(sum(float(r[f"{k}_eth"]) for r in rows(DASH / "stages.csv") if r["rule"] == rule) - int(S["wei"][rule][k]) / E) < 1e-4


def test_found_counts():
    want = {m: sum(float(r[f"{m}_arrived_eth"]) > 0 for r in rows(FINAL / "hits.csv")) for m in ("haircut", "poison", "fifo")}
    assert S["found"] == want == dict(haircut=14, poison=22, fifo=14)
    assert "찾은 수(haircut): 14개" in VERDICT and "poison 22개, fifo 14개" in VERDICT
    a = rows(DASH / "answers.csv")
    assert [(r["address"], r["haircut_eth"], r["haircut_hop"]) for r in a] == [(r["address"], r["haircut_arrived_eth"], r["haircut_hop"]) for r in rows(FINAL / "hits.csv")]


def test_exchange_names_follow_locked_order():
    order = re.findall(r"^0x[0-9a-f]{40}$", (ROOT / "test_rules.md").read_text(encoding="utf-8"), re.M)
    a = rows(DASH / "answers.csv")
    assert [r["address"] for r in a] == order and len(order) == 25
    assert [r["exchange"] for r in a] == ["Binance"] * 12 + ["Huobi"] * 3 + ["Switchain"] + ["60cek"] + ["LATOKEN"] * 8


@needs_controls
def test_controls():
    final, dash = rows(FINAL / "controls.csv"), rows(DASH / "controls.csv")
    assert [(r["no"], r["found_answers"]) for r in final] == [(r["no"], r["found"]) for r in dash]
    assert S["wins"] == sum(r["hack_wins"] == "True" for r in final) == len(final) == S["controls"] == 20
    assert "20개 중 20개 (필요 19개)" in VERDICT and S["need_wins"] == 19 and S["need_found"] == 13
    assert sum(int(r["picked_txs"]) < 1000 for r in dash) == sum(int(r["weak"]) for r in dash) == S["weak"] == 7


@needs_parquet
def test_flows_add_up():
    """그림의 흐름 + 뺀 흐름 = edges.parquet 전체, 단계마다 큰 것부터, 모두 30개까지."""
    links, left = rows(DASH / "sankey.csv"), rows(DASH / "not_drawn.csv")
    for rule in ("haircut", "fifo"):
        eth, n = duckdb.execute("SELECT sum(stolen_wei)::DOUBLE / 1e18, count(*) FROM read_parquet(?) WHERE rule = ?", [str(FINAL / "edges.parquet"), rule]).fetchone()
        mine = [r for r in links if r["rule"] == rule and r["depth"] == "10"]
        gone = next(r for r in left if r["rule"] == rule and r["depth"] == "10")
        assert abs(sum(float(r["eth"]) for r in mine) + float(gone["back_eth"]) + float(gone["skip_eth"]) - eth) < 0.01
        assert sum(int(r["flows"]) for r in mine) < n
        for d in range(1, 11):
            now = [r for r in links if r["rule"] == rule and r["depth"] == str(d)]
            assert sum(int(r["single"]) for r in now) <= 30 and max(int(r["level"]) for r in now) == d
            for r in now:      # 묶인 흐름 하나하나의 평균은 같은 단계에서 그린 가장 작은 흐름보다 클 수 없음
                if r["single"] == "0":
                    assert float(r["eth"]) / int(r["flows"]) <= min(float(x["eth"]) for x in now if x["level"] == r["level"] and x["single"] == "1") + 1e-6


def test_small_and_private():
    files = [p for p in DASH.rglob("*") if p.is_file()]
    assert sum(p.stat().st_size for p in files) <= 5_000_000
    allowed = {S["upbit"], S["first"], *(r["address"] for r in rows(DASH / "answers.csv")),
               *json.loads((DASH / "bybit/summary.json").read_text(encoding="utf-8"))["starts"]}
    text = "".join(p.read_text(encoding="utf-8") for p in files)
    assert set(re.findall(r"0x[0-9a-f]{40}(?![0-9a-f])", text)) <= allowed      # 중간 지갑과 비교 지갑의 전체 주소는 없음


def test_app_reads_only_dashboard_data():
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    assert not re.search(r"results|parquet|duckdb|import (engine|reduce|run_test)|0x[0-9a-f]{40}", src)
    for n in ("342,000", "342000", "159,153,124", "159153124", "94,000", "14개", "13개", "20개", "22개", "24,734", "0.28", "0.001271", "174만", "27%", "68%", "27.5", "68.1", "1,375", "1,376", "0x82f4", "17곳", "447"):
        assert n not in src, n      # 숫자는 자료에서 가져옴


def text_of(app):
    return " ".join(str(x.value) for x in [*app.title, *app.header, *app.subheader, *app.markdown, *app.caption]) + " ".join(str(x.proto.body) for x in app.get("html"))


@pytest.fixture(scope="module")
def app():
    return AppTest.from_file(str(ROOT / "app.py"), default_timeout=60).run()


def test_app_shows_the_facts(app):
    assert not app.exception
    t = text_of(app)
    for x in ("342,000 ETH", "14개 찾음", "필요 13개", "20개보다 많이 찾음", "필요 19개", "판정: 합격, 다만 답안지 찾기는 1개 차이로 통과",
              "27.5%는 거래 상대가 1,000곳 이상인 큰 주소(거래소 등)에 닿았고, 68.1%는 열 번째 지갑까지 가서 추적을 멈췄다", "159,153,124건", "약 0.28 ETH만", "0xa6598940…a3a9", "0.001271 ETH",
              "7개는 고른 거래가 1,000건이 안 되는", "약 174만 ETH", "범인이라는 뜻이 아니다", "아주 적음", "24,734개", *(x["sha256"] for x in S["locks"])):
        assert x in t, x
    for x in ("약 1,375 ETH로, 따라간 돈의 약 0.4%다", "같은 돈이 두 번 더해진 부분이 있다", "Binance는 12개 중 11개를 찾았지만 Huobi는 3개 중 하나도 못 찾았고 LATOKEN은 8개 중 1개만",
              "서로 다른 17곳이지만, Binance 6개는 0x82f4…e862 한 곳에서만 약 20 ETH씩 받았고 다른 Binance 2개는 답안지에 있는 60cek에서", "약 447 ETH를 보냈으므로"):
        assert t.count(x) == 2, x      # 탭 1과 탭 5
    assert re.findall(r"약한 상대였다\.\n\d+\. (.*)", t) == ["비교 지갑은 해킹 돈이 닿은 주소를 뺀 뒤 골랐다. 그래서 답안지 주소와 덜 이어진 지갑이 뽑혀 비교가 쉬웠을 수 있다. 이 규칙은 시험 전에 정했고, 결과를 본 뒤 바꾸지 않았다."] * 2      # 약한 비교 지갑 항목 바로 다음, 탭 1과 탭 5
    for x in ("09:05 코드와 규칙을 잠금", "09:22 진짜 시험", "00:11, 00:53, 00:56, 01:27의 근거는", "밖에서 직접 확인할 수는 없다", "00:58이다",
              "01:26의 근거는 공개하지 않은", "09:05의 근거는 lock.txt에, 09:22의 근거는 verdict.md에", "60cek 1개 중 1개", "0x69ff…5945 (60cek)", "6곳"):
        assert x in t, x


def test_names_are_the_same_everywhere(app):
    t = text_of(app) + " ".join(app.radio[0].options) + " ".join(r["source_name"] + r["target_name"] for r in rows(DASH / "sankey.csv"))
    assert "큰 가게" not in t and not re.search(r"(많아|이야|했어|있어|거야)[.<]", t)
    for korean, rule in (("섞인 비율만큼", "haircut"), ("먼저 들어온 돈부터", "fifo"), ("전부 의심", "poison")):
        assert not re.search(rf"(?<!{korean}\()(?<!{korean}<wbr>\(){rule}", t), rule


def test_caution_same_as_answer_table(app):
    """"조심해서 볼 점"에 적은 수와 탭 4 표의 "보낸 곳" 칸을 화면에서 세어 비교."""
    page = text_of(app)
    column = [re.findall(r"<td class='[^']*'>(.*?)</td>", r)[-2] for r in re.findall(r"<tr>(.*?)</tr>", page) if re.search(r"<td class='a'>0x[0-9a-f]{40}</td>.*찾음", r)]
    assert len(column) == 25
    n, sender, m, relay = re.search(r"Binance (\d+)개는 (0x\S+) 한 곳에서만 .*? 다른 Binance (\d+)개는 답안지에 있는 (\S+)에서 받았다", page).groups()
    assert int(n) == column.count(sender) == 6
    assert int(m) == sum(x.endswith(f"({relay})") for x in column) == 2


@needs_parquet
def test_arrivals_same_as_final():
    """찾은 답안지에 도착한 돈과 보낸 곳을 results/final에서 따로 세어 비교."""
    hits = {r["address"]: Decimal(r["haircut_arrived_eth"]) for r in rows(FINAL / "hits.csv") if float(r["haircut_arrived_eth"]) > 0}
    got = S["arrived"]
    assert Decimal(got["total_wei"]) / E == sum(hits.values()) and len(hits) == 14
    edges = [e for e in duckdb.execute("SELECT from_address, to_address, stolen_wei::HUGEINT FROM read_parquet(?) WHERE rule = 'haircut' AND stolen_wei > 0",
                                       [str(FINAL / "edges.parquet")]).fetchall() if e[1] in hits]
    assert sum(e[2] for e in edges) == int(got["total_wei"]) and len({e[0] for e in edges}) == got["senders"] == 17
    short = lambda a: f"{a[:6]}…{a[-4:]}"
    a = rows(DASH / "answers.csv")
    who = {r["address"]: r["exchange"] for r in a}
    for r in a:
        came = [e[0] for e in edges if e[1] == r["address"]]
        want = "" if not came else f"{len(came)}곳" if len(came) > 1 else short(came[0]) + (f" ({who[came[0]]})" if came[0] in who else "")
        assert r["sent_from"] == want
    alone = {h for h in hits if sum(e[1] == h for e in edges) == 1}
    shared = [e for e in edges if short(e[0]) == got["shared"]["address"] and e[1] in alone]
    assert len({e[0] for e in shared}) == 1 and len(shared) == got["shared"]["count"] == 6 and all(round(e[2] / E) == 20 for e in shared)
    inside = [e for e in edges if e[0] in who]
    assert len(inside) == got["relay"]["count"] == 2 and {who[e[0]] for e in inside} == {"60cek"} and abs(sum(e[2] for e in inside) / E - got["relay"]["eth"]) < 1e-5
    assert {x["name"]: (x["found"], x["all"]) for x in got["by_exchange"]} == {n: (sum(who[h] == n for h in hits), list(who.values()).count(n)) for n in who.values()}


def test_app_every_choice_works(app):
    for rule in ("haircut", "fifo"):
        app.radio[0].set_value(rule)
        for d in range(1, 11):
            app.slider[0].set_value(d).run()
            assert not app.exception, (rule, d)


def test_every_drawn_wallet_sits_in_its_step():
    """그림의 모든 칸은 앞 단계에서 이어져 있어야 왼쪽부터 센 자리가 단계와 같음."""
    links = rows(DASH / "sankey.csv")
    for rule in ("haircut", "fifo"):
        for d in range(1, 11):
            place = {}
            for r in (r for r in links if r["rule"] == rule and r["depth"] == str(d)):
                assert place.setdefault(r["source"], int(r["level"])) == int(r["level"]) and (r["level"] == "0" or any(
                    x["target"] == r["source"] for x in links if x["rule"] == rule and x["depth"] == str(d)))
                assert place.setdefault(r["target"], int(r["level"]) + 1) == int(r["level"]) + 1
