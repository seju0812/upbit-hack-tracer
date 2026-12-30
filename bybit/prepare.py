"""진짜 자료 준비. 필요한 칸만 범위 요청으로 읽어 하루씩 data/clean/날짜.parquet로 저장.

사용법 (tracer2 폴더에서):
  caffeinate -i .venv/bin/python -I prepare.py 2025-02-21     하루만
  caffeinate -i .venv/bin/python -I prepare.py                 12일 전부 (있는 날짜는 건너뜀)
"""
import json
import os
import shutil
import ssl
import sys
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
from pathlib import Path

import certifi
import duckdb

DATA = Path(__file__).resolve().parent / "data"
CLEAN, TMP, LOG = DATA / "clean", DATA / "tmp/duckdb", DATA / "prepare_log.jsonl"
BASE = "https://aws-public-blockchain.s3.us-east-2.amazonaws.com/"
FIRST, LAST = date(2025, 2, 21), date(2025, 3, 4)
DAYS = [str(FIRST + timedelta(n)) for n in range((LAST - FIRST).days + 1)]
COLS = ["block_number", "transaction_index", "from_address", "to_address", "receipt_contract_address",
        "value", "receipt_gas_used", "receipt_effective_gas_price", "receipt_status", "transaction_type"]
WORKERS, RETRIES, MIN_FREE = 3, 3, 20 * 10 ** 9
lock = threading.Lock()
SSL = ssl.create_default_context(cafile=certifi.where())

# value는 소수형(DOUBLE). 바로 정수로 바꾸면 342000 ETH가 341999.99999999997...이 되므로 글자를 거쳐 바꿈.
CLEAN_SQL = """
    SELECT block_number, transaction_index,
           lower(from_address) AS from_address,
           lower(CASE WHEN to_address IS NULL OR to_address IN ('', 'None')
                      THEN receipt_contract_address ELSE to_address END) AS to_address,
           value::VARCHAR::DECIMAL(38,0) AS value,
           (receipt_gas_used::DECIMAL(19,0) * receipt_effective_gas_price::DECIMAL(19,0))::DECIMAL(38,0) AS fee,
           receipt_status = 1 AS success, transaction_type = 3 AS blob
    FROM read_parquet(?, hive_partitioning=false)
    ORDER BY block_number, transaction_index"""
# 수수료는 실제로 낸 가격(effective gas price)으로 계산. blob 수수료 열은 이 자료에 없어 더하지 못함(blob 칸으로 어느 거래인지만 표시).


def connect():
    con = duckdb.connect(config={"extension_directory": str(DATA / ".duckdb"), "temp_directory": str(TMP),
                                 "memory_limit": "1GB", "threads": 2, "http_retries": 0})
    con.execute("LOAD httpfs")
    con.execute("SET enable_progress_bar = false")
    return con


def list_files(table, day):
    """그 날짜의 parquet 주소 목록."""
    url = f"{BASE}?list-type=2&prefix=v1.0/eth/{table}/date={day}/"
    with urllib.request.urlopen(url, timeout=30, context=SSL) as r:
        root = ET.fromstring(r.read())
    ns = {"s": "http://s3.amazonaws.com/doc/2006-03-01/"}
    if root.findtext("s:IsTruncated", namespaces=ns) != "false":
        raise RuntimeError(f"{day} 목록이 잘려서 옴")
    keys = [k.text for k in root.findall("s:Contents/s:Key", ns) if k.text.endswith(".parquet")]
    if not keys:
        raise RuntimeError(f"{day} 파일이 없음")
    return [BASE + k for k in keys]


def save(con, sql, params, out):
    """임시 이름으로 쓴 뒤 이름을 바꿈."""
    part = out.with_name(out.name + ".part")
    con.execute(f"COPY ({sql}) TO '{str(part).replace(chr(39), chr(39) * 2)}' (FORMAT parquet, COMPRESSION zstd)", params)
    return part


def with_retry(fn, name):
    """실패하면 5초, 20초, 80초 쉬고 최대 3번 다시 함."""
    for n in range(RETRIES + 1):
        try:
            return fn()
        except Exception as e:
            if n == RETRIES:
                raise
            wait = 5 * 4 ** n
            print(f"{name}: 실패({type(e).__name__}: {str(e)[:200]}), {wait}초 뒤 다시 {n + 1}/{RETRIES}", flush=True)
            time.sleep(wait)


def prepare_day(day):
    out, t0 = CLEAN / f"{day}.parquet", time.time()
    if shutil.disk_usage(DATA).free < MIN_FREE:
        raise RuntimeError("빈 디스크가 20GB보다 적음")
    con = connect()
    try:
        urls = list_files("transactions", day)
        names = ",".join(f"'{c}'" for c in COLS)
        want, size = con.execute(f"""
            SELECT sum(num_values) FILTER (path_in_schema = 'block_number'),
                   sum(total_compressed_size) FILTER (path_in_schema IN ({names}))
            FROM parquet_metadata(?)""", [urls]).fetchone()
        part = save(con, CLEAN_SQL, [urls], out)
        got = con.execute("SELECT count(*) FROM read_parquet(?)", [str(part)]).fetchone()[0]
        if got != want:
            raise RuntimeError(f"{day} 원본 {want}건인데 저장은 {got}건")
        os.replace(part, out)
    finally:
        con.close()
    row = dict(day=day, rows=got, column_bytes=int(size), saved_bytes=out.stat().st_size, seconds=round(time.time() - t0, 1))
    with lock, open(LOG, "a") as f:
        f.write(json.dumps(row) + "\n")
    return row


def main(days):
    if any(d not in DAYS for d in days):
        raise SystemExit("날짜는 2025-02-21부터 2025-03-04까지만 됨")
    free = shutil.disk_usage(DATA).free
    print(f"빈 디스크 {free / 1e9:.1f} GB")
    if free < MIN_FREE:
        raise SystemExit("빈 디스크가 20GB보다 적어서 멈춤")
    CLEAN.mkdir(parents=True, exist_ok=True)
    TMP.mkdir(parents=True, exist_ok=True)
    for p in CLEAN.glob("*.part"):
        p.unlink()
    con = duckdb.connect(config={"extension_directory": str(DATA / ".duckdb")})
    con.execute("INSTALL httpfs")
    con.close()
    todo = [d for d in days if not (CLEAN / f"{d}.parquet").exists()]
    print(f"할 날짜 {len(todo)}일, 이미 있는 날짜 {len(days) - len(todo)}일", flush=True)
    t0, done, size, failed = time.time(), 0, 0, []
    with ThreadPoolExecutor(WORKERS) as pool:
        jobs = {pool.submit(with_retry, lambda d=d: prepare_day(d), d): d for d in todo}
        for job in as_completed(jobs):
            try:
                r = job.result()
            except Exception as e:
                failed.append(jobs[job])
                print(f"{jobs[job]}: 끝내 실패 {type(e).__name__}: {str(e)[:300]}", flush=True)
                continue
            done, size = done + 1, size + r["column_bytes"]
            print(f"{r['day']}: {r['rows']:,}건, {r['column_bytes'] / 1e6:.1f}MB, {r['seconds']}초 "
                  f"[{done}/{len(todo)}, {size / 1e9:.2f}GB, {(time.time() - t0) / 60:.1f}분]", flush=True)
    print(f"끝: 성공 {done}일, 실패 {len(failed)}일 {sorted(failed)}, {size / 1e9:.3f}GB, {(time.time() - t0) / 60:.1f}분")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main(sys.argv[1:] or DAYS)
