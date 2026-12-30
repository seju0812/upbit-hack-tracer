"""진짜 시험 실행. 21개 추적이 모두 끝난 뒤 판정을 한 번만 공개함.

사용법 (tracer 폴더에서):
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
from reduce import Reduced, count_hubs, lit  # noqa: E402

WEI = 10 ** 18
LOCKED = ["engine.py", "reduce.py", "run_test.py", "test_rules.md"]
MIN_FREE = 20 * 10 ** 9

REAL = dict(
    clean=str(HERE / "data/clean"), times=str(HERE / "data/block_times.parquet"),
    state=str(HERE / "data/tmp/final"), temp=str(HERE / "data/tmp/duckdb"), out=str(HERE / "results/final"),
    days=217, rows=159153124, memory="4GB", threads=4,
    upbit="0x5e032243d507c743b061ef021e2ec7fcc6d3ab89", first="0xa09871aeadf4994ca12f5c0b6056bbd1d343c029",
    theft_time="2019-11-27 04:06:41", hub_n=1000, max_hop=10, min_wei=WEI // 10, stolen_eth=342000,
    window=["2019-11-27", "2019-12-03"], controls=20, need_found=13, need_wins=19,
    branches=[["0xc7d64e6509333a3b68f6fc09d7d19404bfdd229a", 120280], ["0x3408edca2d47ddaa783a3563d991b8ddebcd973b", 111010],
              ["0x9a207194cbed9f229694fdf5a28caab59157920d", 111010]],
    answers="""
0x31932e7fd5e7265180bb085ccf9867fddc106be3 0xd8ce1addb79b03389504b4ffd7d521c5f494681b 0x742e92d356ae3fec4b602eebc5a78bc3fec88e4e
0x2b9a95c4f3924465fdbcded0a79cbd879830a04f 0x2ecb7cf6a9a05773ed759d42e603dcb9aafffe6f 0x2bc3678d93e7c82bc37cc951b608ca5ade962e2b
0x20e3a9cf9f2d4773de24fb50b1eff25fed70acc3 0x2ec40a6a3cca5e67c650051a41a4b51f590063cc 0x2ec6bdeccbdec4657127b76b9ff74143cfe021d5
0x2bc812c70dcd634a07ce4fb9cd9ba4319fd9898d 0xaf486c8af85df8e38b48f8ae0b43550c70a018bc 0x3468ea24cacb1173a858eac4ab3be60ecbba8a34
0xb28bc69199a7abf00b9cb200356104ce1bdc4868 0x54c892fe1b7adaa4c1d35af029db4abfeaf97e0c 0xad517717012aaf8bbbbdc4c11cf9c55c03e51d08
0xa96b536eef496e21f5432fd258b6f78cf3673f74 0x69ffe5736e8c4053a48f03cbb58e9dd304db5945 0x199f6a3f4748023819649580f171a823b26af792
0x11c94a7a8fd1079cecedfd83943291134b7a2c82 0x622ac3f3e0e57c6ac06b3fc67c845dd309084861 0x0a2d85e7ae482f782c9f76cac83bde60f035efda
0xcad6050be46f2d83a38843a209efe2ed9af75825 0x6945977bd770c2ec1e7f4786b075b6129db3e493 0xa65989400e04050882d6456919d723266fe2a3a9
0xec91d81c4410cb27a8b39256cb974bca30c8b515""".split())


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
    """sums: haircut과 fifo 합계(wei), branches: [(예상 ETH, 실제 wei)], 찾은 수들."""
    ref = s["stolen_eth"] * WEI
    close = {m: abs(sums[m] - ref) * 1000 <= ref for m in ("haircut", "fifo")}
    near = [abs(got - want * WEI) <= WEI for want, got in branches]
    wins = sum(hack_found > n for n in control_found)
    one = all(close.values())
    two = all(near) and len(near) == 3 and hack_found >= s["need_found"]
    three = len(control_found) == s["controls"] and wins >= s["need_wins"]
    return dict(close=close, near=near, wins=wins, one=one, two=two, three=three, final=one and two and three)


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


def connect(s, name):
    Path(s["temp"]).mkdir(parents=True, exist_ok=True)
    db = Path(s["state"]) / name
    db.unlink(missing_ok=True)
    return duckdb.connect(str(db), config={"memory_limit": s["memory"], "threads": s["threads"], "temp_directory": s["temp"]}), db


def job_prepare(s, p):
    """자료 확인, 출발 거래 확인, 큰 가게 세기."""
    con, db = connect(s, "prepare.duckdb")
    rows = con.execute("SELECT count(*) FROM read_parquet(?)", [p.files]).fetchone()[0]
    if len(p.files) != s["days"] or rows != s["rows"]:
        raise RuntimeError(f"자료가 준비한 것과 다름: {len(p.files)}일, {rows}건")
    found = con.execute("""
        SELECT t.block_number, t.transaction_index, t.value::HUGEINT FROM read_parquet($f) t
        JOIN read_parquet($t) b USING (block_number)
        WHERE t.success AND t.from_address = $u AND t.to_address = $a AND b.time = $w::TIMESTAMP""",
        {"f": p.files, "t": s["times"], "u": s["upbit"], "a": s["first"], "w": s["theft_time"]}).fetchall()
    if len(found) != 1:
        raise RuntimeError(f"출발 거래가 1건이 아님: {len(found)}건")
    con.execute("SET preserve_insertion_order = false")
    count_hubs(con, p.files, s["hub_n"])
    con.execute(f"COPY hubs TO {lit(str(p.hubs) + '.part')} (FORMAT parquet)")
    con.close()
    db.unlink()
    b, i, v = found[0]
    write_text(p.start, json.dumps(dict(block=b, index=i, value=v)))
    os.replace(str(p.hubs) + ".part", p.hubs)
    return dict(note=f"자료 {rows:,}건 확인, 큰 가게 세기 끝")


def job_choose(s, p):
    con, db = connect(s, "choose.duckdb")
    known = ",".join("'" + a + "'" for a in [s["upbit"], s["first"], *s["answers"]])
    nodes = [str(p.result("hack", m) / "nodes.parquet") for m in METHODS]
    excluded = f"SELECT address FROM read_parquet({nodes}) UNION SELECT unnest([{known}])"
    chosen = choose_controls(con, p.files, p.window, p.hubs, excluded, s)
    con.close()
    db.unlink()
    write_text(p.controls, json.dumps(chosen))
    return dict(note="비교 지갑 고르기 끝")


def job_trace(s, p, job):
    start = json.loads(p.start.read_text())
    if job == "hack":
        methods, address, src, min_wei = METHODS, s["first"], start, s["min_wei"]
    else:
        src = json.loads(p.controls.read_text())[int(job[1:])]
        methods, address, min_wei = ("haircut",), src["address"], s["min_wei"] * src["value"] // start["value"]
    work = p.state / "work"
    shutil.rmtree(work, ignore_errors=True)
    red = Reduced(p.files, work, address, src["value"], Config(s["hub_n"], plain_eth(min_wei), s["max_hop"]),
                  memory=s["memory"], threads=s["threads"], hubs_file=p.hubs, theft_at=(src["block"], src["index"]), temp=s["temp"])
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
    control_found = [len(hits(f"c{k}", "haircut")) for k in range(len(controls))]
    when = lambda b: con.execute("SELECT strftime(time, '%Y-%m-%d %H:%M:%S') FROM read_parquet(?) WHERE block_number = ?", [s["times"], b]).fetchone()[0]
    hack_found = len(found["haircut"])
    table("controls.csv", ["no", "address", "start_block", "start_tx_index", "start_time_utc", "start_eth", "start_wei",
                           "found_answers", "hack_found_answers", "hack_wins"],
          [[k + 1, c["address"], c["block"], c["index"], when(c["block"]), plain_eth(c["value"]), c["value"], n, hack_found, hack_found > n]
           for k, (c, n) in enumerate(zip(controls, control_found))])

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


# ---------- 순서대로 실행 ----------
def sha(name):
    return hashlib.sha256((HERE / name).read_bytes()).hexdigest()


def lock():
    path = Path(REAL["out"]) / "lock.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as f:
        now = f"{datetime.now().astimezone():%Y-%m-%d %H:%M:%S %Z}"
        f.writelines(f"{now}  {sha(n)}  {n}\n" for n in LOCKED)
    print(path.read_text())


def check_lock():
    path = Path(REAL["out"]) / "lock.txt"
    last = dict(reversed(line.split()[-2:]) for line in path.read_text().splitlines() if line.strip()) if path.exists() else {}
    if last != {n: sha(n) for n in LOCKED}:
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
                print(f"{s['controls'] + 1}개 중 {done + 1}개 끝남 | 고른 거래 {info['rows']:,}건 | {cost}", flush=True)
            else:
                print(f"{info['note']} | {cost}", flush=True)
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
        run(REAL)
    elif what == "child":
        child(sys.argv[2], sys.argv[3])
    else:
        raise SystemExit(__doc__)
