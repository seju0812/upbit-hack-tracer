"""준비한 자료 점검. 고치지 않고 다른 점만 알려줌. 추적은 하지 않음.
사용법 (tracer2 폴더에서): caffeinate -i .venv/bin/python -I check_data.py
"""
import os
import sys
from concurrent.futures import ThreadPoolExecutor

import duckdb


sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from prepare import CLEAN, DATA, DAYS, TMP, WORKERS, connect, list_files, save, with_retry  # noqa: E402

BLOCKS = DATA / "blocks"
TIMES = DATA / "block_times.parquet"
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
        part = save(con, "SELECT number, transaction_count, timestamp::TIMESTAMP AS time FROM read_parquet(?, hive_partitioning=false)",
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

    con = duckdb.connect(config={"temp_directory": str(TMP), "memory_limit": "3GB", "threads": 4})
    day_rows, breaks, dup, count_diff = [], [], 0, []
    empty = null_amount = shape = blobs = 0
    lines = []
    prev_last = None
    for d in DAYS:
        f, b = str(CLEAN / f"{d}.parquet"), str(BLOCKS / f"{d}.parquet")
        n, uniq, no_to, no_amount, bad_shape, blob = con.execute("""
            SELECT count(*), count(DISTINCT (block_number, transaction_index)),
                   count(*) FILTER (to_address IS NULL OR lower(trim(to_address)) IN ('', 'none')),
                   count(*) FILTER (value IS NULL OR fee IS NULL OR value < 0 OR fee < 0 OR success IS NULL),
                   count(*) FILTER (NOT regexp_full_match(from_address, '0x[0-9a-f]{40}') OR NOT regexp_full_match(to_address, '0x[0-9a-f]{40}')),
                   count(*) FILTER (blob)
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
        shape, blobs = shape + bad_shape, blobs + blob
        lines.append(f"   {d}: 거래 {n:,}건, 블록 {blocks:,}개")
        day_rows.append((n, lo, hi))
    print("\n".join(lines))
    say(not count_diff, f"2. 거래 수가 블록 자료와 다른 날 {len(count_diff)}일 {count_diff[:10]} (전체 {sum(r[0] for r in day_rows):,}건)")
    say(dup == 0, f"3-1. (block_number, transaction_index)가 겹친 줄 {dup}개")
    say(not breaks, f"3-2. 블록 번호가 끊긴 곳 {len(breaks)}곳 {breaks[:10]} (블록 {day_rows[0][1]} ~ {day_rows[-1][2]})")
    say(empty == 0, f"4-1. 받은 주소가 비거나 None인 줄 {empty}개")
    say(null_amount == 0, f"4-2. 금액이나 수수료가 비거나 음수인 줄 {null_amount}개")

    say(shape == 0, f"4-3. 주소 모양이 틀린 줄 {shape}개")
    print(f"참고 | blob 거래 {blobs:,}건. blob 수수료는 자료에 없어 더하지 못함")
    part = save(con, "SELECT number::BIGINT AS block_number, time FROM read_parquet(?) ORDER BY 1", [[str(BLOCKS / f"{d}.parquet") for d in DAYS]], TIMES)
    os.replace(part, TIMES)
    wrong = con.execute("""SELECT count(*) FROM read_parquet(?, filename=true)
                           WHERE time IS NULL OR strftime(time, '%Y-%m-%d') <> regexp_extract(filename, '(\\d{4}-\\d\\d-\\d\\d)\\.parquet$', 1)""",
                        [[str(BLOCKS / f"{d}.parquet") for d in DAYS]]).fetchone()[0]
    say(wrong == 0, f"5. 블록 시각이 비거나 날짜와 안 맞는 블록 {wrong}개")
    print("\n모두 정상" if not bad else f"\n다른 항목 {bad}개")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
