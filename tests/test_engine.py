"""추적 코드 시험. 가짜 연습 자료만 씀. 1~7번 정답은 다른 사람이 따로 계산한 것."""
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine import Config, Tx, eth_to_wei as E, trace


def run(method, rows, stolen="100", hub_n=1000, min_eth="0", max_hop=10):
    txs = [Tx(r[0], r[1], E(r[2]), E(r[3]) if len(r) > 3 else 0, r[4] if len(r) > 4 else True) for r in rows]
    return trace(txs, "A", E(stolen), method, Config(hub_n, min_eth, max_hop))


def got(r, a):
    return r.received.get(a, 0)


def left(r, a):
    return r.remaining.get(a, 0)


def total(r):
    return sum(r.totals.values())


def test_1_mixing():
    rows = [("U", "A", "100"), ("X", "B", "100"), ("A", "B", "100"), ("B", "C", "100")]
    r = {m: run(m, rows) for m in ("poison", "haircut", "fifo")}
    assert [got(r[m], "C") for m in r] == [E(100), E(50), 0]
    assert left(r["haircut"], "B") == E(50)
    assert left(r["fifo"], "B") == E(100)


def test_2_round_trip():
    for m in ("haircut", "fifo"):
        r = run(m, [("U", "A", "100"), ("A", "B", "40"), ("B", "A", "10"), ("A", "B", "70")])
        assert (left(r, "A"), left(r, "B"), total(r)) == (0, E(100), E(100)), m


def test_3_initial_balance():
    rows = [("U", "A", "50"), ("A", "B", "50"), ("B", "C", "40"), ("B", "D", "40")]
    for m, c, d in (("haircut", 25, 25), ("fifo", 10, 40)):
        r = run(m, rows, stolen="50")
        assert (got(r, "C"), got(r, "D"), total(r)) == (E(c), E(d), E(50)), m


def test_4_failure_and_fee():
    rows = [("U", "A", "100"), ("A", "B", "60", "1", False), ("A", "B", "60", "1", True)]
    for m in ("haircut", "fifo"):
        r = run(m, rows)
        assert (left(r, "A"), left(r, "B"), r.totals["fee"], total(r)) == (E(38), E(60), E(2), E(100)), m


def test_5_hub():
    rows = [("U", "A", "100"), ("X", "H", "10"), ("Y", "H", "10"), ("A", "H", "100"), ("H", "C", "60")]
    for m in ("haircut", "fifo"):
        r = run(m, rows, hub_n=4)
        assert (r.totals["hub"], got(r, "C"), total(r)) == (E(100), 0, E(100)), m


def test_6_dust():
    for m in ("haircut", "fifo"):
        r = run(m, [("U", "A", "100"), ("A", "B", "0.05"), ("A", "C", "99.95")], min_eth="0.1")
        assert (r.totals["dust"], got(r, "B"), got(r, "C"), total(r)) == (E("0.05"), 0, E("99.95"), E(100)), m


def test_7_max_hop():
    for m in ("haircut", "fifo"):
        r = run(m, [("U", "A", "100"), ("A", "B", "100"), ("B", "C", "100"), ("C", "D", "100")], max_hop=2)
        assert (r.totals["hop"], got(r, "D"), total(r)) == (E(100), 0, E(100)), m


def random_case(seed):
    """가짜 거래 한 묶음. 실패, 수수료, 자기 자신, 0원 거래도 섞음."""
    rng = random.Random(seed)
    names = ["A", "U"] + [f"N{i}" for i in range(rng.randint(3, 10))]
    stolen = rng.randint(1, 500 * 10 ** 18)
    txs = []
    for _ in range(rng.randint(20, 120)):
        value = rng.choice([0, rng.randint(1, 50), rng.randint(1, 10 ** 17), rng.randint(1, 300 * 10 ** 18)])
        txs.append(Tx(rng.choice(names), rng.choice(names), value, rng.choice([0, rng.randint(1, 10 ** 16)]),
                      rng.random() > 0.15))
    txs.insert(rng.randint(0, len(txs) // 3), Tx("U", "A", stolen, 21000))
    config = Config(rng.choice([4, 6, 1000]), rng.choice(["0", "0.1", "5"]), rng.choice([1, 2, 3, 10]))
    return txs, stolen, config


def test_8_random_200_totals_exact():
    seen = dict(held=0, hub=0, hop=0, dust=0, fee=0)
    for seed in range(200):
        txs, stolen, config = random_case(seed)
        for m in ("haircut", "fifo"):
            r = trace(txs, "A", stolen, m, config)
            assert total(r) == stolen, (seed, m)
            assert min([*r.totals.values(), *r.remaining.values()]) >= 0, (seed, m)
            for k, v in r.totals.items():
                seen[k] += v > 0
    assert all(seen.values()), seen    # 다섯 칸이 모두 한 번 이상 쓰였는지
