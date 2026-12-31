"""바이비트 탭 확인. 원래 결과(tracer2)와 비교하는 검사는 그 폴더가 있는 컴퓨터에서만 함. 추적은 돌리지 않음."""
import csv
import hashlib
import json
import re
import subprocess
import tarfile
from pathlib import Path

import duckdb
import pytest
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
FINAL = ROOT.parent / "tracer2/results/final"
REPO = next((p for p in (ROOT, ROOT.parent / "public") if (p / ".git").exists()), None)
E = 10 ** 18
B = json.loads((ROOT / "dashboard_data/bybit/summary.json").read_text(encoding="utf-8"))
rows = lambda p: list(csv.DictReader(open(p, encoding="utf-8")))
HOPS = [int(r["found"]) for r in rows(ROOT / "dashboard_data/bybit/hops.csv")]
needs_final = pytest.mark.skipif(not (FINAL / "verdict.md").exists(), reason="tracer2의 결과는 공개 폴더에 없음")
needs_old = pytest.mark.skipif(REPO is None, reason="비교할 git 기록이 없음")
LINE = "앞의 다섯 탭은 2019년 업비트 사건이고, 바이비트는 여섯 번째 탭에 있다."
# 공개 글에 나온 주소: 출발 지갑 두 개, 바이비트 지갑, 둘째 지갑에 보낸 주소
PUBLIC = {*B["starts"], "0x1db92e2eebc8e0c075a02bea49a2935bcd2dfcf4", "0xa4b2fd68593b6f34e51cb9edb66e71c1b4ab449e"}
ADDRESS = re.compile(r"0x[0-9a-f]{40}(?![0-9a-f])")


def walk(block):
    """탭 안의 모든 요소를 차례대로."""
    for child in block.children.values():
        if hasattr(child, "children"):
            yield from walk(child)
        else:
            yield child


def body(e):
    """화면에 보이는 글. 그림은 그림 자료 전체."""
    p = e.proto
    return next((getattr(p, k) for k in ("body", "spec") if getattr(p, k, "")), None) or re.sub(r'id: "\$\$ID-[^"]*"', "", str(p))      # 폴더마다 다른 자동 번호는 뺌


def at_commit(commit, folder):
    """그 커밋의 파일을 임시 폴더에 풀어 놓음. git 기록은 읽기만 함."""
    pack = folder / "old.tar"
    subprocess.run(["git", "-C", str(REPO), "archive", "-o", str(pack), commit], check=True)
    with tarfile.open(pack) as t:
        t.extractall(folder / "old")
    return folder / "old"


def run(folder):
    app = AppTest.from_file(str(folder / "app.py"), default_timeout=60).run()
    assert not app.exception
    return app


@pytest.fixture(scope="module")
def app():
    return run(ROOT)


@pytest.fixture(scope="module")
def page(app):
    return " ".join(body(e) for e in walk(app.tabs[5]))


@needs_old
def test_first_five_tabs_unchanged(app, tmp_path):
    """탭이 5개이던 마지막 커밋 ba9ae7e와 비교."""
    OLD = at_commit("ba9ae7e", tmp_path)
    before = run(OLD)
    assert [t.label for t in app.tabs] == [t.label for t in before.tabs] + ["두 번째 사건: 바이비트", "다른 시험: 싼 코인"] and len(before.tabs) == 5
    for a, b in zip(app.tabs, before.tabs):
        new, old = list(walk(a)), list(walk(b))
        if a.label == "한눈에":      # 맨 위에 더한 안내 한 줄
            assert body(new.pop(0)) == LINE
        assert len(new) == len(old) > 5 and [e.type for e in new] == [e.type for e in old]
        assert [body(e) for e in new] == [body(e) for e in old], a.label
    # 코드도 제목 네 줄, 탭 이름 한 줄, 안내 한 줄, 맨 끝에 더한 것만 다름
    new = (ROOT / "app.py").read_text(encoding="utf-8").split("\n# ---------- 두 번째 사건: 바이비트")[0].rstrip().splitlines()
    old = (OLD / "app.py").read_text(encoding="utf-8").rstrip().splitlines()
    new = [x for x in new if LINE not in x]
    assert len(new) == len(old) and sum(a != b for a, b in zip(new, old)) == 5
    for f in (OLD / "dashboard_data").iterdir():
        assert f.read_bytes() == (ROOT / "dashboard_data" / f.name).read_bytes()


@needs_final
def test_numbers_same_as_final():
    """만드는 코드를 쓰지 않고 표에서 따로 세어 비교."""
    verdict = (FINAL / "verdict.md").read_text(encoding="utf-8")
    haircut = next(r for r in rows(FINAL / "sums.csv") if r["rule"] == "haircut")
    assert B["wei"] == {k: haircut[f"{k}_wei"] for k in ("held", "hub", "hop", "dust", "fee", "total")}
    assert int(B["start_wei"]) - int(B["overlap_wei"]) == int(B["wei"]["total"]) == sum(int(B["wei"][k]) for k in ("held", "hub", "hop", "dust", "fee"))
    hit = {a: h for a, w, h in duckdb.execute("SELECT address, received_wei, hop FROM read_parquet(?) WHERE rule = 'haircut'", [str(FINAL / "nodes.parquet")]).fetchall()}
    answers, first = {r["address"] for r in rows(FINAL / "hits.csv")}, {r["address"] for r in rows(FINAL / "branches.csv")}
    good = (answers - first) & hit.keys()
    assert (B["answers"], B["touched"], B["touched_answers"], B["found"], B["branch_total"]) == (len(answers), len(hit), len(answers & hit.keys()), len(good), len(first))
    assert HOPS == [sum(hit[a] == n for a in good) for n in range(11)] and sum(HOPS) == B["found"] == 10961
    assert B["found_starts"] == sum(a in good for a in B["starts"]) and B["missed"] == B["left"] - B["found"] and B["need"] == B["left"] // 2 + 1
    controls = rows(FINAL / "controls.csv")
    assert B["control_found"] == [int(r["found_answers"]) for r in controls] and B["wins"] == sum(r["hack_wins"] == "True" for r in controls)
    for x in (f"뺀 것 {B['left']:,}개", f"못 찾은 정답지 {B['missed']}개", f"없는 것: {B['never_received']}개", f"안 되는 것): {B['weak']}개", f"필요한 수 {B['need']:,}개",
              f"공개 시각: {B['published']}", f"## {B['verdict']}", f"나오는 것 {B['seen']:,}개", f"(필요 {B['need_wins']}개)"):
        assert x in verdict, x
    assert B["code_locked"] in (FINAL / "lock.txt").read_text() and B["criteria_locked"] in (FINAL.parents[1] / "criteria.md").read_text(encoding="utf-8")


def test_page_shows_the_facts(page):
    order = ["업비트에서 만든 방법을 2025년 바이비트 해킹에 한 번 써 봤고, 미리 정한 기준 3개를 모두 통과했다.", "많이 겹치는 것이 추적이 정확하다는 증명은 아니다.",
             "499,394.56 이더", "길이 맞다는 뜻은 아니다", "출발한 돈은 499,395.56 이더", "약 1 이더는 겹친 돈을",
             "11,825개 중 10,961개 찾음 (92.7%)", "답안지를 어떻게 만들었는지 확인하지 못했다. 찾은 것 중 2개는 출발 지갑이라", "필요한 수는 5,913개", "49갈래의 금액도 모두 맞았다",
             "비교 지갑 20개 모두보다 많이 찾음", "모두 0개이고 12개는 거래가 1,000건이 안 되는 약한 상대라",
             "바이비트 약 96%, 업비트 27.5%", "열 번에서 멈춤은 출발 지갑에서 열 번 옮겨진 지갑에 도착해 더 따라가지 않았다는 뜻이다.",
             "두 사건은 자료 기간이 다르다. 업비트는 217일, 바이비트는 12일이다. 큰 주소인지도 그 기간의 거래 상대 수로 정했고, 바이비트의 '지갑에 머묾'은 2025년 3월 4일까지의 모습이다. "
             "그래서 두 비율의 차이가 모두 해커의 행동 차이라고 말할 수는 없다.", "큰 주소 뒤로 돈이 어디로 갔는지는 이 방법으로 알 수 없다.", "막대를 모두 더하면 10,961개", "1번째가 29개뿐인 것은 처음 나뉜 49곳을 답안지에서 미리 뺐기 때문이다.", "돈이 닿은 주소 11,172개 중", "11,010개 (98.5%)",
             "비슷한 방법으로 만들어졌다면 당연히 높게 나온다", "21개는 이 기간에", "843개는 이더를 직접 받았는데도 놓쳤다. 이유는 아직 모른다.",
             "17:48", "21:20:23", "21:21:57", "기준을 잠근 17:48의 근거는 공개하지 않은 작업 기록에 있다. 나머지 두 시각은 내 컴퓨터가 남긴 기록이다.",
             "출발이 한 곳이 아니라 두 곳이다. 둘째 지갑에는 훔친 다른 코인을 바꾼 이더가 세 번에 나뉘어 들어왔다.", "확인한 첫 갈래가 3곳에서 49곳으로 바뀌었다.",
             "해킹 돈이 닿았다는 이유로는 빼지 않았다", "멈추는 규칙과 합격선(답안지의 절반 넘게, 비교 지갑 20개 중 19개 이상)은 업비트와 같다.", "blob 수수료", "바이비트 지갑은 1개만",
             "주소의 주인이 범인이라는 뜻이 아니다", "aws-public-blockchain", "slowmist.medium.com", "docs.lazarusbounty.com", "이용 조건을 찾지 못해 싣지 않았다"]
    at = -1
    for x in order:
        assert x in page[at + 1:], x        # 정한 순서대로 나옴
        at = page.index(x, at + 1)
    assert not re.search(r"<details|expander", page)
    assert not re.search(r"[)\]]\*\*[가-힣]", page)      # 이렇게 쓰면 굵은 글씨가 안 되고 별표가 보임


def test_bars_add_up(app):
    figs = [json.loads(e.proto.spec) for e in walk(app.tabs[5]) if e.type == "plotly_chart"]
    assert len(figs) == 2 and len(figs[0]["data"]) == 8
    for y in (0, 1):
        assert abs(sum(d["x"][0] for d in figs[0]["data"] if d["y"] == [y]) - 100) < 1e-6
    assert [int(t.replace(",", "")) for t in figs[1]["data"][0]["text"]] == HOPS


def files():
    return [p for p in ROOT.rglob("*") if p.is_file() and not {".git", ".venv", "__pycache__", ".pytest_cache"} & set(p.parts)]


def test_no_addresses(page):
    everything = "".join(p.read_bytes().decode("utf-8", "ignore").lower() for p in files())
    assert set(ADDRESS.findall(page.lower())) == set(B["starts"]) and "…" not in page
    assert {a for p in files() if "bybit" in str(p.relative_to(ROOT)) for a in ADDRESS.findall(p.read_bytes().decode("utf-8", "ignore").lower())} <= PUBLIC
    if (FINAL / "hits.csv").exists():
        secret = {r["address"] for n in ("hits.csv", "controls.csv", "branches.csv") for r in rows(FINAL / n)}
        secret |= {a for a, in duckdb.execute("SELECT DISTINCT address FROM read_parquet(?)", [str(FINAL / "nodes.parquet")]).fetchall()}
        assert len(secret) > 13000
        seen = set(re.findall(r"[0-9a-f]{40}", everything)) | {a[2:] for a in ADDRESS.findall(everything)}
        assert not {a[2:] for a in secret - PUBLIC} & seen


def test_no_private_things():
    me = Path.home().name.lower()
    for p in files():
        text = p.read_bytes().decode("utf-8", "ignore").lower()
        assert me not in text and "/" + "users/" not in text, p.name
        if p.suffix != ".png":
            assert not re.search(r"[\w.+-]+@[\w-]+\.(com|net|org|kr)\b", text), p.name


def test_bybit_folder_is_what_was_locked():
    """bybit/의 코드와 규칙이 시험 전에 잠근 지문과 같고, 원본과도 한 글자까지 같음."""
    lock = {line.split()[-1]: line.split()[-2] for line in (ROOT / "bybit/lock.txt").read_text().splitlines()}
    names = {p.name for p in (ROOT / "bybit").iterdir() if p.is_file()}
    assert names == {n for n in lock if "/" not in n} | {"lock.txt", "verdict.md"} and len(names) == 10
    for n in names - {"lock.txt", "verdict.md"}:
        assert hashlib.sha256((ROOT / "bybit" / n).read_bytes()).hexdigest() == lock[n], n
    if (FINAL / "verdict.md").exists():
        assert all((ROOT / "bybit" / n).read_bytes() == (FINAL / n).read_bytes() for n in ("lock.txt", "verdict.md"))


def test_titles_and_readme(app):
    title, readme = "거래소 해킹 자금 추적기", (ROOT / "README.md").read_text(encoding="utf-8")
    assert app.title[0].value == title and readme.startswith(f"# {title}\n") and f'page_title="{title}"' in (ROOT / "app.py").read_text(encoding="utf-8")
    assert re.findall(r"^## (.*)", readme, re.M) == ["업비트", "바이비트", "다른 시험: 싼 코인", "앱을 여는 방법"]
    share = 100 * int(B["wei"]["hub"]) / int(B["wei"]["total"])
    for x in (f"{B['left']:,}개 중 {B['found']:,}개({100 * B['found'] / B['left']:.1f}%)", f"필요한 수는 {B['need']:,}개", f"돈의 {share:.1f}%가 큰 주소에", f"{B['weak']}개는 고른 거래가",
              f"{B['missed']}개 중 {B['missed'] - B['never_received']}개는", "이 폴더만으로 시험을 다시 할 수는 없다", "이용 조건을 찾지 못해 싣지 않았다", "AI(Claude)의 도움", "upbit-hack-tracer.streamlit.app"):
        assert x in readme, x
    for name in re.findall(r"!\[[^]]*\]\(([^)]+)\)", readme):
        assert (ROOT / name).exists(), name


def test_small():
    assert sum(p.stat().st_size for p in (ROOT / "dashboard_data").rglob("*") if p.is_file()) < 5_000_000
