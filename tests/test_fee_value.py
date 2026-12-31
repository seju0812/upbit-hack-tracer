"""싼 코인 탭 확인. 저장된 시험 결과(fee-value)와 비교하는 검사는 그 폴더가 있는 컴퓨터에서만 함. 시험은 돌리지 않음."""
import csv
import json
import re
from pathlib import Path

import pytest
from test_bybit import LINE, at_commit, body, needs_old, run, walk

ROOT = Path(__file__).resolve().parents[1]
FINAL = ROOT.parent / "fee-value/results/final"
F = json.loads((ROOT / "dashboard_data/fee_value/summary.json").read_text(encoding="utf-8"))
TAB = "다른 시험: 싼 코인"
# 공개하기로 정한 값 전부. 이 밖의 값은 summary.json에 있으면 안 됨
ALLOWED = {
    "period": ["2022-04", "2026-11"], "months": 56, "coins": [18, 73], "runs": 1, "verdict": "불합격",
    "test1": {"mean_pct": 0.86, "t": 0.84, "need_t": 2, "result": "탈락"},
    "test2": {"half_months": 28, "front_pct": 1.69, "back_pct": 0.016, "result": "통과"},
    "test3": {"after_cost_pct": -0.04, "before_cost_pct": 0.16, "result": "탈락"},
    "cheap_after_cost_pct": -0.66, "rich_after_cost_pct": -1.71, "plain_gap_pct": 1.05, "cost_pct": 0.2, "cheap_won_months": 31,
    "top_month": "2022-07", "top_month_share": "약 4분의 3", "top_month_share_before_cost_pct": 61,
    "criteria_locked": "2026-12-30 23:59", "code_first_locked": "2026-12-31 00:37:57", "code_locked": "2026-12-31 00:48:46", "published": "2026-12-31 00:48:49",
}
needs_final = pytest.mark.skipif(not (FINAL / "verdict.json").exists(), reason="fee-value의 결과는 공개 폴더에 없음")


@pytest.fixture(scope="module")
def app():
    return run(ROOT)


@pytest.fixture(scope="module")
def page(app):
    return "\n".join(body(e) for e in walk(app.tabs[6]))


@pytest.fixture(scope="module")
def section():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    return text.split(f"## {TAB}\n")[1].split("\n## ")[0]


def numbers(text):
    """링크와 라이선스 이름을 뺀 글에서 숫자만."""
    text = re.sub(r"https?://[^\s)\]]+|CC BY[A-Z-]* 4\.0|<[^>]*>", " ", text)
    return set(re.findall(r"[+-]?\d+(?:[.:-]\d+)*", text))


def test_summary_has_only_allowed_values():
    assert F == ALLOWED
    assert [p.name for p in (ROOT / "dashboard_data/fee_value").iterdir() if p.name != ".DS_Store"] == ["summary.json"]


@needs_final
def test_summary_same_as_saved_result():
    v = json.loads((FINAL / "verdict.json").read_text(encoding="utf-8"))
    m = list(csv.DictReader(open(FINAL / "months.csv", encoding="utf-8")))
    avg = lambda f: 100 * sum(map(f, m)) / len(m)
    col = lambda k: lambda r: float(r[k])
    word = lambda ok: "통과" if ok else "탈락"
    assert F["months"] == v["months"] == len(m) == 2 * F["test2"]["half_months"] and v["skipped"] == 0
    assert F["period"] == [m[0]["month"][:7], m[-1]["month"][:7]]
    assert F["coins"] == [min(int(r["n"]) for r in m), max(int(r["n"]) for r in m)]
    assert F["test1"] == {"mean_pct": round(100 * v["mean"], 2), "t": round(v["t"], 2), "need_t": 2, "result": word(v["c1"])}
    assert F["test2"] == {"half_months": 28, "front_pct": round(100 * v["front"], 2), "back_pct": round(100 * v["back"], 3), "result": word(v["c2"])}
    assert F["test3"] == {"after_cost_pct": round(100 * v["a_net"], 2), "before_cost_pct": round(avg(col("a")), 2), "result": word(v["c3"])}
    assert (F["verdict"] == "합격") == v["passed"]
    assert F["cheap_after_cost_pct"] == round(avg(lambda r: float(r["cheap_ret"]) - float(r["cheap_cost"])), 2)
    assert F["rich_after_cost_pct"] == round(avg(lambda r: float(r["rich_ret"]) - float(r["rich_cost"])), 2)
    assert F["cost_pct"] == round(avg(col("cost")), 2)
    net = {r["month"][:7]: float(r["net"]) for r in m}
    top = max(net, key=net.get)
    assert F["cheap_won_months"] == sum(x > 0 for x in net.values()) and F["top_month"] == top
    assert abs(net[top] / sum(net.values()) - 3 / 4) < 0.01
    gross = {r["month"][:7]: float(r["cheap_ret"]) - float(r["rich_ret"]) for r in m}
    assert F["top_month_share_before_cost_pct"] == round(100 * gross[top] / sum(gross.values()))
    assert F["plain_gap_pct"] == round(avg(lambda r: float(r["cheap_ret"]) - float(r["cheap_cost"]) - float(r["rich_ret"]) + float(r["rich_cost"])), 2)
    assert v["started"].startswith(F["code_locked"]) and v["published"].startswith(F["published"])
    assert (FINAL.parent / "runs.log").read_text(encoding="utf-8").count("시작") == F["runs"]
    assert F["code_locked"] in (FINAL.parents[1] / "lock.txt").read_text(encoding="utf-8")
    assert f"잠금 1: {F['code_first_locked']}" in (FINAL.parents[1] / "lock.txt").read_text(encoding="utf-8")
    assert F["criteria_locked"] in (FINAL.parents[1] / "criteria.md").read_text(encoding="utf-8")


def test_page_order(app, page):
    assert [t.label for t in app.tabs][6:] == [TAB] and app.title[0].value == "거래소 해킹 자금 추적기"
    order = ["불합격. 앱에 남는 몫에 비해 싼 코인이 더 오른다고 말할 근거가 부족했다.", "해킹 추적과는 다른 시험이다",
             "앱에 남는 수수료 몫에 비해 값이 싼 코인이, 다음 한 달에 더 많이 올랐을까?",
             "달 평균 +0.86%<br>t값 0.84 (필요 2)", "✗ 탈락", "앞 28달 +1.69%<br>뒤 28달 +0.016%", "✓ 통과", "비용을 뺀 뒤 -0.04%<br>빼기 전 +0.16%", "✗ 탈락", "운으로 보기 어려운 정도",
             "약 4분의 3이 2022년 7월 한 달", "비용을 뺀 차이로 센 값이고, 비용을 빼기 전으로 세면 약 61%다", "56달 중 31달", "거의 0이다", "남는 게 없다", "싼 쪽이 -0.66%, 비싼 쪽이 -1.71%다. 이 둘을 그냥 빼면 1.05%로, 표의 0.86%와 다르다. 표의 차이는 싼 쪽을 사고 비싼 쪽을 파는 것으로 보고, 양쪽의 거래비용을 모두 손해로 뺀 값이기 때문이다.",
             "2022년 4월부터 2026년 11월까지 56달", "18개에서 73개", "[최근 90일에 앱에 남은 몫 ÷ 시가총액]", "8일 전까지", "0.3%씩", "달 평균 0.20%", "한 번만",
             "기준을 잠금", "2026-12-30 23:59", "코드와 자료를 처음 잠금", "2026-12-31 00:37:57", "코인 명단과 그에 맞춘 코드를 고친 뒤 다시 잠금", "2026-12-31 00:48:46", "결과를 처음 봄", "2026-12-31 00:48:49",
             "나중에 고쳐질 수 있다", "망한 코인은 빠져", "운의 영향", "명단의 실수를 고쳤다", "코드는 AI가 썼다", "비슷한 논문", "증명은 아니다",
             "[Data: DefiLlama](https://defillama.com)", "CC BY-NC 4.0", "CC BY-NC-SA 4.0", "DefiLlama의 자료에는 적용되지 않는다", "비상업용", "투자 권유가 아니다"]
    at = -1
    for x in order:
        assert x in page[at + 1:], x
        at = page.index(x, at + 1)


def test_no_other_numbers(page, section):
    """화면과 README의 숫자는 공개하기로 한 값과, 방법에 적은 90일, 8일, 0.3%, 1일뿐."""
    known = {"+0.86", "0.84", "2", "28", "+1.69", "+0.016", "-0.04", "+0.16", "-0.66", "-1.71", "0.20", "56", "31", "4", "3", "18", "73",
             "2022", "2026", "7", "11", "90", "8", "0.3", "1", "0", "2026-12-30", "23:59", "2026-12-31", "00:37:57", "00:48:46", "00:48:49", "61", "1.05", "0.86"}
    assert numbers(page) <= known, numbers(page) - known
    assert numbers(section) <= known, numbers(section) - known


def test_readme(section):
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    heads = re.findall(r"^## (.*)", text, re.M)
    assert heads == ["업비트", "바이비트", TAB, "앱을 여는 방법"]
    assert "해킹 추적과 별도로, 코인 값에 대한 시험도 하나 했고 불합격이었다." in text.split("\n## ")[0]
    for x in ("**불합격**", "+0.86%, t값 0.84 (필요 2) | 탈락", "앞 28달 +1.69%, 뒤 28달 +0.016% | 통과", "-0.04% (비용을 빼기 전 +0.16%) | 탈락",
              "약 4분의 3이 2022년 7월", "싼 쪽도 -0.66%", "비싼 쪽은 -1.71%", "비용을 빼기 전으로 세면 약 61%다", "이 둘을 그냥 빼면 1.05%로, 표의 0.86%와 다르다", "양쪽의 거래비용을 모두 손해로 뺀 값", "이 폴더만으로 이 시험을 다시 할 수는 없다",
              "[Data: DefiLlama](https://defillama.com)", "DefiLlama의 자료에는 적용되지 않고", "결과와 글(앱의 탭과 README의 이 부분)만"):
        assert x in section, x
    assert not list(ROOT.glob("LICENSE*"))


@needs_old
def test_six_tabs_same_as_c9ef3bd(app, tmp_path):
    """원래 탭 6개가 c9ef3bd와 같고, "한눈에"의 안내 한 줄만 다름. 자료와 잠근 파일도 그대로임."""
    old = at_commit("c9ef3bd", tmp_path)
    before = run(old)
    assert [t.label for t in app.tabs] == [t.label for t in before.tabs] + [TAB] and len(before.tabs) == 6
    changed = []
    for a, b in zip(app.tabs, before.tabs):
        x, y = list(walk(a)), list(walk(b))
        assert len(x) == len(y) > 5 and [e.type for e in x] == [e.type for e in y]
        changed += [(a.label, body(e), body(f)) for e, f in zip(x, y) if body(e) != body(f)]
    assert changed == [("한눈에", LINE, LINE.replace("여섯 번째 탭", "마지막 탭"))]
    # 코드도 탭 이름 한 줄과 안내 한 줄, 맨 끝에 더한 것만 다름
    new = (ROOT / "app.py").read_text(encoding="utf-8").split(f"\n# ---------- {TAB}")[0].rstrip().splitlines()
    was = (old / "app.py").read_text(encoding="utf-8").rstrip().splitlines()
    assert len(new) == len(was) and sum(a != b for a, b in zip(new, was)) == 2
    for f in (p for p in old.rglob("*") if p.is_file()):
        name = f.relative_to(old)
        if str(name) not in ("app.py", "README.md") and name.parts[0] != "tests":
            assert f.read_bytes() == (ROOT / name).read_bytes(), name
