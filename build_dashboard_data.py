"""끝난 시험 결과를 화면용 작은 자료(dashboard_data)로 바꿈. 추적이나 거래 조회는 하지 않음.

읽는 것: results/final/, results/step1.csv, 그리고 글로 남긴 기록(test_rules.md, step3.md, step4.md, 시험 때의 progress.log)
사용법 (tracer 폴더에서): .venv/bin/python -I build_dashboard_data.py
"""
import csv
import json
import re
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

import duckdb

HERE = Path(__file__).resolve().parent
FINAL, OUT = HERE / "results/final", HERE / "dashboard_data"
E = 10 ** 18
RULES = ("haircut", "fifo", "poison")
KINDS = ("hub", "hop", "held", "dust", "fee")
SHOW, TOP = 30, 10
EXCHANGES = ["Binance"] * 12 + ["Huobi"] * 3 + ["Switchain", "60cek"] + ["LATOKEN"] * 8


def need(ok, what):
    if not ok:
        raise SystemExit(f"멈춤: 자료가 설명과 다름 - {what}")


def short(a):
    return f"{a[:6]}…{a[-4:]}"


def read_csv(path):
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_csv(name, rows):
    with open(OUT / name, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, rows[0].keys())
        w.writeheader()
        w.writerows(rows)


def find(pattern, text, what):
    m = re.search(pattern, text)
    need(m, what)
    return m.group(1)


def load_flows(rule):
    """주소마다 단계와 종류, 그리고 주소 사이의 흐름. 업비트 지갑은 단계 -1로 둠."""
    nodes = {a: (hop, "hub" if hub else "hop" if hop == TOP else "mid") for a, hop, hub in duckdb.execute(
        "SELECT address, hop, is_hub FROM read_parquet(?) WHERE rule = ?", [str(FINAL / "nodes.parquet"), rule]).fetchall()}
    edges = duckdb.execute("SELECT from_address, to_address, stolen_wei::HUGEINT, tx_count FROM read_parquet(?) WHERE rule = ? ORDER BY 1, 2",
                           [str(FINAL / "edges.parquet"), rule]).fetchall()
    return nodes, edges


def sankey(rule, nodes, edges, upbit, first):
    """깊이(1~10)마다 그림에 그릴 흐름과, 그림에서 뺀 흐름의 건수와 금액."""
    nodes = {**nodes, upbit: (-1, "mid")}
    forward, other = defaultdict(list), []
    for a, b, wei, n in edges:
        h1, h2 = nodes[a][0], nodes[b][0]
        forward[h2].append((wei, a, b)) if h2 == h1 + 1 else other.append((h1, h2, wei, n))
    for rows in forward.values():
        rows.sort(key=lambda r: (-r[0], r[1], r[2]))
    links, left = [], []
    for depth in range(1, TOP + 1):
        # 단계마다 큰 것부터 하나씩 돌아가며 모두 30개까지 고름
        picked, k = [], 0
        while len(picked) < SHOW and any(k < len(forward[h]) for h in range(depth + 1)):
            picked += [(h, *forward[h][k]) for h in range(depth + 1) if k < len(forward[h])]
            k += 1
        picked = {(a, b) for _, _, a, b in picked[:SHOW]}
        seen = {upbit, first} | {x for pair in picked for x in pair}

        def end(a):
            hop, kind = nodes[a]
            if a in seen:
                return a, {upbit: "업비트 지갑", first: "첫 지갑"}.get(a, short(a)), kind
            return f"etc{hop}{kind}", "그 외 큰 주소" if kind == "hub" else "그 외", kind

        merged = defaultdict(lambda: [0, 0])
        for h in range(depth + 1):
            for wei, a, b in forward[h]:
                m = merged[h, end(a), end(b), (a, b) in picked]
                m[0] += wei
                m[1] += 1
        number = {}
        for (h, s, t, single), (wei, n) in sorted(merged.items(), key=lambda x: (x[0][0], -x[1][0], x[0][1], x[0][2])):
            links.append(dict(rule=rule, depth=depth, level=h, source=number.setdefault(s[0], len(number)), target=number.setdefault(t[0], len(number)),
                              source_name=s[1], target_name=t[1], source_kind=s[2], target_kind=t[2],
                              eth=round(wei / E, 6), flows=n, single=int(single)))
        near = [x for x in other if x[0] <= depth and x[1] <= depth]
        back, skip = [x for x in near if x[1] <= x[0]], [x for x in near if x[1] > x[0] + 1]
        left.append(dict(rule=rule, depth=depth, back_txs=sum(x[3] for x in back), back_eth=round(sum(x[2] for x in back) / E, 6),
                         skip_txs=sum(x[3] for x in skip), skip_eth=round(sum(x[2] for x in skip) / E, 6)))
    return links, left


def arrivals(answers):
    """찾은 답안지 주소에 훔친 돈을 보낸 곳(haircut). answers에 "보낸 곳" 칸을 더하고 요약을 돌려줌. 보낸 주소는 줄여서만 적음."""
    who = {a["address"]: a for a in answers}
    got = defaultdict(list)
    for a, b, wei, n in duckdb.execute("""SELECT from_address, to_address, stolen_wei::HUGEINT, tx_count FROM read_parquet(?)
                                          WHERE rule = 'haircut' AND to_address IN (SELECT unnest(?)) AND stolen_wei > 0 ORDER BY 2, 3 DESC, 1""",
                                       [str(FINAL / "edges.parquet"), list(who)]).fetchall():
        if who[b]["found"]:
            got[b].append((a, wei, n))
    total, rows, serves = 0, [], defaultdict(list)
    for x in answers:
        came, wei = got[x["address"]], int(Decimal(x["haircut_eth"]) * E)
        need(sum(c[1] for c in came) == wei, f"답안지 {x['no']}번에 보낸 금액의 합계")
        total += wei
        named = lambda a: short(a) + (f" ({who[a]['exchange']})" if a in who else "")
        x["sent_from"] = "" if not came else named(came[0][0]) if len(came) == 1 else f"{len(came)}곳"
        for a, w, n in came:
            serves[a].append((x, w))
            rows.append(dict(answer_no=x["no"], exchange=x["exchange"], sender=short(a), sender_exchange=who[a]["exchange"] if a in who else "", eth=round(w / E, 6), txs=n))
    write_csv("senders.csv", rows)
    # 보낸 곳이 하나뿐인 답안지 주소만 세어, 한 주소에서만 받은 것이 가장 많은 곳을 찾음 (탭 4 표의 "보낸 곳"과 같은 뜻)
    only = {a: [(x, w) for x, w in v if len(got[x["address"]]) == 1] for a, v in serves.items()}
    top, fed = max(((a, v) for a, v in only.items() if a not in who), key=lambda x: len(x[1]))
    inside = [(who[a], v) for a, v in serves.items() if a in who]
    need(all(only[a] == v for a, v in serves.items() if a in who), "답안지끼리 보낸 것이 그 주소가 받은 전부인지")
    need(len(inside) == 1 and len({x["exchange"] for x, _ in fed}) == 1 and len({x["exchange"] for x, _ in inside[0][1]}) == 1, "답안지끼리 보낸 곳")
    relay, sent = inside[0]
    count = Counter(x["exchange"] for x in answers)
    return dict(total_wei=str(total), by_exchange=[dict(name=n, all=c, found=sum(x["found"] for x in answers if x["exchange"] == n)) for n, c in count.items()],
                senders=len(serves), shared=dict(address=short(top), count=len(fed), exchange=fed[0][0]["exchange"], each=round(min(w for _, w in fed) / E)),
                relay=dict(exchange=relay["exchange"], count=len(sent), to=sent[0][0]["exchange"], eth=round(sum(w for _, w in sent) / E, 6)))


def main():
    OUT.mkdir(exist_ok=True)
    rules_md = (HERE / "test_rules.md").read_text(encoding="utf-8")
    verdict = (FINAL / "verdict.md").read_text(encoding="utf-8")
    step3, step4 = ((HERE / f"step{n}.md").read_text(encoding="utf-8") for n in (3, 4))
    sums = {r["rule"]: r for r in read_csv(FINAL / "sums.csv")}
    hits, controls = read_csv(FINAL / "hits.csv"), read_csv(FINAL / "controls.csv")
    step1 = read_csv(HERE / "results/step1.csv")
    upbit, first = next((r["from_address"], r["to_address"]) for r in step1 if r["kind"] == "업비트에서 받음")

    # 답안지: 순서가 잠근 규칙과 같은지 본 뒤 거래소 이름을 붙임
    order = re.findall(r"^0x[0-9a-f]{40}$", rules_md, re.M)
    need(len(order) == 25 and order == [r["address"] for r in hits], "답안지 25개의 순서")
    answers = [dict(no=i + 1, exchange=x, address=r["address"], haircut_eth=r["haircut_arrived_eth"], haircut_hop=r["haircut_hop"],
                    found=int(float(r["haircut_arrived_eth"]) > 0), found_fifo=int(float(r["fifo_arrived_eth"]) > 0),
                    found_poison=int(float(r["poison_arrived_eth"]) > 0)) for i, (r, x) in enumerate(zip(hits, EXCHANGES))]
    found = dict(haircut=sum(a["found"] for a in answers), fifo=sum(a["found_fifo"] for a in answers), poison=sum(a["found_poison"] for a in answers))

    arrived = arrivals(answers)

    # 비교 지갑: 주소는 빼고 번호만. 고른 거래 수는 시험 때 남긴 기록에서 읽음
    log = dict(re.findall(r"^\S+ \S+ c(\d+) 고른 거래 (\d+) ", (HERE / "data/tmp/final/progress.log").read_text(encoding="utf-8"), re.M))
    need(len(log) == len(controls) == 20, "비교 지갑 20개의 거래 수 기록")
    control_rows = [dict(no=int(r["no"]), found=int(r["found_answers"]), beaten=int(r["hack_wins"] == "True"),
                         picked_txs=int(log[str(int(r["no"]) - 1)]), weak=int(int(log[str(int(r["no"]) - 1)]) < 1000)) for r in controls]

    # 단계별로 멈춘 돈
    stages, touched, links, left = [], {}, [], []
    for rule in RULES:
        q = duckdb.execute("""SELECT hop, coalesce(sum(received_wei) FILTER (is_hub), 0)::HUGEINT,
                                     coalesce(sum(received_wei) FILTER (NOT is_hub AND hop = $top), 0)::HUGEINT,
                                     sum(remaining_wei)::HUGEINT, count(*)
                              FROM read_parquet($f) WHERE rule = $r GROUP BY hop ORDER BY hop""",
                           {"f": str(FINAL / "nodes.parquet"), "r": rule, "top": TOP}).fetchall()
        touched[rule] = sum(x[4] for x in q)
        for i, k in enumerate(("hub", "hop", "held")):
            need(sum(x[i + 1] for x in q) == int(sums[rule][f"{k}_wei"]), f"{rule} {k} 합계")
        if rule == "poison":
            continue
        stages += [dict(rule=rule, hop=h, hub_eth=round(a / E, 6), hop_eth=round(b / E, 6), held_eth=round(c / E, 6)) for h, a, b, c, _ in q]
        nodes, edges = load_flows(rule)
        a, b = sankey(rule, nodes, edges, upbit, first)
        links, left = links + a, left + b

    # 첫 갈림길(1단계 결과). 중간 지갑 주소는 줄임
    split = [dict(kind=r["kind"], eth=r["eth"], txs=r["tx_count"],
                  address=(lambda a: a if a in (upbit, first, *order) else short(a))(r["from_address"] if r["kind"] in ("업비트에서 받음", "되돌려 받음") else r["to_address"]))
             for r in step1 if r["kind"] != "기타 받음(합침)"]

    locks = [dict(time=a, sha256=b, file=c) for a, b, c in re.findall(r"^(\S+ \S+ \S+)\s+([0-9a-f]{64})\s+(\S+)$", (FINAL / "lock.txt").read_text(), re.M)]
    total = {r: int(sums[r]["total_wei"]) for r in RULES}
    summary = dict(
        verdict=find(r"## (합격|불합격)", verdict, "판정"), published=find(r"공개 시각: (.+)", verdict, "공개 시각"),
        passed=[find(rf"## 기준 {n}: (통과|탈락)", verdict, f"기준 {n}") for n in (1, 2, 3)],
        stolen_eth=int(find(r"\(([\d,]+) ETH와 0\.1% 안", verdict, "훔친 금액").replace(",", "")),
        need_found=int(find(r"찾은 수\(haircut\): \d+개 \(필요 (\d+)개", verdict, "필요한 수")),
        need_wins=int(find(r"개 중 \d+개 \(필요 (\d+)개\)", verdict, "필요한 이긴 수")),
        found=found, answers=len(answers), wins=sum(r["beaten"] for r in control_rows), controls=len(control_rows),
        weak=sum(r["weak"] for r in control_rows), weak_limit=1000, touched=touched,
        wei={r: {k: sums[r][f"{k}_wei"] for k in KINDS} | {"total": sums[r]["total_wei"]} for r in RULES},
        branches=[dict(eth=float(g.replace(",", "")), want=int(w.replace(",", ""))) for g, w in
                  re.findall(r"장부 금액 합계 ([\d,.]+) ETH, 예상 ([\d,]+) ETH", verdict)],
        max_hop=int(find(r"max_hop=(\d+)", rules_md, "max_hop")), hub_n=int(find(r"hub_n=(\d+)", rules_md, "hub_n")),
        min_eth=find(r"min_eth=([\d.]+)", rules_md, "min_eth"), days=int(find(r"(\d+)일 전체", rules_md, "날짜 수")),
        period=re.search(r"(20\d\d-\d\d-\d\d) ~ (20\d\d-\d\d-\d\d), \d+일, 거래", step3).groups(),
        tx_count=int(find(r"\d+일, 거래 ([\d,]+)건", step3, "거래 수").replace(",", "")),
        upbit=upbit, first=first, locks=locks, arrived=arrived)

    # 화면에 적을 "조심해서 볼 점"이 자료와 맞는지
    small = [float(a["haircut_eth"]) for a in answers if a["found"]]
    weakest = min((a for a in answers if a["found"]), key=lambda a: float(a["haircut_eth"]))
    summary["weakest"] = dict(address=weakest["address"], eth=float(weakest["haircut_eth"]))
    seen_before = [r for r in split if r["kind"] == "나머지로 보냄"]
    summary["seen_before"] = dict(address=seen_before[0]["address"], eth=seen_before[0]["eth"])
    need(summary["verdict"] == "합격" and summary["passed"] == ["통과"] * 3, "판정")
    need(found == dict(haircut=14, fifo=14, poison=22) and summary["need_found"] == 13, "1. 찾은 수")
    need(short(weakest["address"]) == "0xa659…a3a9" and round(min(small), 2) == 0.28, "2. 가장 적게 도착한 주소")
    need(summary["weak"] == 7 and f"{summary['weak']}개는 고른 거래가 1,000건도 안 됨(가장 적은 것은 {min(r['picked_txs'] for r in control_rows)}건)" in step4, "3. 약한 비교 지갑")
    need(round(100 * int(sums["haircut"]["hop_wei"]) / total["haircut"]) == 68, "4. 열 번째에서 멈춘 비율")
    need(int(100 * int(sums["haircut"]["hub_wei"]) / total["haircut"]) == 27, "큰 주소 비율")
    need(len(seen_before) == 1 and seen_before[0]["address"] == order[0] and float(seen_before[0]["eth"]) == 0.001271 and not answers[0]["found"], "5. 먼저 본 답안지 주소")
    need(summary["wins"] == 20 and summary["need_wins"] == 19 and summary["tx_count"] == 159153124 and len(summary["branches"]) == 3 and len(locks) == 4, "비교 지갑, 거래 수, 잠금 기록")
    need(total["haircut"] == total["fifo"] == summary["stolen_eth"] * E, "6. haircut과 fifo 합계")

    by = {x["name"]: (x["found"], x["all"]) for x in arrived["by_exchange"]}
    need(by == {"Binance": (11, 12), "Huobi": (0, 3), "Switchain": (1, 1), "60cek": (1, 1), "LATOKEN": (1, 8)}, "거래소별 찾은 수")

    write_csv("sankey.csv", links)
    write_csv("not_drawn.csv", left)
    write_csv("stages.csv", stages)
    write_csv("answers.csv", answers)
    write_csv("controls.csv", control_rows)
    write_csv("first_split.csv", split)
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    size = sum(p.stat().st_size for p in OUT.iterdir())
    need(size <= 5_000_000, "5MB 이하")
    print(f"만든 파일 {len(list(OUT.iterdir()))}개, 모두 {size / 1000:.0f}KB")


if __name__ == "__main__":
    main()
