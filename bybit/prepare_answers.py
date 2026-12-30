"""정답지 원본(data/answer_raw.json)에서 이더리움 주소만 모아 data/answers.txt로 저장하고 개수만 보여줌. 추적 결과와 비교하지 않음.
사용법: .venv/bin/python -I prepare_answers.py"""
import json
import re
from pathlib import Path

import duckdb

DATA = Path(__file__).resolve().parent / "data"
raw = json.loads((DATA / "answer_raw.json").read_text(encoding="utf-8"))
print("맨 위 항목:", list(raw))
for name, chains in raw.items():
    print(f"  {name}:", ", ".join(f"{c} {len(v):,}개" for c, v in chains.items()))
eth = [a for chains in raw.values() for a in chains.get("eth", [])]
low = [str(a).strip().lower() for a in eth]
good = [a for a in low if re.fullmatch(r"0x[0-9a-f]{40}", a)]
answers = sorted(set(good))
print(f"이더리움 주소 {len(eth):,}개, 형식이 틀린 것 {len(low) - len(good):,}개, 소문자로 바꾸고 겹친 것을 뺀 뒤 {len(answers):,}개")
(DATA / "answers.txt").write_text("\n".join(answers) + "\n")
files = [str(p) for p in sorted((DATA / "clean").glob("*.parquet"))]
con = duckdb.connect(config={"memory_limit": "3GB", "temp_directory": str(DATA / "tmp/duckdb")})
seen = con.execute("""SELECT count(DISTINCT a) FROM (SELECT from_address AS a FROM read_parquet($f) UNION ALL SELECT to_address FROM read_parquet($f))
                      WHERE a IN (SELECT unnest($w))""", {"f": files, "w": answers}).fetchone()[0]
print(f"{len(files)}일 거래 표에 한 번이라도 나오는 주소 {seen:,}개")
