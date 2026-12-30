"""run_test.py를 가짜 자료로 처음부터 끝까지 확인. 정답은 여기서 단순한 방법으로 따로 계산함."""
import csv
import json
import os
import random
import signal
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import duckdb
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import run_test
from engine import Config, Tx, find_hubs, trace

E = 10 ** 18
T0 = datetime(2019, 11, 27)
S = dict(controls=20, need_found=13, need_wins=19, stolen_eth=342000)
GOOD = [(120280, 120280 * E), (111010, 111010 * E), (111010, 111010 * E)]


def test_judge():
    ok = {"haircut": 342000 * E, "fifo": 342000 * E, "poison": 9 * 342000 * E}
    r = run_test.judge(S, ok, GOOD, 13, [12] * 19 + [13])
    assert r["final"] and r["wins"] == 19
    assert not run_test.judge(S, ok, GOOD, 13, [12] * 18 + [13] * 2)["three"]          # 같은 수는 이긴 게 아님
    assert not run_test.judge(S, ok, GOOD, 13, [0] * 19)["three"]                       # 20개가 아니면 탈락
    assert not run_test.judge(S, ok, GOOD, 12, [0] * 20)["two"]
    assert run_test.judge(S, {**ok, "fifo": 342342 * E}, GOOD, 13, [0] * 20)["one"]     # 딱 0.1%
    assert not run_test.judge(S, {**ok, "fifo": 342342 * E + 1}, GOOD, 13, [0] * 20)["one"]
    assert not run_test.judge(S, {**ok, "haircut": 341658 * E - 1}, GOOD, 13, [0] * 20)["one"]
    near = lambda d: [GOOD[0], (111010, 111010 * E + d), GOOD[2]]
    assert run_test.judge(S, ok, near(E), 13, [0] * 20)["two"]
    assert not run_test.judge(S, ok, near(-E - 1), 13, [0] * 20)["two"]


def make(folder):
    """9일짜리 가짜 장부. 해킹 흐름, 큰돈을 받는 지갑 60개, 손님 많은 가게, 잡음."""
    rng = random.Random(7)
    ans = [f"ans{i:02d}" for i in range(25)]
    people = [f"p{i}" for i in range(400)]
    rows = []          # (분, 거래)
    add = lambda m, *t: rows.append((m, Tx(*t)))
    add(246, "upbit", "first", 342000 * E, 21000 * 10 ** 9)
    add(200, "p1", "first", E, 5)
    for k, (b, v) in enumerate([("b0", 120280), ("b1", 111010), ("b2", 111010)]):
        add(1500 + k, "first", b, v * E, 0)
        for j in range(6):
            mid = f"m{k}_{j}"
            add(1600 + 10 * j + k, b, mid, 15000 * E + j, 10 ** 15)
            add(2000 + 50 * j + k, mid, rng.choice(["shop", ans[(k * 6 + j) % 18]]), 14000 * E, 10 ** 15)
            add(3000 + 50 * j + k, mid, ans[(k * 6 + j) % 18], 900 * E, 10 ** 15)
    for k in range(40):
        add(rng.randint(0, 12000), f"buyer{k}", "shop", 2 * E)
    for k in range(60):    # 비교 지갑 후보. 일부는 금액이 같고, 일부는 거의 안 내보냄
        at, v = rng.randint(0, 9000), rng.choice([5000, 5000, 7000, 9000 + k]) * E
        add(at, "rich", f"w{k}", v, 7)
        add(at + 5, "rich", f"w{k}", v // 2 if k % 5 else v, 7)
        out = [v // 2, v // 2 - 1, v, v // 3][k % 4]
        add(at + 60, f"w{k}", rng.choice(people + ["shop"] + ans[15:]), out, 0, k % 11 != 0)
        add(at - 1 if at else 0, f"w{k}", "p3", v, 3)          # 받기 전에 내보낸 것은 세지 않아야 함
        add(at + 70, f"w{k}", f"w{k}", v, 3)                   # 자기 자신에게 보낸 것도
    add(12000, "rich", "late", 99999 * E)                      # 날짜 밖
    for _ in range(5000):
        add(rng.randint(0, 12900), rng.choice(people), rng.choice(people + ans[20:22]),
            rng.choice([0, rng.randint(1, E // 5), rng.randint(E, 40 * E)]), rng.randint(0, 10 ** 15), rng.random() > 0.1)
    rows.sort(key=lambda r: r[0])
    clean = folder / "clean"
    clean.mkdir()
    table, seen = [], {}
    for m, t in rows:
        seen[m] = seen.get(m, -1) + 1
        table.append((str((T0 + timedelta(minutes=m)).date()), 1000 + m, seen[m], t.sender, t.receiver, str(t.value), str(t.fee), t.success))
    df = pd.DataFrame(table, columns=["day", "block_number", "transaction_index", "from_address", "to_address", "value", "fee", "success"])
    con = duckdb.connect()
    for day in sorted(set(df.day)):
        piece = df[df.day == day].drop(columns="day")
        con.execute(f"COPY (SELECT * REPLACE (value::DECIMAL(38,0) AS value, fee::DECIMAL(38,0) AS fee) FROM piece) TO '{clean / day}.parquet' (FORMAT parquet)")
    times = pd.DataFrame({"block_number": range(1000, 1000 + 13000), "time": [T0 + timedelta(minutes=m, seconds=41) for m in range(13000)]})
    con.execute(f"COPY times TO '{folder / 'times.parquet'}' (FORMAT parquet)")
    s = dict(run_test.REAL, clean=str(clean), times=str(folder / "times.parquet"), state=str(folder / "state"), temp=str(folder / "temp"),
             out=str(folder / "out"), days=df.day.nunique(), rows=len(df), memory="500MB", threads=1, upbit="upbit", first="first",
             theft_time="2019-11-27 04:06:41", hub_n=40, answers=ans, branches=[["b0", 120280], ["b1", 111010], ["b2", 111010]])
    return s, df, [t for _, t in rows]


def expected(s, df, txs):
    """파일도 duckdb도 쓰지 않는 단순한 계산."""
    hubs = find_hubs(txs, s["hub_n"])
    cfg = Config(s["hub_n"], "0.1", 10)
    hack = {m: trace(txs, "first", 342000 * E, m, cfg) for m in ("poison", "haircut", "fifo")}
    skip = hubs | {"upbit", "first", *s["answers"]} | {a for r in hack.values() for a in r.received}
    big = sorted((-t.value, i) for i, t in enumerate(txs)
                 if t.success and t.value and t.sender != t.receiver and "2019-11-27" <= df.day[i] <= "2019-12-03")
    chosen, seen = [], set(skip)
    for v, i in big:
        a = txs[i].receiver
        if a in seen:
            continue
        seen.add(a)
        out = sum(t.value for t in txs[i + 1:] if t.success and t.sender == a and t.receiver != a)
        if 2 * out >= -v:
            chosen.append((a, i))
        if len(chosen) == 20:
            break
    counts = []
    for a, i in chosen:
        dust = E // 10 * txs[i].value // (342000 * E)
        r = trace(txs, a, txs[i].value, "haircut", Config(s["hub_n"], f"{dust // E}.{dust % E:018d}", 10), hubs)
        counts.append(sum(x in r.received for x in s["answers"]))
    return hack, chosen, counts


def test_whole_run(tmp_path):
    s, df, txs = make(tmp_path)
    hack, chosen, counts = expected(s, df, txs)
    assert hack["haircut"].totals["hub"] > 0 and "shop" in find_hubs(txs, s["hub_n"])      # 큰 가게가 실제로 걸리는 자료인지
    settings = tmp_path / "s.json"
    settings.write_text(json.dumps(s))
    code = f"import sys, json; sys.path.insert(0, {str(Path(run_test.__file__).parent)!r}); import run_test; run_test.run(json.load(open({str(settings)!r})))"
    # 1) 중간에 강제로 끄기
    p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True, start_new_session=True)
    while not (tmp_path / "state/c4.done").exists():
        assert p.poll() is None
        time.sleep(0.05)
    os.killpg(p.pid, signal.SIGKILL)
    before = p.communicate()[0]
    kept = {f: f.stat().st_mtime_ns for f in (tmp_path / "state/jobs").glob("*/*/totals.json")}
    assert not (tmp_path / "out/verdict.md").exists() and len(kept) >= 8
    # 2) 이어서 끝까지
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stdout + done.stderr
    assert all(f.stat().st_mtime_ns == t for f, t in kept.items())        # 끝난 것은 다시 하지 않음
    hidden, shown = done.stdout.split("# 최종 판정")
    for text in (before, hidden):                                         # 공개 전에는 결과가 새지 않음
        assert not any(x in text for x in ["ans", "찾", "통과", "탈락", "합격", *(a for a, _ in chosen)]), text
    # 3) 숫자 비교
    out = tmp_path / "out"
    read = lambda n: list(csv.DictReader(open(out / n, encoding="utf-8")))
    got = read("controls.csv")
    assert [(r["address"], int(r["start_wei"])) for r in got] == [(a, txs[i].value) for a, i in chosen]
    assert [(int(r["start_block"]), int(r["start_tx_index"])) for r in got] == [(df.block_number[i], df.transaction_index[i]) for _, i in chosen]
    assert [int(r["found_answers"]) for r in got] == counts
    for r in read("sums.csv"):
        assert {k: int(r[k + "_wei"]) for k in hack[r["rule"]].totals} == hack[r["rule"]].totals
    for r in read("hits.csv"):
        for m, h in hack.items():
            v = h.received.get(r["address"], 0)
            assert r[f"{m}_arrived_eth"] == (f"{v // E}.{v % E:018d}" if v else "0")
            assert r[f"{m}_hop"] == (str(h.hops[r["address"]]) if v else "")
    q = lambda sql: duckdb.sql(sql).fetchall()
    for m, h in hack.items():
        rows = q(f"SELECT address, received_wei::HUGEINT, remaining_wei::HUGEINT, hop, is_hub FROM '{out}/nodes.parquet' WHERE rule = '{m}'")
        assert {a: (g, l, k, b) for a, g, l, k, b in rows} == {
            a: (g, h.remaining.get(a, 0), h.hops[a], a in find_hubs(txs, s["hub_n"])) for a, g in h.received.items()}
        moves = []
        trace(txs, "first", 342000 * E, m, Config(s["hub_n"], "0.1", 10), on_arrival=lambda *x: moves.append(x))
        naive = {}
        for a, b, v in moves:
            old = naive.get((a, b), (0, 0))
            naive[a, b] = (old[0] + v, old[1] + 1)
        rows = q(f"SELECT from_address, to_address, stolen_wei::HUGEINT, tx_count, first_time IS NOT NULL AND first_time <= last_time FROM '{out}/edges.parquet' WHERE rule = '{m}'")
        assert {(a, b): (v, n) for a, b, v, n, _ in rows} == naive and all(r[4] for r in rows)
    assert q(f"SELECT first_time::VARCHAR FROM '{out}/edges.parquet' WHERE rule = 'haircut' AND from_address = 'upbit'") == [("2019-11-27 04:06:41",)]
    n = sum(a in hack["haircut"].received for a in s["answers"])
    want = n >= 13 and sum(n > c for c in counts) >= 19
    assert f"찾은 수(haircut): {n}개" in shown and ("## 합격" in shown) == want
    print("\n가짜 시험: 해킹 쪽이 찾은 수", n, "비교 지갑이 찾은 수", counts, "합격" if want else "불합격")
    # 4) 공개한 뒤에는 거부
    old = (out / "verdict.md").read_bytes()
    again = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert again.returncode != 0 and "거부" in again.stderr and (out / "verdict.md").read_bytes() == old
