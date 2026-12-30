"""큰 자료에서 결과를 바꾸지 않고 필요한 거래만 골라 engine.py에 조금씩 넘김.

입력은 장부 순서로 나눈 parquet 파일들(prepare.py가 만든 모양). 메모리에는 하루치 정도만 올리고 나머지는 디스크에 둠.
순서: 큰 가게 세기 -> 닿을 수 있는 주소 모으기 -> 그 주소의 거래 고르기 -> 추적
"""
import json
import shutil
from array import array
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from engine import Config, Result, eth_to_wei, trace

BATCH = 50_000
FLUSH = 1_000_000
E18 = 10 ** 18


def lit(path):
    """SQL 안에 넣을 파일 이름."""
    return "'" + str(path).replace("'", "''") + "'"


def count_hubs(con, files, n):
    """전체 거래에서 큰 가게를 정확히 세어 hubs 표로 만듦. 거래 수가 n보다 적은 주소는 상대 수도 적으므로 먼저 뺌."""
    sides = """(SELECT from_address AS a, to_address AS p FROM read_parquet($f)
                WHERE success AND value > 0 AND from_address <> to_address
                UNION ALL
                SELECT to_address, from_address FROM read_parquet($f)
                WHERE success AND value > 0 AND from_address <> to_address)"""
    con.execute(f"CREATE TEMP TABLE maybe AS SELECT a FROM {sides} GROUP BY a HAVING count(*) >= $n", {"f": files, "n": n})
    con.execute(f"""CREATE TABLE hubs AS SELECT a FROM (
                        SELECT DISTINCT a, p FROM {sides} WHERE a IN (SELECT a FROM maybe))
                    GROUP BY a HAVING count(*) >= $n""", {"f": files, "n": n})
    con.execute("DROP TABLE maybe")


class Reduced:
    """골라낸 거래. 주소는 번호로 바꿔 둠: 1~tracked는 끝까지 따라갈 주소, 그 뒤는 돈이 멈추는 주소, outside는 나머지 전부."""

    def __init__(self, files, work, start, stolen, config=Config(), memory="3GB", threads=4,
                 hubs_file=None, theft_at=None, temp=None):
        self.files, self.stolen, self.config = [str(f) for f in files], stolen, config
        self.work, self.start_address = Path(work), start
        self.selected = self.work / "selected"
        shutil.rmtree(self.selected, ignore_errors=True)
        self.selected.mkdir(parents=True)
        db = self.work / "reduce.duckdb"
        db.unlink(missing_ok=True)
        self.con = duckdb.connect(str(db), config={
            "memory_limit": memory, "threads": threads, "temp_directory": str(temp or self.work / "tmp")})
        self.memory, self.theft_at = memory, theft_at
        if hubs_file:       # 미리 세어 둔 목록
            self.con.execute("CREATE TABLE hubs AS SELECT a FROM read_parquet(?)", [str(hubs_file)])
        else:
            count_hubs(self.con, self.files, config.hub_n)
        self._reach()
        self._select()

    def close(self):
        self.con.close()

    def _reach(self):
        """훔친 돈이 닿을 수 있는 주소와 가장 적은 단계(d). 장부 순서대로 한 번 훑으므로 돈이 닿기 전의 거래는 따라가지 않음.

        engine의 단계는 "처음 도착한 길"로 정해져서 d보다 작을 수 없음. 그래서 d로 고르면 넉넉하고 빠뜨리지 않음.
        """
        con, top = self.con, self.config.max_hop
        theft = con.execute("""
            SELECT block_number, transaction_index, from_address FROM read_parquet($f)
            WHERE success AND to_address = $a AND from_address <> $a AND value = $v::DECIMAL(38,0)
            ORDER BY ALL LIMIT 1""", {"f": self.files, "a": self.start_address, "v": str(self.stolen)}).fetchone()
        if theft is None:
            raise ValueError("출발 주소가 훔친 금액을 받은 거래가 없음")
        *theft, self.source = theft
        if self.theft_at and tuple(theft) != tuple(self.theft_at):
            raise ValueError("찾은 출발 거래가 정해 둔 거래와 다름")
        con.execute("CREATE TABLE reach (a VARCHAR, d INTEGER)")
        con.execute("INSERT INTO reach VALUES (?, 0)", [self.start_address])
        start_is_hub = con.execute("SELECT count(*) FROM hubs WHERE a = ?", [self.start_address]).fetchone()[0]
        if start_is_hub or top <= 0:
            return
        for f in self.files:
            con.execute("""
                CREATE OR REPLACE TEMP TABLE edges AS
                SELECT block_number AS b, transaction_index AS i, from_address AS s, to_address AS r
                FROM read_parquet($f)
                WHERE success AND value > 0 AND value >= $m::DECIMAL(38,0) AND from_address <> to_address
                  AND (block_number > $b OR (block_number = $b AND transaction_index > $i))
                  AND from_address NOT IN (SELECT a FROM hubs)""",
                {"f": f, "m": str(eth_to_wei(self.config.min_eth)), "b": theft[0], "i": theft[1]})
            depth = dict(con.execute("""
                SELECT a, min(d) FROM reach WHERE a IN (SELECT s FROM edges UNION SELECT r FROM edges)
                GROUP BY a""").fetchall())
            new, cur = {}, con.execute("SELECT s, r FROM edges ORDER BY b, i")
            while rows := cur.fetchmany(BATCH):
                for s, r in rows:
                    d = depth.get(s, top)
                    if d < top and d + 1 < depth.get(r, top + 1):
                        depth[r] = new[r] = d + 1
            if new:
                con.register("new_rows", pd.DataFrame({"a": list(new), "d": list(new.values())}))
                con.execute("INSERT INTO reach SELECT a, d FROM new_rows")
                con.unregister("new_rows")

    def _select(self):
        """따라갈 주소가 보내거나 받은 거래를 모두(금액 0, 실패 포함) 골라 파일마다 저장."""
        con = self.con
        con.execute("""
            CREATE TABLE ids AS
            SELECT a, row_number() OVER (ORDER BY stop, a) AS id, stop, hub FROM (
                SELECT a, a IN (SELECT a FROM hubs) AS hub,
                       a <> $start AND (min(d) >= $top OR a IN (SELECT a FROM hubs)) AS stop
                FROM reach GROUP BY a)""", {"start": self.start_address, "top": self.config.max_hop})
        self.reached, last = con.execute("SELECT count(*), count(*) FILTER (NOT stop) FROM ids").fetchone()
        self.tracked, self.outside = range(1, last + 1), self.reached + 1
        self.start = con.execute("SELECT id FROM ids WHERE a = ?", [self.start_address]).fetchone()[0]
        self.hubs = {i for i, in con.execute("SELECT id FROM ids WHERE hub").fetchall()}
        self.parts, self.rows = [], 0
        for n, f in enumerate(self.files):
            out = str(self.selected / f"{n:05d}.parquet")
            self.rows += con.execute(f"""
                COPY (SELECT block_number, transaction_index, coalesce(s.id, {self.outside}) AS s,
                             coalesce(r.id, {self.outside}) AS r, value, fee, success
                      FROM read_parquet($f) t
                      LEFT JOIN ids s ON t.from_address = s.a LEFT JOIN ids r ON t.to_address = r.a
                      WHERE s.id <= {last} OR r.id <= {last}
                      ORDER BY block_number, transaction_index)
                TO '{out.replace("'", "''")}' (FORMAT parquet, COMPRESSION zstd)""", {"f": f}).fetchone()[0]
            self.parts.append(out)

    def txs(self):
        """골라낸 거래를 장부 순서대로 조금씩 읽어 줌."""
        cur = self.con.cursor()
        for part in self.parts:
            cur.execute("""SELECT block_number, s, r, value::HUGEINT, fee::HUGEINT, success FROM read_parquet(?)
                           ORDER BY block_number, transaction_index""", [part])
            while rows := cur.fetchmany(BATCH):
                for self.block, s, r, value, fee, success in rows:
                    yield s, r, value, fee, success

    def run(self, method):
        """추적하고 번호를 다시 주소로 바꿈."""
        r = trace(self.txs, self.start, self.stolen, method, self.config, self.hubs, self.tracked)
        if self.outside in r.received:
            raise RuntimeError("골라낸 목록에서 빠진 주소에 훔친 돈이 도착함")
        self.con.register("used", pd.DataFrame({"id": list(r.hops)}))
        name = dict(self.con.execute("SELECT id, a FROM ids WHERE id IN (SELECT id FROM used)").fetchall())
        self.con.unregister("used")
        back = lambda d: {name[i]: n for i, n in d.items()}
        return Result(back(r.received), back(r.remaining), r.totals, back(r.hops))

    def save(self, method, folder, times):
        """추적하고 결과를 folder에 저장: nodes.parquet, edges.parquet, totals.json(마지막에 씀). 규칙 계산은 run과 같음."""
        folder, con = Path(folder), self.con
        shutil.rmtree(folder, ignore_errors=True)
        (folder / "arrivals").mkdir(parents=True)
        cols = [array("q") for _ in range(5)]      # 블록, 보낸, 받은, 금액(ETH 몫), 금액(나머지 wei)
        add_b, add_s, add_r, add_hi, add_lo = (c.append for c in cols)
        parts = 0

        def flush():
            nonlocal parts
            if cols[0]:
                con.register("chunk", pd.DataFrame({k: np.array(c, dtype=np.int64) for k, c in zip("bsrhl", cols)}))
                con.execute(f"COPY chunk TO {lit(folder / 'arrivals' / f'{parts:05d}.parquet')} (FORMAT parquet, COMPRESSION zstd)")
                con.unregister("chunk")
                parts += 1
                for c in cols:
                    del c[:]

        def arrived(sender, receiver, dirty):
            hi, lo = divmod(dirty, E18)
            add_b(self.block), add_s(sender), add_r(receiver), add_hi(hi), add_lo(lo)
            if len(cols[0]) >= FLUSH:
                flush()

        con.execute("SET memory_limit = '1GB'")     # 추적하는 동안은 파이썬이 쓸 메모리를 남겨 둠
        r = trace(self.txs, self.start, self.stolen, method, self.config, self.hubs, self.tracked, arrived)
        flush()
        if self.outside in r.received:
            raise RuntimeError("골라낸 목록에서 빠진 주소에 훔친 돈이 도착함")
        if not r.remaining.keys() <= r.received.keys():
            raise RuntimeError("받은 적 없는 주소에 훔친 돈이 남음")
        con.execute(f"SET memory_limit = '{self.memory}'")

        order = list(r.received)
        got, rest = [divmod(r.received[i], E18) for i in order], [divmod(r.remaining.get(i, 0), E18) for i in order]
        frame = pd.DataFrame({"id": np.array(order, dtype=np.int64), "hop": np.array([r.hops[i] for i in order], dtype=np.int64),
                              "gh": [h for h, _ in got], "gl": [l for _, l in got],
                              "rh": [h for h, _ in rest], "rl": [l for _, l in rest]})
        con.register("found", frame)
        wei = lambda h, l: f"({h}::HUGEINT * {E18}::HUGEINT + {l}::HUGEINT)::DECIMAL(38,0)"
        arrivals = f"read_parquet({lit(folder / 'arrivals' / '*.parquet')})"
        con.execute(f"""COPY (
            SELECT i.a AS address, {wei('gh', 'gl')} AS received_wei, {wei('rh', 'rl')} AS remaining_wei,
                   f.hop::INTEGER AS hop, i.hub AS is_hub, t.time AS first_time
            FROM found f JOIN ids i USING (id)
            LEFT JOIN (SELECT r, min(b) AS b FROM {arrivals} GROUP BY r) x ON x.r = f.id
            LEFT JOIN read_parquet($t) t ON t.block_number = x.b
            ORDER BY hop, address) TO {lit(folder / 'nodes.parquet')} (FORMAT parquet, COMPRESSION zstd)""", {"t": str(times)})
        con.unregister("found")
        # 보낸 쪽 번호가 목록에 없는 것은 출발 거래를 보낸 주소뿐임
        con.execute(f"""COPY (
            SELECT coalesce(s.a, $u) AS from_address, r.a AS to_address, {wei('e.h', 'e.l')} AS stolen_wei,
                   e.n AS tx_count, t1.time AS first_time, t2.time AS last_time
            FROM (SELECT s, r, sum(h) AS h, sum(l) AS l, count(*) AS n, min(b) AS b1, max(b) AS b2 FROM {arrivals} GROUP BY s, r) e
            LEFT JOIN ids s ON s.id = e.s JOIN ids r ON r.id = e.r
            LEFT JOIN read_parquet($t) t1 ON t1.block_number = e.b1 LEFT JOIN read_parquet($t) t2 ON t2.block_number = e.b2
            ) TO {lit(folder / 'edges.parquet')} (FORMAT parquet, COMPRESSION zstd)""", {"t": str(times), "u": self.source})
        shutil.rmtree(folder / "arrivals")
        (folder / "totals.json").write_text(json.dumps(r.totals))
