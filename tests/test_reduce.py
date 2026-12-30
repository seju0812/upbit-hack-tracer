"""골라낸 거래만 넣어도 결과가 똑같은지 시험. 가짜 거래만 씀."""
import random
import sys
from pathlib import Path

import duckdb
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine import METHODS, Config, Tx, trace
from reduce import Reduced

ETH = 10 ** 18


def make_case(seed):
    """긴 사슬(열 번 규칙), 손님 많은 가게, 부스러기, 실패, 0원, 자기 자신, 상관없는 거래를 섞은 한 묶음."""
    rng = random.Random(seed)
    top = rng.choice([1, 2, 3, 10, 10])
    config = Config(rng.choice([6, 9, 14]), rng.choice(["0", "0.1", "0.1", "3"]), top)
    chain = ["A"] + [f"C{i}" for i in range(1, top + 4)]
    side = [f"S{i}" for i in range(rng.randint(5, 25))]
    far = [f"F{i}" for i in range(rng.randint(5, 40))]      # 대부분 훔친 돈과 상관없는 주소
    stolen = rng.randint(50 * ETH, 500 * ETH)

    def amount():
        return rng.choice([0, rng.randint(1, 1000), rng.randint(1, ETH // 5), rng.randint(ETH, 60 * ETH)])

    def noise(n):
        out = []
        for _ in range(n):
            pool = rng.choice([far, far, side, side + chain, side + far + ["H"]])
            out.append(Tx(rng.choice(pool), rng.choice(pool), amount(), rng.choice([0, rng.randint(1, ETH // 100)]),
                          rng.random() > 0.15))
        return out

    txs = noise(rng.randint(5, 30)) + [Tx("U", "A", stolen, 21000)]
    txs += [Tx(f"K{i}", "H", ETH + i) for i in range(rng.choice([3, 20]))]    # 큰 가게가 되거나 안 되거나
    for s, r in zip(chain, chain[1:]):
        txs += noise(rng.randint(0, 4))
        txs.append(Tx(s, r, rng.randint(stolen // 3, stolen), rng.randint(0, 10 ** 15)))
        if rng.random() < 0.3:
            txs.append(Tx(s, rng.choice(["H", *side]), rng.randint(ETH, 9 * ETH), 5))
    txs += noise(rng.randint(5, 40))
    return txs, stolen, config


def write(txs, folder, parts):
    """장부 순서 그대로 parquet 파일 여러 개로 나눠 저장."""
    df = pd.DataFrame([(100 + i // 7, i % 7, t.sender, t.receiver, str(t.value), str(t.fee), t.success)
                       for i, t in enumerate(txs)],
                      columns=["block_number", "transaction_index", "from_address", "to_address", "value", "fee", "success"])
    con, files = duckdb.connect(config={"threads": 1}), []
    for k in range(parts):
        piece = df[df.index * parts // len(df) == k]
        files.append(str(folder / f"{k}.parquet"))
        con.execute(f"COPY (SELECT * REPLACE (value::DECIMAL(38,0) AS value, fee::DECIMAL(38,0) AS fee) FROM piece) "
                    f"TO '{files[-1]}' (FORMAT parquet)")
    con.close()
    return files


SEEN = dict(hub=0, dust=0, hop=0, hop_at_10=0, dropped=0, cases=0)


@pytest.mark.parametrize("group", range(6))
def test_300_same_result(group, tmp_path):
    for seed in range(group * 50, group * 50 + 50):
        txs, stolen, config = make_case(seed)
        folder = tmp_path / str(seed)
        folder.mkdir()
        red = Reduced(write(txs, folder, 1 + seed % 4), folder / "work", "A", stolen, config, memory="500MB", threads=1)
        for m in METHODS:
            full, small = trace(txs, "A", stolen, m, config), red.run(m)
            assert small == full, (seed, m)       # 받은 돈, 남은 돈, 합계 다섯 칸, 단계가 모두 같아야 함
            for k in ("hub", "dust", "hop"):
                SEEN[k] += full.totals[k] > 0
            SEEN["hop_at_10"] += config.max_hop == 10 and full.totals["hop"] > 0
        SEEN["dropped"] += red.rows < len(txs)
        SEEN["cases"] += 1
        red.close()


def test_rules_were_really_used():
    print("\n규칙이 걸린 횟수:", SEEN)
    assert SEEN["cases"] == 300
    assert min(SEEN.values()) >= 30, SEEN
