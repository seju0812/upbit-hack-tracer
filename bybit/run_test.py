"""진짜 시험 실행. 21개 추적이 모두 끝난 뒤 판정을 한 번만 공개함.

설정에 starts가 있으면 바이비트 방식(출발 여러 건, 정답지 빼기, 절반 초과), 없으면 업비트 방식으로 판정함.

사용법 (tracer2 폴더에서):
  .venv/bin/python -I run_test.py lock                 코드와 규칙의 지문(sha256)을 lock.txt에 덧붙임
  caffeinate -i .venv/bin/python -I run_test.py real   시험. 멈췄으면 같은 명령으로 이어서 함
가짜 자료 확인은 tests/test_run.py가 이 파일을 그대로 불러서 함.
"""
import csv
import hashlib
import json
import os
import resource
import shutil
import subprocess
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import duckdb  # noqa: E402

from engine import METHODS, Config  # noqa: E402
from reduce import Reduced, count_hubs, lit, place  # noqa: E402

WEI = 10 ** 18
LOCKED = ["engine.py", "reduce.py", "run_test.py", "test_rules.md", "criteria.md", "data/answers.txt", "data/answer_raw.json",
          "prepare.py", "prepare_answers.py", "check_data.py", "data/block_times.parquet"]      # 12일치 정리 자료도 함께 잠금
MIN_FREE = 20 * 10 ** 9

REAL = dict(
    clean=str(HERE / "data/clean"), times=str(HERE / "data/block_times.parquet"),
    state=str(HERE / "data/tmp/final"), temp=str(HERE / "data/tmp/duckdb"), out=str(HERE / "results/final"),
    days=12, rows=15236111, memory="4GB", threads=4,
    # 출발 지갑과 받은 돈. inserted는 거래 표에 금액이 없어 그 거래 자리에 끼워 넣는 입금. branches는 있어야 할 갈래 수
    starts=[dict(address="0x47666fab8bd0ac7003bce3f5c3585383f09486e2", sender="0x1db92e2eebc8e0c075a02bea49a2935bcd2dfcf4", branches=40,
                 deposits=[dict(block=21895251, index=35, value=401346768858404700000000, inserted=True)]),
            dict(address="0xdd90071d52f20e85c89802e5dc1ec0a7b6475f92", sender="0xa4b2fd68593b6f34e51cb9edb66e71c1b4ab449e", branches=9,
                 deposits=[dict(block=21895396, index=223, value=9980000000000000000000, inserted=False),
                           dict(block=21895459, index=120, value=49755000000000000000000, inserted=False),
                           dict(block=21895630, index=123, value=38313794800000000000000, inserted=False)])],
    bybit=["0x1db92e2eebc8e0c075a02bea49a2935bcd2dfcf4"], branch_eth=10000,
    hub_n=1000, max_hop=10, min_wei=WEI // 10, window=["2025-02-21", "2025-02-27"], controls=20, need_wins=19)
ANSWERS = "data/answers.txt"      # 정답지 주소. 한 줄에 하나, 소문자, 중복 없음


def eth(wei):
    """wei 정수를 ETH 글자로. 소수 계산 없이."""
    return f"{wei // WEI:,}.{wei % WEI:018d}".rstrip("0").rstrip(".")


def plain_eth(wei):
    return f"{wei // WEI}.{wei % WEI:018d}"


def write_text(path, text):
    part = path.with_name(path.name + ".part")
    part.write_text(text, encoding="utf-8")
    os.replace(part, path)


# ---------- 판정 (숫자만 받아서 계산) ----------
def judge(s, sums, branches, hack_found, control_found):
    """sums: haircut과 fifo 합계(wei), branches: [(예상 ETH, 실제 wei)], 찾은 수들.

    바이비트 방식: ref_wei 출발 금액 합계, answers_left 뺄 것을 뺀 정답지 수. branches는 [(있어야 할 갈래 수, 금액이 맞는 갈래 수)].
    """
    ref = s.get("ref_wei") or s["stolen_eth"] * WEI
    enough = 2 * hack_found > s["answers_left"] if "answers_left" in s else hack_found >= s["need_found"]
    close = {m: abs(sums[m] - ref) * 1000 <= ref for m in ("haircut", "fifo")}
    near = [got == want if "answers_left" in s else abs(got - want * WEI) <= WEI for want, got in branches]
    wins = sum(hack_found > n for n in control_found)
    one = all(close.values())
    two = all(near) and len(near) == (len(s["starts"]) if "answers_left" in s else 3) and enough
    three = len(control_found) == s["controls"] and wins >= s["need_wins"]
    return dict(enough=enough, close=close, near=near, wins=wins, one=one, two=two, three=three, final=one and two and three)


def branch_places(con, files, address, amount):
    """이 지갑이 직접 보낸 성공 거래를 받은 주소별로 더해서 amount(ETH)와 1 ETH 안인 곳 [(주소, wei)]. 정답지는 보지 않음."""
    return con.execute("""
        SELECT to_address, sum(value)::HUGEINT FROM read_parquet($f)
        WHERE success AND value > 0 AND from_address = $a AND to_address <> $a
        GROUP BY to_address HAVING abs(sum(value)::HUGEINT - $w::HUGEINT) <= $one::HUGEINT
        ORDER BY min(block_number), to_address""",
        {"f": files, "a": address, "w": str(amount * WEI), "one": str(WEI)}).fetchall()


def answers_left(con, files, answers, branch_places):
    """정답지에서 갈래로 받은 곳과, 거래 표에 보낸 쪽으로도 받은 쪽으로도 안 나오는 주소를 뺌. 실패나 0원 거래에 나와도 나온 것."""
    seen = {a for a, in con.execute("""
        SELECT DISTINCT a FROM (SELECT from_address AS a FROM read_parquet($f) UNION ALL SELECT to_address FROM read_parquet($f))
        WHERE a IN (SELECT unnest($w))""", {"f": files, "w": list(answers)}).fetchall()}
    return [a for a in answers if a in seen and a not in set(branch_places)], len(seen)


# ---------- 비교 지갑 고르기 ----------
def choose_controls(con, files, window_files, hubs_file, excluded_sql, s):
    """규칙 [다]의 1~4번. excluded_sql은 뺄 주소를 주는 SQL."""
    con.execute(f"""CREATE OR REPLACE TEMP TABLE cand AS
        SELECT row_number() OVER (ORDER BY value DESC, b, i) AS rank, a, b, i, value FROM (
            SELECT to_address AS a, block_number AS b, transaction_index AS i, value FROM read_parquet($w)
            WHERE success AND value > 0 AND from_address <> to_address
            QUALIFY row_number() OVER (PARTITION BY to_address ORDER BY value DESC, block_number, transaction_index) = 1)
        WHERE a NOT IN (SELECT a FROM read_parquet({lit(hubs_file)})) AND a NOT IN ({excluded_sql})""", {"w": window_files})
    total, top = con.execute("SELECT count(*) FROM cand").fetchone()[0], 1000
    while True:
        rows = con.execute("""
            SELECT c.rank, c.a, c.b, c.i, c.value::HUGEINT, coalesce(sum(t.value), 0)::HUGEINT
            FROM (SELECT * FROM cand WHERE rank <= $k) c LEFT JOIN (
                SELECT from_address, block_number, transaction_index, value FROM read_parquet($f)
                WHERE success AND from_address <> to_address AND from_address IN (SELECT a FROM cand WHERE rank <= $k)) t
              ON t.from_address = c.a AND (t.block_number > c.b OR (t.block_number = c.b AND t.transaction_index > c.i))
            GROUP BY ALL ORDER BY c.rank""", {"k": top, "f": files}).fetchall()
        good = [dict(address=a, block=b, index=i, value=v) for _, a, b, i, v, out in rows if 2 * out >= v][:s["controls"]]
        if len(good) == s["controls"]:
            return good
        if top >= total:
            raise RuntimeError("조건에 맞는 비교 지갑이 모자람")
        top *= 10


# ---------- 작업 하나씩 (따로 띄운 프로세스에서 실행) ----------
class Paths:
    def __init__(self, s):
        self.state, self.out = Path(s["state"]), Path(s["out"])
        self.files = [str(p) for p in sorted(Path(s["clean"]).glob("*.parquet"))]
        lo, hi = s["window"]
        self.window = [f for f in self.files if lo <= Path(f).stem <= hi]
        self.hubs = self.state / "hubs.parquet"
        self.controls = self.state / "controls.json"
        self.start = self.state / "start.json"

    def result(self, job, method):
        return self.state / "jobs" / job / method


def deposits_of(s):
    """출발 지갑이 받은 돈을 한 줄씩."""
    return [dict(address=x["address"], sender=x["sender"], **d) for x in s.get("starts", []) for d in x["deposits"]]


def extra_of(s):
    """거래 표에 없어서 끼워 넣을 입금."""
    return [(x["block"], x["index"], x["sender"], x["address"], x["value"]) for x in deposits_of(s) if x["inserted"]]


def connect(s, name):
    Path(s["temp"]).mkdir(parents=True, exist_ok=True)
    db = Path(s["state"]) / name
    db.unlink(missing_ok=True)
    return duckdb.connect(str(db), config={"memory_limit": s["memory"], "threads": s["threads"], "temp_directory": s["temp"]}), db


def job_prepare(s, p):
    """자료 확인, 출발 거래 확인, 큰 가게 세기."""
    con, db = connect(s, "prepare.duckdb")
    rows = con.execute("SELECT count(*) FROM read_parquet(?)", [p.files]).fetchone()[0]
    if len(p.files) != s["days"] or rows != s["rows"]:      # rows를 안 적어 뒀으면 여기서 멈춤
        raise RuntimeError(f"자료가 준비한 것과 다름: {len(p.files)}일, {rows}건")
    if "starts" in s:
        place(con, p.files, extra_of(s))      # 끼워 넣을 자리가 맞는지
        for x in deposits_of(s):
            n = con.execute("""SELECT count(*) FROM read_parquet(?) WHERE success AND block_number = ? AND transaction_index = ?
                               AND from_address = ? AND to_address = ? AND value = ?::DECIMAL(38,0)""",
                            [p.files, x["block"], x["index"], x["sender"], x["address"], str(x["value"])]).fetchone()[0]
            if n != (0 if x["inserted"] else 1):
                raise RuntimeError("출발 거래가 정해 둔 것과 다름")
        start = [dict(address=x["address"], block=x["block"], index=x["index"], value=x["value"]) for x in deposits_of(s)]
    else:
        found = con.execute("""
            SELECT t.block_number, t.transaction_index, t.value::HUGEINT FROM read_parquet($f) t
            JOIN read_parquet($t) b USING (block_number)
            WHERE t.success AND t.from_address = $u AND t.to_address = $a AND b.time = $w::TIMESTAMP""",
            {"f": p.files, "t": s["times"], "u": s["upbit"], "a": s["first"], "w": s["theft_time"]}).fetchall()
        if len(found) != 1:
            raise RuntimeError(f"출발 거래가 1건이 아님: {len(found)}건")
        start = [dict(address=s["first"], block=found[0][0], index=found[0][1], value=found[0][2])]
    con.execute("SET preserve_insertion_order = false")
    count_hubs(con, p.files, s["hub_n"], extra_of(s))
    con.execute(f"COPY hubs TO {lit(str(p.hubs) + '.part')} (FORMAT parquet)")
    con.close()
    db.unlink()
    write_text(p.start, json.dumps(start))
    os.replace(str(p.hubs) + ".part", p.hubs)
    return dict(note=f"자료 {rows:,}건 확인, 큰 가게 세기 끝")


def job_choose(s, p):
    con, db = connect(s, "choose.duckdb")
    own = [*s["bybit"], *(x["address"] for x in s["starts"])] if "starts" in s else [s["upbit"], s["first"]]
    con.execute("CREATE TEMP TABLE known AS SELECT unnest($a::VARCHAR[]) AS a", {"a": [*own, *s["answers"]]})
    excluded = "SELECT a FROM known"
    if "starts" not in s:       # 업비트 방식은 훔친 돈이 닿은 주소도 뺌
        nodes = [str(p.result("hack", m) / "nodes.parquet") for m in METHODS]
        excluded += f" UNION SELECT address FROM read_parquet({nodes})"
    chosen = choose_controls(con, p.files, p.window, p.hubs, excluded, s)
    con.close()
    db.unlink()
    write_text(p.controls, json.dumps(chosen))
    return dict(note="비교 지갑 고르기 끝")


def job_trace(s, p, job):
    src = json.loads(p.start.read_text())
    methods, min_wei = METHODS, s["min_wei"]
    if job != "hack":
        hacked, src = sum(x["value"] for x in src), [json.loads(p.controls.read_text())[int(job[1:])]]
        methods, min_wei = ("haircut",), min_wei * src[0]["value"] // hacked
    work = p.state / "work"
    shutil.rmtree(work, ignore_errors=True)
    red = Reduced(p.files, work, [x["address"] for x in src], [x["value"] for x in src], Config(s["hub_n"], plain_eth(min_wei), s["max_hop"]),
                  memory=s["memory"], threads=s["threads"], hubs_file=p.hubs, theft_at=[(x["block"], x["index"]) for x in src],
                  temp=s["temp"], extra=extra_of(s))
    for m in methods:
        if not (p.result(job, m) / "totals.json").exists():      # 이미 끝난 규칙은 건너뜀
            red.save(m, p.result(job, m), s["times"])
    rows = red.rows
    red.close()
    shutil.rmtree(work)
    return dict(rows=rows)


# ---------- 저장과 공개 ----------
def finish(s, p):
    """모든 결과 파일을 저장하고, 마지막에 verdict.md를 쓴 뒤 화면에 보여줌."""
    con = duckdb.connect(config={"memory_limit": s["memory"], "threads": s["threads"], "temp_directory": s["temp"]})
    out, controls = p.out, json.loads(p.controls.read_text())
    out.mkdir(parents=True, exist_ok=True)
    totals = {m: json.loads((p.result("hack", m) / "totals.json").read_text()) for m in METHODS}
    nodes = lambda job, m: f"read_parquet({lit(p.result(job, m) / 'nodes.parquet')})"
    edges = lambda job, m: f"read_parquet({lit(p.result(job, m) / 'edges.parquet')})"
    for m in METHODS:       # 저장된 두 표가 서로 맞는지
        a = con.execute(f"SELECT sum(received_wei)::HUGEINT, count(*) FROM {nodes('hack', m)}").fetchone()
        b = con.execute(f"SELECT sum(stolen_wei)::HUGEINT, count(DISTINCT to_address) FROM {edges('hack', m)}").fetchone()
        if a != b:
            raise RuntimeError("nodes와 edges의 합계가 다름")
    for name, table in (("nodes", nodes), ("edges", edges)):
        union = " UNION ALL ".join(f"SELECT '{m}' AS rule, * FROM {table('hack', m)}" for m in METHODS)
        part = out / f"{name}.parquet.part"
        con.execute(f"COPY ({union}) TO {lit(part)} (FORMAT parquet, COMPRESSION zstd)")
        os.replace(part, out / f"{name}.parquet")

    def hits(job, m):
        rows = con.execute(f"""SELECT address, received_wei::HUGEINT, strftime(first_time, '%Y-%m-%d %H:%M:%S'), hop
                               FROM {nodes(job, m)} WHERE address IN (SELECT unnest($a)) AND received_wei > 0""", {"a": s["answers"]})
        return {a: r for a, *r in rows.fetchall()}

    def table(name, head, rows):
        part = out / (name + ".part")
        with open(part, "w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerows([head, *rows])
        os.replace(part, out / name)

    found = {m: hits("hack", m) for m in METHODS}
    names = dict(held="머문 돈", hub="큰 가게 도착", hop="열 번에서 멈춤", dust="작아서 멈춘 돈", fee="수수료")
    table("sums.csv", ["rule", *(f"{k}_eth" for k in names), "total_eth", *(f"{k}_wei" for k in names), "total_wei", "note"],
          [[m, *(plain_eth(totals[m][k]) for k in names), plain_eth(sum(totals[m].values())),
            *(totals[m][k] for k in names), sum(totals[m].values()),
            "같은 돈을 여러 번 세어 불어난 값" if m == "poison" else ""] for m in METHODS])
    table("hits.csv", ["address", *(f"{m}_{c}" for m in METHODS for c in ("arrived_eth", "first_time_utc", "hop"))],
          [[a, *(x for m in METHODS for x in ([plain_eth(found[m][a][0]), *found[m][a][1:]] if a in found[m] else ["0", "", ""]))]
           for a in s["answers"]])
    if "starts" in s:       # 기준 2와 3은 뺄 것을 뺀 정답지로 셈
        places = [(k, a, v) for k, x in enumerate(s["starts"]) for a, v in branch_places(con, p.files, x["address"], s["branch_eth"])]
        left, seen = answers_left(con, p.files, s["answers"], [a for _, a, _ in places])
        s = dict(s, places=places, seen=seen, left=left)
    count = lambda h: len(h.keys() & set(s["left"])) if "starts" in s else len(h)
    control_hits = [hits(f"c{k}", "haircut") for k in range(len(controls))]
    control_found = [count(h) for h in control_hits]
    when = lambda b: con.execute("SELECT strftime(time, '%Y-%m-%d %H:%M:%S') FROM read_parquet(?) WHERE block_number = ?", [s["times"], b]).fetchone()[0]
    hack_found = count(found["haircut"])
    table("controls.csv", ["no", "address", "start_block", "start_tx_index", "start_time_utc", "start_eth", "start_wei",
                           "found_answers", "hack_found_answers", "hack_wins"],
          [[k + 1, c["address"], c["block"], c["index"], when(c["block"]), plain_eth(c["value"]), c["value"], n, hack_found, hack_found > n]
           for k, (c, n) in enumerate(zip(controls, control_found))])

    if "starts" in s:
        s = dict(s, all_found=[len(h) for h in control_hits])
        return finish_bybit(s, p, con, totals, found, table, names, hack_found, control_found)

    # 판정은 장부 금액 합계로 하고, 추적한 훔친 돈 몫은 참고로만 적음
    branches = [(want, con.execute("SELECT coalesce(sum(value), 0)::HUGEINT FROM read_parquet(?) WHERE success AND from_address = ? AND to_address = ?",
                                   [p.files, s["first"], a]).fetchone()[0]) for a, want in s["branches"]]
    part_stolen = [con.execute(f"SELECT coalesce(sum(stolen_wei), 0)::HUGEINT FROM {edges('hack', 'haircut')} WHERE from_address = ? AND to_address = ?",
                               [s["first"], a]).fetchone()[0] for a, _ in s["branches"]]
    sums = {m: sum(totals[m].values()) for m in METHODS}
    j = judge(s, sums, branches, hack_found, control_found)
    w = lambda ok: "통과" if ok else "탈락"
    lines = ["# 최종 판정", "", f"## {'합격' if j['final'] else '불합격'}", "",
             f"- 공개 시각: {datetime.now().astimezone():%Y-%m-%d %H:%M:%S %Z}", "",
             f"## 기준 1: {w(j['one'])}",
             *(f"- {m} 합계: {eth(sums[m])} ETH ({s['stolen_eth']:,} ETH와 0.1% 안: {w(j['close'][m])})" for m in ("haircut", "fifo")), "",
             f"## 기준 2: {w(j['two'])}",
             *(f"- 갈래 {k + 1} {a}: 장부 금액 합계 {eth(g)} ETH, 예상 {want:,} ETH ({w(ok)}) / 참고: 그중 haircut 훔친 돈 {eth(r)} ETH"
               for k, ((a, _), (want, g), ok, r) in enumerate(zip(s["branches"], branches, j["near"], part_stolen))),
             f"- 답안지 {len(s['answers'])}개 중 찾은 수(haircut): {hack_found}개 (필요 {s['need_found']}개, {w(hack_found >= s['need_found'])})",
             f"- 참고: poison {len(found['poison'])}개, fifo {len(found['fifo'])}개", "",
             f"## 기준 3: {w(j['three'])}",
             f"- 해킹 쪽이 더 많이 찾은 비교 지갑: {len(controls)}개 중 {j['wins']}개 (필요 {s['need_wins']}개)",
             f"- 비교 지갑이 찾은 수: {control_found}", "",
             "## 규칙별 합계 (ETH)", "| 규칙 | " + " | ".join(names.values()) + " | 합계 |", "|---" * 7 + "|",
             *(f"| {m}{' (불어난 값)' if m == 'poison' else ''} | " + " | ".join(eth(totals[m][k]) for k in names) + f" | {eth(sums[m])} |" for m in METHODS), "",
             "주소의 주인이 범인이라는 뜻이 아니다.", ""]
    text = "\n".join(lines)
    write_text(out / "verdict.md", text)
    print(text)


def reference(s, p, con, found, fit):
    """판정에 쓰지 않는 참고 숫자. 주소는 내보내지 않음."""
    left, hit, everything = set(s["left"]), found["haircut"], len(s["answers"])
    good, starts = hit.keys() & left, {x["address"] for x in s["starts"]}
    reached = con.execute("SELECT count(*) FROM read_parquet(?)", [str(p.result("hack", "haircut") / "nodes.parquet")]).fetchone()[0]
    hops = [sum(hit[a][2] == h for a in good) for h in range(s["max_hop"] + 1)]
    lost = sorted(left - good)
    direct = con.execute("""SELECT count(DISTINCT to_address) FROM read_parquet($f)
                            WHERE success AND value > 0 AND from_address <> to_address AND to_address IN (SELECT unnest($a::VARCHAR[]))""",
                         {"f": p.files, "a": lost}).fetchone()[0]
    rows = {}
    for line in (p.state / "progress.log").read_text().splitlines():      # 날짜 시각 작업 고른 거래 수 ...
        w = line.split()
        rows[w[2]] = w[5]
    rows = [int(rows[f"c{k}"]) for k in range(s["controls"])]
    return ["## 참고 (판정에 쓰지 않음)",
            f"- 금액이 맞은 갈래: {' + '.join(map(str, fit))}곳",
            f"- 정답지에서 뺀 수: {everything - len(left):,}개 (거래 표에 안 나오는 것 {everything - s['seen']:,}개, 갈래 {s['seen'] - len(left):,}개). 남은 수 {len(left):,}개, 필요한 수 {len(left) // 2 + 1:,}개",
            f"- 찾은 {len(good):,}개 중 출발 지갑: {len(good & starts)}개",
            f"- haircut에서 돈이 닿은 주소: 모두 {reached:,}개. 그중 빼기 전 정답지에 있는 것 {len(hit):,}개 ({100 * len(hit) / reached:.1f}%)",
            f"- 찾은 정답지 주소가 몇 번째 지갑인지: " + ", ".join(f"{h}번째 {n:,}개" for h, n in enumerate(hops)),
            f"- 못 찾은 정답지 {len(lost):,}개 중 이 기간에 0원보다 큰 이더를 거래 표에서 직접 받은 적이 없는 것: {len(lost) - direct:,}개",
            f"- 약한 비교 지갑(추적하려고 고른 거래가 1,000건이 안 되는 것): {sum(n < 1000 for n in rows)}개", ""]


def finish_bybit(s, p, con, totals, found, table, names, hack_found, control_found):
    """바이비트 판정. 주소 목록은 화면에 내보내지 않고 csv에만 적음."""
    ref, places, left = sum(x["value"] for x in deposits_of(s)), s["places"], s["left"]
    fit = [sum(n == k for n, _, _ in places) for k in range(len(s["starts"]))]
    sums = {m: sum(totals[m].values()) for m in METHODS}
    j = judge(dict(s, ref_wei=ref, answers_left=len(left)),
              sums, [(x["branches"], n) for x, n in zip(s["starts"], fit)], hack_found, control_found)
    table("branches.csv", ["start_no", "address", "sent_eth", "sent_wei"],
          [[k + 1, a, plain_eth(v), v] for k, a, v in places])
    overlap = {m: json.loads((p.result("hack", m) / "overlap.json").read_text()) for m in ("haircut", "fifo")}
    w = lambda ok: "통과" if ok else "불합격"
    share = f"{100 * hack_found / len(left):.1f}%" if left else "-"
    text = "\n".join(["# 최종 판정", "", f"## {'합격' if j['final'] else '불합격'}", "",
        f"- 공개 시각: {datetime.now().astimezone():%Y-%m-%d %H:%M:%S %Z}", "",
        f"## 기준 1: {w(j['one'])}",
        *(f"- {m} 합계: {eth(sums[m])} ETH (출발 합계 {eth(ref)} ETH와 0.1% 안: {w(j['close'][m])}). 두 번 세지 않으려고 뺀 겹친 돈 {eth(overlap[m])} ETH"
          for m in ("haircut", "fifo")), "",
        f"## 기준 2: {w(j['two'])}",
        *(f"- 출발 지갑 {k + 1}: 받은 합계가 {s['branch_eth']:,} ETH와 1 ETH 안인 곳 {n}곳 (딱 {x['branches']}곳이어야 함, {w(ok)})"
          for k, (x, n, ok) in enumerate(zip(s["starts"], fit, j["near"]))),
        f"- 정답지 {len(s['answers']):,}개 → 거래 표에 나오는 것 {s['seen']:,}개 → 갈래까지 뺀 것 {len(left):,}개",
        f"- 그중 찾은 수(haircut): {hack_found:,}개, {share} (절반 초과 필요, {w(j['enough'])})",
        f"- 참고: poison {len(found['poison'].keys() & set(left)):,}개, fifo {len(found['fifo'].keys() & set(left)):,}개", "",
        f"## 기준 3: {w(j['three'])}",
        f"- 해킹 쪽이 더 많이 찾은 비교 지갑: {len(control_found)}개 중 {j['wins']}개 (필요 {s['need_wins']}개)",
        f"- 비교 지갑이 찾은 수: {control_found}",
        f"- 참고, 빼기 전 정답지로 세면: 해킹 {len(found['haircut']):,}개, 비교 지갑 {s['all_found']}", "",
        "## 규칙별 합계 (ETH)", "| 규칙 | " + " | ".join(names.values()) + " | 합계 |", "|---" * 7 + "|",
        *(f"| {m}{' (불어난 값)' if m == 'poison' else ''} | " + " | ".join(eth(totals[m][k]) for k in names) + f" | {eth(sums[m])} |" for m in METHODS), "",
        *reference(s, p, con, found, fit),
        "주소의 주인이 범인이라는 뜻이 아니다.", ""])
    write_text(p.out / "verdict.md", text)
    print(text)


# ---------- 순서대로 실행 ----------
def sha(name):
    return hashlib.sha256((HERE / name).read_bytes()).hexdigest()


def locked():
    return LOCKED + [str(f.relative_to(HERE)) for f in sorted((HERE / "data/clean").glob("*.parquet"))]


def lock():
    if not (HERE / ANSWERS).exists() or not REAL["rows"]:
        raise SystemExit("거부: 정답지나 거래 수가 아직 준비되지 않음")
    path = Path(REAL["out"]) / "lock.txt"
    if path.exists():
        raise SystemExit("거부: 이미 잠갔어. 다시 잠그지 않아.")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "x") as f:
        now = f"{datetime.now().astimezone():%Y-%m-%d %H:%M:%S %Z}"
        f.writelines(f"{now}  {sha(n)}  {n}\n" for n in locked())
    print(path.read_text())


def check_lock():
    if not all((HERE / n).exists() for n in LOCKED):
        raise SystemExit("거부: 정답지나 규칙 파일이 아직 준비되지 않음")
    path = Path(REAL["out"]) / "lock.txt"
    last = dict(reversed(line.split()[-2:]) for line in path.read_text().splitlines() if line.strip()) if path.exists() else {}
    if last != {n: sha(n) for n in locked()}:
        raise SystemExit("거부: 코드나 규칙이 잠근 것과 다름")


def child(settings, job):
    """작업 하나. 화면에는 고른 거래 수, 시간, 메모리만 내보냄."""
    s = json.loads(Path(settings).read_text())
    p = Paths(s)
    try:
        note = job_prepare(s, p) if job == "prepare" else job_choose(s, p) if job == "choose" else job_trace(s, p, job)
    except BaseException as e:
        with open(p.state / "errors.log", "a") as f:
            f.write(f"{datetime.now()} {job}\n{traceback.format_exc()}\n")
        print(f"오류로 멈춤 ({job}): {type(e).__name__}: {str(e)[:300]}", flush=True)
        sys.exit(1)
    note["gb"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e9
    write_text(p.state / "last.json", json.dumps(note))


def run(s):
    p = Paths(s)
    if (p.out / "verdict.md").exists():
        raise SystemExit("거부: 이미 공개한 시험이야. 다시 돌리지 않아.")
    p.state.mkdir(parents=True, exist_ok=True)
    settings = p.state / "settings.json"
    write_text(settings, json.dumps(s))
    jobs = ["prepare", "hack", "choose", *(f"c{k}" for k in range(s["controls"]))]
    done = 0
    for job in jobs:
        traced = job not in ("prepare", "choose")
        ready = {"prepare": p.hubs, "choose": p.controls}.get(job) or p.state / f"{job}.done"
        if not ready.exists():
            free = shutil.disk_usage(p.state).free
            if free < MIN_FREE:
                raise SystemExit(f"빈 디스크가 {free / 1e9:.1f}GB라 멈춤 (20GB 필요)")
            t = time.time()
            code = subprocess.run([sys.executable, "-I", str(HERE / "run_test.py"), "child", str(settings), job]).returncode
            if code:
                raise SystemExit(f"멈춤: {job} (종료 코드 {code}). 결과는 공개하지 않음")
            info = json.loads((p.state / "last.json").read_text())
            cost = f"{(time.time() - t) / 60:.1f}분, 메모리 최대 {info['gb']:.2f}GB"
            with open(p.state / "progress.log", "a") as f:
                f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {job} 고른 거래 {info.get('rows', '-')} {cost}\n")
            if traced:
                write_text(ready, "")
                print(f"{done + 1}번째 추적 끝 (모두 {s['controls'] + 1}개)", flush=True)
            else:
                print(info["note"], flush=True)
        done += traced
    try:
        finish(s, p)
    except Exception as e:
        with open(p.state / "errors.log", "a") as f:
            f.write(traceback.format_exc())
        raise SystemExit(f"저장하다 멈춤: {type(e).__name__}. 결과는 공개하지 않음")


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else ""
    if what == "lock":
        lock()
    elif what == "real":
        check_lock()
        run(dict(REAL, answers=(HERE / ANSWERS).read_text().split()))
    elif what == "child":
        child(sys.argv[2], sys.argv[3])
    else:
        raise SystemExit(__doc__)
