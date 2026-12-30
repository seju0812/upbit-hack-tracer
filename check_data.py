"""준비한 자료 점검. 고치지 않고 다른 점만 알려줌. 추적은 하지 않음.
사용법 (tracer 폴더에서): caffeinate -i .venv/bin/python -I check_data.py
"""
import os
import sys
from concurrent.futures import ThreadPoolExecutor

import duckdb


sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from prepare import CLEAN, DATA, DAYS, TMP, WORKERS, connect, list_files, save, with_retry  # noqa: E402

BLOCKS = DATA / "blocks"
UPBIT = "0x5e032243d507c743b061ef021e2ec7fcc6d3ab89"
FIRST = "0xa09871aeadf4994ca12f5c0b6056bbd1d343c029"
WEI = 10 ** 18
BRANCH = {"0xc7d64e6509333a3b68f6fc09d7d19404bfdd229a": 12028016 * WEI // 100,
          "0x3408edca2d47ddaa783a3563d991b8ddebcd973b": 111010 * WEI,
          "0x9a207194cbed9f229694fdf5a28caab59157920d": 111010 * WEI}
bad = 0


def say(ok, text):
    global bad
    bad += not ok
    print(("정상" if ok else "다름"), "|", text, flush=True)


def get_blocks(day):
    out = BLOCKS / f"{day}.parquet"
    if out.exists():
        return
    con = connect()
    try:
        part = save(con, "SELECT number, transaction_count FROM read_parquet(?, hive_partitioning=false)",
                    [list_files("blocks", day)], out)
        os.replace(part, out)
    finally:
        con.close()


def main():
    have = {p.stem for p in CLEAN.glob("*.parquet")}
    missing, extra = sorted(set(DAYS) - have), sorted(have - set(DAYS))
    say(not missing and not extra, f"1. 날짜 {len(have)}일 (필요 {len(DAYS)}일), 빠진 날 {missing}, 더 있는 날 {extra}")
    if missing or extra:
        raise SystemExit("날짜가 맞지 않아서 여기서 멈춤")

    BLOCKS.mkdir(exist_ok=True)
    for p in BLOCKS.glob("*.part"):
        p.unlink()
    with ThreadPoolExecutor(WORKERS) as pool:
        list(pool.map(lambda d: with_retry(lambda: get_blocks(d), f"블록 {d}"), DAYS))

    con = duckdb.connect(config={"temp_directory": str(TMP), "memory_limit": "3GB"})
    day_rows, breaks, dup, count_diff = [], [], 0, []
    empty = null_amount = 0
    prev_last = None
    for d in DAYS:
        f, b = str(CLEAN / f"{d}.parquet"), str(BLOCKS / f"{d}.parquet")
        n, uniq, no_to, no_amount = con.execute("""
            SELECT count(*), count(DISTINCT (block_number, transaction_index)),
                   count(*) FILTER (to_address IS NULL OR lower(trim(to_address)) IN ('', 'none')),
                   count(*) FILTER (value IS NULL OR fee IS NULL OR value < 0 OR fee < 0)
            FROM read_parquet(?)""", [f]).fetchone()
        blocks, distinct, lo, hi, total = con.execute(
            "SELECT count(*), count(DISTINCT number), min(number), max(number), sum(transaction_count)::BIGINT FROM read_parquet(?)", [b]).fetchone()
        # 블록 하나하나의 거래 수도 비교
        off = con.execute("""
            SELECT count(*) FROM (SELECT block_number AS number, count(*) AS n FROM read_parquet(?) GROUP BY 1) t
            FULL JOIN read_parquet(?) b USING (number) WHERE coalesce(t.n, 0) <> coalesce(b.transaction_count, -1)""", [f, b]).fetchone()[0]
        if n != total or off:
            count_diff.append((d, n, total, off))
        dup += n - uniq
        if blocks != distinct or hi - lo + 1 != blocks or (prev_last is not None and lo != prev_last + 1):
            breaks.append((d, lo, hi, blocks, prev_last))
        prev_last = hi
        empty, null_amount = empty + no_to, null_amount + no_amount
        day_rows.append((n, lo, hi))
    say(not count_diff, f"2. 거래 수가 블록 자료와 다른 날 {len(count_diff)}일 {count_diff[:10]} (전체 {sum(r[0] for r in day_rows):,}건)")
    say(dup == 0, f"3-1. (block_number, transaction_index)가 겹친 줄 {dup}개")
    say(not breaks, f"3-2. 블록 번호가 끊긴 곳 {len(breaks)}곳 {breaks[:10]} (블록 {day_rows[0][1]} ~ {day_rows[-1][2]})")
    say(empty == 0, f"4-1. 받은 주소가 비거나 None인 줄 {empty}개")
    say(null_amount == 0, f"4-2. 금액이나 수수료가 비거나 음수인 줄 {null_amount}개")

    two = [str(CLEAN / f"{d}.parquet") for d in DAYS[:2]]
    got = con.execute("SELECT value::HUGEINT FROM read_parquet(?) WHERE from_address = ? AND to_address = ? AND success",
                      [two, UPBIT, FIRST]).fetchall()
    say(got == [(342000 * WEI,)], f"5-1. 업비트→첫 지갑 {[v for v, in got]} wei (예상 1건, {342000 * WEI})")
    rows = con.execute("SELECT to_address, value::HUGEINT FROM read_parquet(?) WHERE from_address = ? AND success", [two, FIRST]).fetchall()
    say(len(rows) == 13, f"5-2. 첫 지갑이 보낸 거래 {len(rows)}건 (예상 13건, 11월 27~28일)")
    for a, want in BRANCH.items():
        real = sum(v for t, v in rows if t == a)
        say(real == want, f"5-3. {a}로 {real} wei (예상 {want})")
    print("\n모두 정상" if not bad else f"\n다른 항목 {bad}개")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
