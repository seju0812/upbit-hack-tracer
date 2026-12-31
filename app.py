"""거래소 해킹 자금 추적기 화면. dashboard_data 폴더의 작은 자료만 읽음."""
import json
from html import escape
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

DATA = Path(__file__).parent / "dashboard_data"
INK, MUTED, LINE = "#333333", "#595959", "#e3e3e3"
COLOR = {"hub": "#257de0", "hop": "#f47230", "held": "#00b894", "rest": "#9c9c9c"}
NAME = {"hub": "큰 주소 도착", "hop": "열 번째에서 멈춤", "held": "머문 돈", "rest": "부스러기와 수수료"}
RULE = {"haircut": "섞인 비율만큼", "fifo": "먼저 들어온 돈부터", "poison": "전부 의심"}
RULE = {r: f"{name}({r})" for r, name in RULE.items()}      # 한국어 이름을 앞에

st.set_page_config(page_title="거래소 해킹 자금 추적기", layout="wide")
S = json.loads((DATA / "summary.json").read_text(encoding="utf-8"))
load = lambda name, **kw: pd.read_csv(DATA / name, **kw)
answers, controls, stages = load("answers.csv"), load("controls.csv"), load("stages.csv")
sankey, not_drawn, split = load("sankey.csv"), load("not_drawn.csv"), load("first_split.csv", dtype={"eth": str})

# ---------- 숫자와 글자 ----------
E = 10 ** 18
short = lambda a: f"{a[:6]}…{a[-4:]}"
num = lambda v: f"{v:,.0f}"
exact = lambda v: f"{float(v):,.6f}".rstrip("0").rstrip(".")
small = lambda v: num(v) if v >= 100 or v == 0 else f"{v:,.2f}"
wei = {r: {k: int(v) for k, v in S["wei"][r].items()} for r in S["wei"]}
part = {r: {"hub": w["hub"] / E, "hop": w["hop"] / E, "held": w["held"] / E, "rest": (w["dust"] + w["fee"]) / E} for r, w in wei.items()}
share = {r: {k: 100 * v / (wei[r]["total"] / E) for k, v in part[r].items()} for r in ("haircut", "fifo")}
margin = S["found"]["haircut"] - S["need_found"]
hub_pct, hop_pct = share["haircut"]["hub"], share["haircut"]["hop"]
BIG = f"큰 주소(거래 상대가 {S['hub_n']:,}곳 이상, 거래소 등)"      # 탭마다 처음 나올 때 쓰는 이름
VERDICT = f"판정: {S['verdict']}, 다만 답안지 찾기는 {margin}개 차이로 통과"
got, shared, relay = S["arrived"], S["arrived"]["shared"], S["arrived"]["relay"]
got_eth = int(got["total_wei"]) / E
place = {x["name"]: x for x in got["by_exchange"]}
weakest, before = S["weakest"], S["seen_before"]

CAUTIONS = [
    f"답안지 {S['answers']}개 중 {S['found']['haircut']}개를 찾아, 필요한 {S['need_found']}개를 {margin}개 차이로 넘었다.",
    f"그중 하나({weakest['address'][:10]}…{weakest['address'][-4:]})에는 약 {weakest['eth']:.2f} ETH만 도착했다.",
    f"찾은 {S['found']['haircut']}개에 도착한 돈을 단순히 더하면 약 {num(got_eth)} ETH로, 따라간 돈의 약 {100 * got_eth / S['stolen_eth']:.1f}%다. "
    "답안지를 찾았다는 것이 돈의 대부분을 찾았다는 뜻은 아니다. "
    f"{relay['exchange']}이 다른 답안지 주소 {relay['count']}개({relay['to']})로 약 {num(relay['eth'])} ETH를 보냈으므로 같은 돈이 두 번 더해진 부분이 있다.",
    f"찾은 주소가 한쪽에 몰려 있다. Binance는 {place['Binance']['all']}개 중 {place['Binance']['found']}개를 찾았지만 "
    f"Huobi는 {place['Huobi']['all']}개 중 하나도 못 찾았고 LATOKEN은 {place['LATOKEN']['all']}개 중 {place['LATOKEN']['found']}개만 찾았다.",
    f"찾은 {S['found']['haircut']}개에 돈을 보낸 주소는 서로 다른 {got['senders']}곳이지만, {shared['exchange']} {shared['count']}개는 {shared['address']} 한 곳에서만 "
    f"약 {shared['each']} ETH씩 받았고 다른 {relay['to']} {relay['count']}개는 답안지에 있는 {relay['exchange']}에서 받았다. "
    f"그래서 서로 독립된 증거 {S['found']['haircut']}개로 보기는 어렵다.",
    f"비교 지갑 {S['controls']}개 중 {S['weak']}개는 고른 거래가 {S['weak_limit']:,}건이 안 되는 약한 상대였다.",
    "비교 지갑은 해킹 돈이 닿은 주소를 뺀 뒤 골랐다. 그래서 답안지 주소와 덜 이어진 지갑이 뽑혀 비교가 쉬웠을 수 있다. 이 규칙은 시험 전에 정했고, 결과를 본 뒤 바꾸지 않았다.",
    f"{RULE['haircut']} 규칙으로 약 {hop_pct:.0f}%가 열 번째 지갑에서 멈췄다. 그 뒤는 이 시험으로 알 수 없다.",
    f"기준 숫자를 적은 뒤, 잠그기 전에 첫 지갑의 거래를 이미 확인했다. 그래서 세 갈래 금액은 새로 맞힌 것이 아니다. "
    f"답안지 주소 1개({before['eth']} ETH)도 그때 보였고, 그 거래는 부스러기 규칙 때문에 찾은 것으로 세지 않았다.",
    "기준 1은 코드가 돈을 잃지 않는지 보는 검사라서 통과하기 쉬운 기준이다.",
    f"답안지는 보안 회사 Sentinel Protocol의 2019년 주장이라 틀릴 수 있다. 주소 {S['answers']}개는 AI 읽기 도구로 글의 저장본(2026년 10월 19일)을 "
    "두 번 읽어 서로 대조했고, 12개는 주소의 오타 검사(체크섬)도 통과했다. 사람이 원문을 보며 대조하지는 않았다.",
    "계약 안에서 옮겨진 돈과 채굴 보상은 자료에 없다.",
    "이 프로젝트의 코드와 글은 AI(Claude)의 도움을 받아 만들었다.",
]
SOURCES = [
    ("거래 자료", "https://registry.opendata.aws/aws-public-blockchain/"),
    ("답안지", "https://medium.com/sentinel-protocol/identifying-exchanges-affected-by-stolen-upbit-eth-41e6e5db6962"),
    ("첫 갈래 대조", "https://bitquery.io/blog/upbit-hack-crypto-money-laundering"),
    ("추적 규칙", "https://arxiv.org/pdf/1906.05754"),
    ("북한 소행이라는 경찰 발표(보도)", "https://www.theblock.co/post/327555/north-korea-stole-342k-eth-in-2019-upbit-hack"),
]

# ---------- 모양 ----------
st.html(f"""<style>
.block-container {{max-width: 1080px; padding-top: 2.5rem;}}
.stApp, .stApp p, .stApp li {{color: {INK}; word-break: keep-all; overflow-wrap: anywhere;}}
h1 {{font-size: clamp(1.55rem, 5vw, 2.4rem) !important; word-break: keep-all;}}
h2 {{font-size: 1.45rem !important; word-break: keep-all;}} h3 {{font-size: 1.15rem !important; word-break: keep-all;}}
[data-baseweb="tab-list"], [role="tablist"] {{flex-wrap: wrap; row-gap: 2px;}}
.note {{border-left: 4px solid {INK}; background: #f5f5f5; padding: .7rem 1rem; line-height: 1.6; word-break: keep-all;}}
.cards {{display: flex; flex-wrap: wrap; gap: 12px;}}
.card {{flex: 1 1 220px; border: 1px solid {LINE}; border-radius: 8px; padding: .9rem 1.1rem; word-break: keep-all;}}
.card b {{display: block; font-size: 1.75rem; line-height: 1.3;}} .card span {{color: {MUTED}; font-size: .92rem;}}
.big {{font-size: 1.15rem; font-weight: 700; line-height: 1.5; word-break: keep-all;}}
.t {{width: 100%; border-collapse: collapse; font-size: .92rem;}}
.t th {{text-align: left; color: {MUTED}; font-weight: 600; border-bottom: 1px solid #bbb; padding: 6px 8px; word-break: keep-all; overflow-wrap: normal;}}
.t td {{border-bottom: 1px solid {LINE}; padding: 6px 8px; vertical-align: top; word-break: keep-all; overflow-wrap: normal;}}
.t .n, .t .w {{white-space: nowrap;}} .t .n {{text-align: right; font-variant-numeric: tabular-nums;}} .t th.n {{white-space: normal;}} .t .a {{font-family: monospace; font-size: .82rem; word-break: break-all;}}
.scroll {{overflow-x: auto;}} .wide .t {{min-width: 780px;}} .wide .t .a {{white-space: nowrap;}}
.dot {{display: inline-block; width: 12px; height: 12px; border-radius: 2px; margin-right: 6px; vertical-align: -1px;}}
.s {{display: inline-block; padding-left: 18px; text-indent: -18px;}}
@media (max-width: 640px) {{
  .block-container {{padding-left: .9rem; padding-right: .9rem;}}
  .t {{font-size: .8rem;}} .t th, .t td {{padding: 5px 4px;}} .t .a {{font-size: .7rem;}}
}}
.st-key-flow {{overflow-x: auto;}}
[data-testid="stCaptionContainer"], [data-testid="stCaptionContainer"] p {{color: {MUTED} !important; opacity: 1 !important;}}
</style>""")


def table(head, rows, kinds, wide=False):
    """kinds: 칸마다 n(숫자), a(주소), w(줄을 바꾸지 않는 짧은 글), 빈 글자(보통). wide: 좁은 화면에서 옆으로 밀어 봄."""
    cell = lambda tag, v, k: f"<{tag} class='{k}'>{v}</{tag}>"
    st.html(f"<div class='scroll{' wide' if wide else ''}'><table class='t'><tr>" + "".join(cell("th", h, k if k == "n" else "") for h, k in zip(head, kinds)) + "</tr>"
            + "".join("<tr>" + "".join(cell("td", v, k) for v, k in zip(r, kinds)) + "</tr>" for r in rows) + "</table></div>")


def swatch(k):
    return f"<span class='s'><span class='dot' style='background:{COLOR[k]}'></span>{NAME[k]}</span>"


def draw(fig, height, **layout):
    margin = layout.pop("margin", dict(l=8, r=8, t=8, b=8))
    fig.update_layout(height=height, margin=margin, paper_bgcolor="white", plot_bgcolor="white", showlegend=False,
                      font=dict(color=INK, size=13, family="sans-serif"), hoverlabel=dict(bgcolor="white", font_color=INK), **layout)
    st.plotly_chart(fig, theme=None, width="stretch", config={"displayModeBar": False})


def cautions():
    st.markdown("\n".join(f"{i}. {c}" for i, c in enumerate(CAUTIONS, 1)))


def stacked_bars():
    """가로 누적 막대 두 줄. 넓은 칸만 이름과 숫자를 막대 위에 적음."""
    fig = go.Figure()
    for y, r in ((1, "haircut"), (0, "fifo")):
        left = 0
        fig.add_annotation(x=0, y=y + .56, text=f"<b>{RULE[r]}</b>", showarrow=False, xanchor="left", yanchor="bottom", font_size=14)
        for k in COLOR:
            v, p = part[r][k], share[r][k]
            fig.add_bar(x=[p], y=[y], base=left, width=.26, orientation="h", marker=dict(color=COLOR[k], line=dict(color="white", width=1.5)),
                        hovertemplate=f"{NAME[k]}<br>{num(v)} ETH ({p:.2f}%)<extra></extra>")
            if p >= 15:
                fig.add_annotation(x=left + p / 2, y=y + .16, text=f"{NAME[k]}<br>{num(v)} ETH<br>{p:.1f}%", showarrow=False, yanchor="bottom", font_size=12)
            left += p
    draw(fig, 340, barmode="overlay", xaxis=dict(visible=False, range=[0, 100], fixedrange=True), yaxis=dict(visible=False, range=[-.2, 1.8], fixedrange=True))


def flow_chart(rows, height, key, columns):
    """흐름 그림. 좁은 화면에서는 옆으로 밀어서 봄."""
    ends = pd.concat([rows[[f"{s}", f"{s}_name", f"{s}_kind", "level"]].set_axis(["id", "name", "kind", "level"], axis=1).assign(col=rows.level + (s == "target"))
                      for s in ("source", "target")]).drop_duplicates("id").sort_values("id")
    tone = {"hub": COLOR["hub"], "hop": COLOR["hop"], "mid": "#4a4a4a"}
    soft = {"hub": "rgba(37,125,224,.40)", "hop": "rgba(244,114,48,.40)", "mid": "rgba(74,74,74,.16)"}
    fig = go.Figure(go.Sankey(
        arrangement="snap", textfont=dict(color=INK, size=12, shadow="none"),
        # align="left": 돈이 멈춘 지갑도 맨 오른쪽으로 밀지 않고 제 단계 자리에 둠
        node=dict(align="left", label=list(ends.name), color=[tone[k] for k in ends.kind], pad=14, thickness=12, line_width=0, hovertemplate="%{label}<br>%{value:,.0f} ETH<extra></extra>"),
        link=dict(source=rows.source, target=rows.target, value=rows.eth, color=[soft[k] for k in rows.target_kind],
                  customdata=[f"{small(e)} ETH" + (f" (흐름 {n}개 묶음)" if n > 1 else "") for e, n in zip(rows.eth, rows.flows)],
                  hovertemplate="%{source.label} → %{target.label}<br>%{customdata}<extra></extra>")))
    st.html(f"<style>.st-key-{key} [data-testid='stPlotlyChart'], .st-key-{key} [data-testid='stElementContainer'], .st-key-{key} [data-testid='stFullScreenFrame'] "
            f"{{min-width: {max(680, 180 * columns)}px;}}</style>")
    with st.container(key=key):
        draw(fig, height, margin=dict(l=8, r=8, t=16, b=16), font_size=12)


# ---------- 화면 ----------
st.title("거래소 해킹 자금 추적기")
st.markdown("업비트(2019)와 바이비트(2025)에서 도난당한 이더가 어디까지 갔는지 공개 장부로 따라간 기록")
st.html("<div class='note'><b>여기 나온 주소의 주인이 범인이라는 뜻이 아니다.</b> 장부에는 도난이라는 표시가 없고, 규칙으로 계산한 추정이다.</div>")
tabs = st.tabs(["한눈에", "돈의 길", "규칙을 바꾸면", "시험 결과", "방법과 한계", "두 번째 사건: 바이비트", "다른 시험: 싼 코인"])

with tabs[0]:
    st.markdown("앞의 다섯 탭은 2019년 업비트 사건이고, 바이비트는 여섯 번째 탭에 있다.")
    st.html(f"""<div class='cards'>
      <div class='card'><span>따라간 돈</span><b>{S['stolen_eth']:,} ETH</b><span>ETH는 이더리움의 돈 단위</span></div>
      <div class='card'><span>답안지 {S['answers']}개 중</span><b>{S['found']['haircut']}개 찾음</b><span>필요 {S['need_found']}개</span></div>
      <div class='card'><span>비교 지갑 {S['controls']}개 중</span><b>{S['wins']}개보다 많이 찾음</b><span>필요 {S['need_wins']}개</span><br><span>답안지 주소를 해킹 쪽이 더 많이 찾은 수</span></div></div>""")
    st.html(f"<div class='big'>{VERDICT}</div>")
    st.markdown("**답안지**는 보안 회사가 2019년에 훔친 돈이 닿았다고 주장한 거래소 주소 목록이고, "
                "**비교 지갑**은 같은 때 큰돈을 받은 다른 지갑이다. 해킹 돈을 따라갈 때 답안지 주소가 더 많이 나오면 우연일 가능성이 줄어든다.")
    st.header("돈은 어디서 멈췄을까?")
    st.html(f"<div class='big'>{hub_pct:.1f}%는 거래 상대가 {S['hub_n']:,}곳 이상인 큰 주소(거래소 등)에 닿았고, {hop_pct:.1f}%는 열 번째 지갑까지 가서 추적을 멈췄다</div>")
    st.caption(f"{RULE['haircut']} 기준이다. 아래 두 줄은 섞인 돈을 나누는 규칙이 다르다.")
    stacked_bars()
    meaning = {"hub": f"거래 상대가 {S['hub_n']:,}곳 이상인 주소. 거래소처럼 여러 사람의 돈이 섞였을 수 있어 더 따라가지 않았다.",
               "hop": f"첫 지갑에서 {S['max_hop']}번 옮겨진 지갑. 미리 정한 대로 여기서 추적을 멈췄다.",
               "held": f"자료가 끝나는 {S['period'][1]}까지 그 지갑에 남아 있던 돈. 계약에 들어가 더 볼 수 없는 돈도 포함한다.",
               "rest": f"한 번에 {S['min_eth']} ETH보다 적게 옮겨져 그만 따라간 돈과 거래 수수료."}
    amount = lambda r, k: f"{small(part[r][k])} ETH<br>{share[r][k]:.{1 if share[r][k] >= 1 else 2}f}%"
    table(["멈춘 곳", "뜻", *(RULE[r].replace("(", "<wbr>(") for r in ("haircut", "fifo"))], [[swatch(k), meaning[k], amount("haircut", k), amount("fifo", k)] for k in COLOR], ["", "", "n", "n"])
    st.header("조심해서 볼 점")
    cautions()

with tabs[1]:
    st.header("돈이 옮겨간 길")
    a, b = st.columns(2)
    rule = a.radio("섞인 돈을 나누는 규칙", ["haircut", "fifo"], format_func=RULE.get, horizontal=True)
    depth = b.slider("몇 번째 지갑까지 볼까?", 1, S["max_hop"], 3)
    rows = sankey[(sankey.rule == rule) & (sankey.depth == depth)]
    st.markdown(f"단계마다 금액이 큰 흐름부터 골라 모두 {int(rows.single.sum())}개를 그렸고, 나머지는 '그 외'로 묶었다. "
                "선이 굵을수록 큰 금액이고, 선이나 칸에 손을 대면 금액이 나온다.")
    st.html(" &nbsp; ".join(f"<span class='s'><span class='dot' style='background:{c}'></span>{n}</span>" for c, n in
                            ((COLOR["hub"], BIG), (COLOR["hop"], NAME["hop"]), ("#4a4a4a", "계속 따라간 지갑"))))
    st.caption("그림이 화면보다 넓으면 옆으로 밀어서 볼 수 있다.")
    flow_chart(rows, 430 + 22 * depth, "flow", depth + 2)
    gone = not_drawn[(not_drawn.rule == rule) & (not_drawn.depth == depth)].iloc[0]
    st.markdown(f"**그림에 넣지 않은 흐름:** 앞 단계나 같은 단계로 되돌아간 거래 {gone.back_txs:,}건({small(gone.back_eth)} ETH), "
                f"단계를 건너뛴 거래 {gone.skip_txs:,}건({small(gone.skip_eth)} ETH).")
    st.markdown("같은 돈이 여러 번 옮겨지면 금액이 겹칠 수 있다. 그래서 단계별 금액을 모두 더해 피해액으로 보면 안 된다.")

    st.header("단계마다 멈춘 돈")
    st.markdown("몇 번째 지갑에서 돈이 멈췄는지 보여준다. 0은 첫 지갑이다.")
    st.html(" &nbsp; ".join(swatch(k) for k in ("hub", "hop", "held")))
    one = stages[stages.rule == rule]
    fig = go.Figure([go.Bar(x=one.hop, y=one[f"{k}_eth"], marker=dict(color=COLOR[k], line_width=0),
                            customdata=[small(v) for v in one[f"{k}_eth"]], hovertemplate=f"%{{x}}번째 지갑<br>{NAME[k]} %{{customdata}} ETH<extra></extra>")
                     for k in ("hub", "hop", "held")])
    draw(fig, 340, barmode="stack", bargap=.3, margin=dict(l=8, r=8, t=30, b=8),
         xaxis=dict(title="몇 번째 지갑", dtick=1, fixedrange=True, automargin=True),
         yaxis=dict(title=dict(text=""), gridcolor=LINE, tickformat=",", fixedrange=True, automargin=True),
         annotations=[dict(x=0, y=1.09, xref="paper", yref="paper", text="ETH", showarrow=False, xanchor="left")])
    with st.expander("표로 보기"):
        table(["지갑", NAME["hub"], NAME["hop"], NAME["held"]],
              [[f"{r.hop}번째", *(small(v) for v in (r.hub_eth, r.hop_eth, r.held_eth))] for r in one.itertuples()], ["", "n", "n", "n"])

    st.header("첫 지갑은 어디로 보냈을까?")
    st.caption("2019년 11월 27~28일(UTC) 거래. 장부에 적힌 금액 그대로다.")
    get = lambda k: split[split.kind == k].reset_index(drop=True)
    came, out, rest, back = map(get, ["업비트에서 받음", "갈래로 보냄", "나머지로 보냄", "되돌려 받음"])
    names = [f"업비트 지갑<br>{short(S['upbit'])}", f"첫 지갑<br>{short(S['first'])}<br>받은 돈 {exact(came.eth[0])} ETH",
             *(f"갈래 {i + 1}<br>{x}<br>{exact(v)} ETH" for i, (x, v) in enumerate(zip(out.address, out.eth)))]
    fig = go.Figure(go.Sankey(
        arrangement="fixed", textfont=dict(color=INK, size=11, shadow="none"), node=dict(label=names, color="#4a4a4a", pad=50, thickness=12, line_width=0, hoverinfo="skip",
                                       x=[.01, .37, .99, .99, .99], y=[.5, .5, .15, .5, .85]),
        link=dict(source=[0, 1, 1, 1], target=[1, 2, 3, 4], value=[float(came.eth[0]), *out.eth.astype(float)], color="rgba(74,74,74,.16)",
                  customdata=[exact(came.eth[0]), *map(exact, out.eth)], hovertemplate="%{customdata} ETH<extra></extra>")))
    draw(fig, 380, margin=dict(l=8, r=8, t=16, b=16))
    st.markdown(f"세 갈래를 더하면 {exact(out.eth.astype(float).sum())} ETH로 받은 돈보다 많다. "
                f"세 곳이 {exact(back.eth[0])} ETH씩 되돌려준 돈이 다시 나가면서 두 번 세어졌기 때문이다.")
    table(["이름", "주소", "거래", "ETH"],
          [[f"갈래 {i + 1}", x.address, x.txs, exact(x.eth)] for i, x in enumerate(out.itertuples())]
          + [["나머지 (그림에는 없음)", x.address, x.txs, exact(x.eth)] for x in rest.itertuples()]
          + [[f"갈래 {i + 1}에서 되돌아옴 (그림에는 없음)", x.address, x.txs, exact(x.eth)] for i, x in enumerate(back.itertuples())], ["", "a", "n", "n"])
    st.caption(f"업비트 지갑 {S['upbit']} / 첫 지갑 {S['first']}")

with tabs[2]:
    st.header("규칙을 바꾸면 결과도 바뀔까?")
    st.markdown("훔친 돈이 다른 돈과 섞이면, 그다음에 나가는 돈 중 얼마가 훔친 돈인지 정해야 한다. 정답이 없어서 세 규칙으로 계산했다.")
    table(["규칙", "뜻"], [
        [f"<b>{RULE['poison']}</b>", "훔친 돈이 한 번이라도 닿은 지갑에서 그 뒤 나가는 돈은 모두 훔친 돈으로 본다."],
        [f"<b>{RULE['haircut']}</b>", "지갑 속 훔친 돈이 절반이면, 나가는 돈도 절반을 훔친 돈으로 본다."],
        [f"<b>{RULE['fifo']}</b>", "지갑에 먼저 들어온 돈이 먼저 나간다고 본다."]], ["", ""])
    st.subheader(f"{BIG}에 도착한 돈")
    hubs = {r: part[r]["hub"] for r in ("haircut", "fifo")}
    top = max(hubs.values())
    fig = go.Figure(go.Bar(x=list(hubs.values()), y=[1, 0], orientation="h", width=.34, marker_color=COLOR["hub"], hoverinfo="skip"))
    for y, (r, v) in zip((1, 0), hubs.items()):
        fig.add_annotation(x=0, y=y + .2, text=f"<b>{RULE[r]}</b> &nbsp;{num(v)} ETH ({share[r]['hub']:.1f}%)", showarrow=False, xanchor="left", yanchor="bottom", font_size=14)
    draw(fig, 210, xaxis=dict(visible=False, range=[0, top * 1.02], fixedrange=True), yaxis=dict(visible=False, range=[-.25, 1.6], fixedrange=True))
    gap = abs(hubs["haircut"] - hubs["fifo"])
    st.html(f"<div class='big'>두 규칙의 차이: {num(gap)} ETH (따라간 돈의 {100 * gap / S['stolen_eth']:.1f}%)</div>")
    st.subheader("세 규칙이 닿은 곳")
    table(["규칙", "닿은 주소 수", f"답안지 {S['answers']}개 중 찾은 수"], [[RULE[r], f"{S['touched'][r]:,}개", f"{S['found'][r]}개"] for r in ("poison", "haircut", "fifo")], ["", "n", "n"])
    st.markdown(f"{RULE['poison']} 규칙은 같은 돈을 여러 번 세어 합계가 약 {round(wei['poison']['total'] / E / 10000)}만 ETH로 불어난다. "
                f"훔친 돈은 {S['stolen_eth']:,} ETH이므로 이 합계는 피해액이 아니다. 그래서 금액은 비교하지 않고 닿은 주소 수와 찾은 수만 비교했다.")

with tabs[3]:
    st.header("시험 결과")
    st.html(f"<div class='big'>{VERDICT}</div>")
    st.caption(f"진짜 시험은 한 번만 했다. 공개한 때는 {S['published']}다.")
    mark = [("✓ " if p == "통과" else "✗ ") + p for p in S["passed"]]
    table(["기준", "필요한 값", "나온 값", "결과"], [
        ["1. 돈이 새지 않았나", f"{RULE['haircut']}과 {RULE['fifo']} 합계가 각각 {S['stolen_eth']:,} ETH와 0.1% 안",
         "<br>".join(f"{RULE[r]} {exact(wei[r]['total'] / E)} ETH" for r in ("haircut", "fifo")), mark[0]],
        ["2. 알려진 길을 찾았나", " / ".join(f"{x['want']:,}" for x in S["branches"]) + f" ETH와 각각 1 ETH 안, 답안지 {S['need_found']}개 이상",
         " / ".join(exact(x["eth"]) for x in S["branches"]) + f" ETH, 답안지 {S['found']['haircut']}개", mark[1]],
        ["3. 아무나 의심하지 않았나", f"비교 지갑 {S['controls']}개 중 {S['need_wins']}개 이상에서 해킹 쪽이 더 많이 찾음", f"{S['wins']}개", mark[2]]], ["", "", "", "w"])

    st.header("해킹 쪽과 비교 지갑이 찾은 수")
    st.markdown(f"점이 오른쪽에 있을수록 답안지 주소를 많이 찾은 것이다. 속이 빈 네모는 고른 거래가 {S['weak_limit']:,}건이 안 되는 약한 상대다. "
                "돈이 거의 퍼지지 않아 답안지 주소를 찾기 어려웠다.")
    names = ["<b>해킹 쪽</b>"] + [f"비교 {r.no}" + (" (약함)" if r.weak else "") for r in controls.itertuples()]
    xs = [S["found"]["haircut"], *controls.found]
    shape = ["circle"] + ["square-open" if w else "circle" for w in controls.weak]
    fig = go.Figure(go.Scatter(x=xs, y=names, mode="markers+text", text=[f"{x}개" for x in xs], textposition="middle right", cliponaxis=False,
                               marker=dict(color=INK, opacity=1, size=[14] + [9] * len(controls), symbol=shape, line=dict(width=2, color=INK)),
                               customdata=["" for _ in xs[:1]] + [f"고른 거래 {n:,}건" for n in controls.picked_txs], hovertemplate="%{y}: %{x}개<br>%{customdata}<extra></extra>"))
    draw(fig, 620, margin=dict(l=8, r=30, t=8, b=8), yaxis=dict(autorange="reversed", automargin=True, fixedrange=True, showgrid=True, gridcolor="#f0f0f0", dtick=1),
         xaxis=dict(range=[-.5, max(xs) + 1.5], title="찾은 답안지 주소 수", gridcolor=LINE, zeroline=False, dtick=5, fixedrange=True, automargin=True))

    st.header(f"답안지 {S['answers']}개")
    st.markdown("**거래소별 찾은 수:** " + ", ".join(f"{x['name']} {x['all']}개 중 {x['found']}개" for x in got["by_exchange"]))
    st.caption(f"거래소 이름은 Sentinel Protocol이 2019년에 주장한 이름이다. 금액, 단계, 보낸 곳은 {RULE['haircut']} 기준이다. '몇 번째 지갑'은 첫 지갑에서 옮겨진 횟수다. "
               "'보낸 곳'은 그 주소에 훔친 돈을 바로 보낸 주소다. 표가 화면보다 넓으면 옆으로 밀어서 볼 수 있다.")
    low = S["weakest"]["address"]
    table(["거래소", "주소", "도착 ETH", "몇 번째 지갑", "보낸 곳", "결과"],
          [[escape(r.exchange), r.address, small(r.haircut_eth) + ("<br>아주 적음" if r.address == low else "") if r.found else "-",
            f"{int(r.haircut_hop)}번째" if r.found else "-", r.sent_from if r.found else "-", "✓ 찾음" if r.found else "✗ 못 찾음"] for r in answers.itertuples()], ["w", "a", "n", "n", "w", "w"], wide=True)

with tabs[4]:
    st.header("시험을 한 순서")
    st.caption("한국 시간, 2026-12-30")
    st.markdown("\n".join(f"{i}. {x}" for i, x in enumerate([
        "00:11 기준 숫자를 설계도에 적음", "00:53 첫 지갑의 거래를 확인함", "00:56 기준을 잠금", "01:26까지 추적 코드를 가짜 자료로 처음 검사함", "01:27 멈추는 규칙을 잠금",
        "진짜 추적 전까지 빈칸을 채우는 세부 규칙을 더하고, 가짜 자료로 다시 검사함",
        f"{S['locks'][-1]['time'][11:16]} 코드와 규칙을 잠금", f"{S['published'][11:16]} 진짜 시험 한 번의 결과를 공개함"], 1)))
    st.markdown("00:11, 00:53, 00:56, 01:27의 근거는 여기 공개한 파일이 아니라, 공개하지 않은 설계도의 수정 기록과 작업 대화 기록에 있다. 그래서 밖에서 직접 확인할 수는 없다. 00:53은 AI(Claude)가 첫 지갑을 먼저 확인한 때이고, 내 컴퓨터에서 같은 거래의 표를 만든 때는 00:58이다.")
    st.markdown(f"01:26의 근거는 공개하지 않은 작업 기록에 있다. {S['locks'][-1]['time'][11:16]}의 근거는 lock.txt에, {S['published'][11:16]}의 근거는 verdict.md에 있다.")
    st.markdown("기준 숫자는 첫 지갑의 거래를 보기 전에 적었다. 멈추는 규칙은 첫 지갑을 본 뒤, 그다음 지갑을 보기 전에 정했다.")
    st.header("추적을 멈추는 규칙 3개")
    st.markdown(f"1. **{BIG}**: 여기에 도착하면 멈춘다.\n"
                f"2. **열 번째**: 첫 지갑에서 {S['max_hop']}번 옮겨진 지갑에 도착하면 멈춘다.\n"
                f"3. **부스러기**: 한 번에 옮겨진 훔친 돈이 {S['min_eth']} ETH보다 적으면 그만 따라간다.")
    st.header("쓴 자료")
    st.markdown(f"이더리움 공개 장부의 {S['period'][0]} ~ {S['period'][1]} ({S['days']}일), 거래 {S['tx_count']:,}건")
    st.header("잠근 코드의 지문(sha256)")
    st.markdown("파일이 한 글자라도 바뀌면 지문이 완전히 달라진다. 시험 전에 적어 두면, 결과를 보고 코드나 규칙을 고치지 않았는지 확인할 수 있다.")
    table(["파일", "지문"], [[x["file"], x["sha256"]] for x in S["locks"]], ["", "a"])
    st.caption(f"잠근 때: {S['locks'][-1]['time']}")
    st.header("조심해서 볼 점")
    cautions()
    st.header("출처")
    st.markdown("\n".join(f"- {n}: [{u}]({u})" for n, u in SOURCES))

# ---------- 두 번째 사건: 바이비트 ----------
with tabs[5]:
    B = json.loads((DATA / "bybit" / "summary.json").read_text(encoding="utf-8"))
    steps = load("bybit/hops.csv")
    two = lambda w: f"{int(w) / E:,.2f}"
    bw = {k: int(v) for k, v in B["wei"].items()}
    b_part = {"hub": bw["hub"] / E, "hop": bw["hop"] / E, "held": bw["held"] / E, "rest": (bw["dust"] + bw["fee"]) / E}
    b_share = {k: 100 * v / (bw["total"] / E) for k, v in b_part.items()}
    b_name = {"hub": "큰 주소 도착", "hop": "열 번에서 멈춤", "held": "지갑에 머묾", "rest": "나머지(작아서 멈춤과 수수료)"}
    hour = lambda t: t.split()[1]

    st.header("바이비트에서도 통했을까?")
    st.html("<div class='big'>업비트에서 만든 방법을 2025년 바이비트 해킹에 한 번 써 봤고, 미리 정한 기준 3개를 모두 통과했다.</div>"
            "<div class='big' style='margin-top:.6rem'>다만 답안지도 돈의 흐름을 따라가 만든 목록일 수 있어서, 많이 겹치는 것이 추적이 정확하다는 증명은 아니다.</div>")
    st.markdown("**답안지**는 바이비트가 안내한 해킹 주소 목록이고, **비교 지갑**은 같은 때 큰돈을 받은 다른 지갑이다. "
                "**이더**(ETH)는 이더리움의 돈 단위다.")

    st.header("미리 정한 기준 3개")
    mark = [("✓ " if x == "통과" else "✗ ") + x for x in B["passed"]]
    st.html(f"""<style>.st-key-bybit .card b {{font-size: 1.5rem;}} .st-key-bybit .card p {{margin: .5rem 0 0; font-size: .95rem; line-height: 1.55;}}
      .st-key-bybit .card .weak {{border-top: 1px solid {LINE}; padding-top: .5rem;}}</style>""")
    with st.container(key="bybit"):
        st.html(f"""<div class='cards'>
      <div class='card'><span>기준 1. 돈의 합계 · {mark[0]}</span><b>{two(bw['total'])} 이더</b>
        <p class='weak'><strong>약점:</strong> 계산이 새지 않았다는 뜻이지, 길이 맞다는 뜻은 아니다.</p>
        <p>출발한 돈은 {two(B['start_wei'])} 이더다. 약 {round(int(B['overlap_wei']) / E)} 이더는 겹친 돈을 한 번만 세서 빠졌다.</p></div>
      <div class='card'><span>기준 2. 답안지 · {mark[1]}</span><b>{B['left']:,}개 중 {B['found']:,}개 찾음 ({100 * B['found'] / B['left']:.1f}%)</b>
        <p class='weak'><strong>약점:</strong> 답안지를 어떻게 만들었는지 확인하지 못했다. 찾은 것 중 {B['found_starts']}개는 출발 지갑이라 저절로 찾은 것이다.</p>
        <p>필요한 수는 {B['need']:,}개였다. 출발 지갑에서 처음 나뉜 {B['branch_total']}갈래의 금액도 모두 맞았다.</p></div>
      <div class='card'><span>기준 3. 비교 지갑 · {mark[2]}</span><b>비교 지갑 {B['controls']}개 모두보다 많이 찾음</b>
        <p class='weak'><strong>약점:</strong> 비교 지갑이 찾은 수가 {'모두 0개' if not any(B['control_found']) else '0개가 아닌 것도 있'}이고 {B['weak']}개는 거래가 {B['weak_limit']:,}건이 안 되는 약한 상대라, 쉬운 비교였을 수 있다.</p>
        <p>필요한 수는 {B['need_wins']}개였다.</p></div></div>""")

    st.header("돈은 어디에서 멈췄나")
    st.html(f"<div class='big'>큰 주소에 닿은 돈: 바이비트 약 {b_share['hub']:.0f}%, 업비트 {share['haircut']['hub']:.1f}%</div>")
    st.markdown(f"**큰 주소**는 거래 상대가 {S['hub_n']:,}곳 이상인 주소다. 거래소처럼 여러 사람의 돈이 섞였을 수 있어 여기서 멈춘다. "
                f"두 사건 모두 {RULE['haircut']} 규칙으로 계산했다. 섞인 돈이 나갈 때 훔친 돈도 섞인 비율만큼 나간다고 보는 규칙이다. "
                "열 번에서 멈춤은 출발 지갑에서 열 번 옮겨진 지갑에 도착해 더 따라가지 않았다는 뜻이다.")
    st.html(" &nbsp; ".join(f"<span class='s'><span class='dot' style='background:{COLOR[k]}'></span>{n}</span>" for k, n in b_name.items()))
    fig = go.Figure()
    for y, name, parts, shares in ((1, "업비트 (2019년)", part["haircut"], share["haircut"]), (0, "바이비트 (2025년)", b_part, b_share)):
        left = 0
        fig.add_annotation(x=0, y=y + .2, text=f"<b>{name}</b>", showarrow=False, xanchor="left", yanchor="bottom", font_size=14)
        for k in COLOR:
            v = shares[k]
            fig.add_bar(x=[v], y=[y], base=left, width=.34, orientation="h", marker=dict(color=COLOR[k], line=dict(color="white", width=1.5)),
                        hovertemplate=f"{name}<br>{b_name[k]}<br>{small(parts[k])} 이더 ({v:.2f}%)<extra></extra>")
            left += v
    draw(fig, 220, barmode="overlay", xaxis=dict(visible=False, range=[0, 100.5], fixedrange=True), yaxis=dict(visible=False, range=[-.25, 1.55], fixedrange=True))
    first_day, last_day = map(pd.Timestamp, B["period"])
    st.markdown(f"두 사건은 자료 기간이 다르다. 업비트는 {S['days']}일, 바이비트는 {(last_day - first_day).days + 1}일이다. "
                "큰 주소인지도 그 기간의 거래 상대 수로 정했고, "
                f"바이비트의 '지갑에 머묾'은 {last_day.year}년 {last_day.month}월 {last_day.day}일까지의 모습이다. "
                "그래서 두 비율의 차이가 모두 해커의 행동 차이라고 말할 수는 없다.")
    cell = lambda p, q, k: f"{q[k]:.{1 if q[k] >= 1 else 2}f}%<br>{small(p[k])} 이더"
    table(["멈춘 곳", "업비트", "바이비트"], [[f"<span class='s'><span class='dot' style='background:{COLOR[k]}'></span>{b_name[k]}</span>",
                                      cell(part["haircut"], share["haircut"], k), cell(b_part, b_share, k)] for k in COLOR], ["", "n", "n"])
    st.html("<div class='big'>큰 주소 뒤로 돈이 어디로 갔는지는 이 방법으로 알 수 없다.</div>")

    st.header("답안지 주소를 몇 번째 지갑에서 찾았나")
    st.markdown(f"0번째는 출발 지갑이고, 돈이 한 번 옮겨질 때마다 1씩 늘어난다. 막대를 모두 더하면 {steps.found.sum():,}개다. "
                f"1번째가 {steps.found[1]}개뿐인 것은 처음 나뉜 {B['branch_total']}곳을 답안지에서 미리 뺐기 때문이다.")
    fig = go.Figure(go.Bar(x=steps.hop, y=steps.found, marker=dict(color="#4a4a4a", line_width=0), text=[f"{n:,}" for n in steps.found], textposition="outside",
                           textangle=0, textfont_size=11, constraintext="none", cliponaxis=False, hovertemplate="%{x}번째 지갑<br>%{y:,}개<extra></extra>"))
    draw(fig, 340, bargap=.3, margin=dict(l=8, r=8, t=30, b=8), xaxis=dict(title="몇 번째 지갑", dtick=1, fixedrange=True, automargin=True),
         yaxis=dict(visible=False, fixedrange=True, range=[0, steps.found.max() * 1.1]),
         annotations=[dict(x=0, y=1.09, xref="paper", yref="paper", text="찾은 주소 수", showarrow=False, xanchor="left")])

    st.header("우리가 너무 넓게 찾았나")
    st.html(f"""<div class='cards'>
      <div class='card'><span>돈이 닿은 주소 {B['touched']:,}개 중</span><b>{B['touched_answers']:,}개 ({100 * B['touched_answers'] / B['touched']:.1f}%)</b><span>빼기 전 답안지에 있다</span></div>
      <div class='card' style='display:flex;align-items:center'><div>답안지가 비슷한 방법으로 만들어졌다면 당연히 높게 나온다.</div></div></div>""")

    st.header(f"못 찾은 {B['missed']:,}개")
    st.markdown(f"- {B['never_received']:,}개는 이 기간에 이더를 직접 받은 적이 없다.\n"
                f"- {B['missed'] - B['never_received']:,}개는 이더를 직접 받았는데도 놓쳤다. 이유는 아직 모른다.")

    st.header("규칙과 시각")
    st.caption(f"한국 시간, {B['published'].split()[0]}. 잠근다는 것은 결과를 보기 전에 정해 두고 바꾸지 않는다는 뜻이다.")
    table(["한 일", "시각"], [["기준을 잠금", hour(B["criteria_locked"])], ["코드와 규칙을 잠금", hour(B["code_locked"])], ["결과를 공개함", hour(B["published"])]], ["", "n"])
    st.markdown(f"기준을 잠근 {hour(B['criteria_locked'])}의 근거는 공개하지 않은 작업 기록에 있다. 나머지 두 시각은 내 컴퓨터가 남긴 기록이다.")
    st.markdown(f"**업비트 때와 달라진 규칙**\n"
                "- 출발이 한 곳이 아니라 두 곳이다. 둘째 지갑에는 훔친 다른 코인을 바꾼 이더가 세 번에 나뉘어 들어왔다.\n"
                f"- 확인한 첫 갈래가 {len(S['branches'])}곳에서 {B['branch_total']}곳으로 바뀌었다.\n"
                f"- 처음 나뉜 {B['branch_total']}곳은 답안지에서 뺐다.\n"
                f"- 이 기간({B['period'][0]} ~ {B['period'][1]}) 거래에 안 나오는 주소도 답안지에서 뺐다. 그래서 {B['answers']:,}개가 {B['left']:,}개로 줄었다.\n"
                "- 비교 지갑을 고를 때, 해킹 돈이 닿았다는 이유로는 빼지 않았다.")
    st.markdown(f"멈추는 규칙과 합격선(답안지의 절반 넘게, 비교 지갑 {B['controls']}개 중 {B['need_wins']}개 이상)은 업비트와 같다.")

    st.header("나머지 한계")
    st.markdown("- 컨트랙트(자동으로 움직이는 프로그램) 안쪽 이동, 다른 코인, 다른 체인(다른 장부)은 못 따라간다.\n"
                "- blob 수수료(큰 자료를 올릴 때 따로 내는 수수료)는 자료에 없다.\n"
                f"- 답안지는 {B['answers_saved']}에 받은 목록이라, {B['period'][1]} 뒤에 더해진 주소가 섞였을 수 있다.\n"
                "- 바이비트 지갑은 1개만 알아서 그것만 뺐다.\n"
                "- 주소의 주인이 범인이라는 뜻이 아니다.")

    st.header("바이비트 자료의 출처")
    st.markdown("\n".join(f"- {n}: [{u}]({u})" for n, u in (
        ("거래 자료(AWS 공개 자료)", "https://registry.opendata.aws/aws-public-blockchain/"),
        ("출발 지갑과 첫 갈래(SlowMist)", "https://slowmist.medium.com/slowmist-hacker-techniques-and-questions-behind-bybits-nearly-1-5-billion-theft-09f0b59da2e2"),
        ("답안지 안내 문서", "https://docs.lazarusbounty.com/llms-full.txt"))))
    st.markdown("답안지 주소 목록은 이용 조건을 찾지 못해 싣지 않았다.")
    st.caption(f"출발 지갑 두 개: {' / '.join(B['starts'])}")

# ---------- 다른 시험: 싼 코인 ----------
with tabs[6]:
    F = json.loads((DATA / "fee_value" / "summary.json").read_text(encoding="utf-8"))
    f1, f2, f3 = F["test1"], F["test2"], F["test3"]
    pct = lambda v, d=2: f"{v:+.{d}f}%"
    month = lambda t: f"{t[:4]}년 {int(t[5:])}월"
    link = lambda u: f"[{u}]({u})"

    st.html(f"<div class='big'>{F['verdict']}. 앱에 남는 몫에 비해 싼 코인이 더 오른다고 말할 근거가 부족했다.</div>")
    st.markdown("앞의 여섯 탭에 나온 해킹 추적과는 다른 시험이다.")

    st.header("질문")
    st.markdown("앱에 남는 수수료 몫에 비해 값이 싼 코인이, 다음 한 달에 더 많이 올랐을까?")

    st.header("기준 3개의 결과")
    st.markdown("셋을 모두 통과해야 합격이다. 숫자는 싼 쪽의 수익률에서 비싼 쪽의 수익률을 뺀 차이의 달 평균이다.")
    mark = [("✓ " if x["result"] == "통과" else "✗ ") + x["result"] for x in (f1, f2, f3)]
    table(["기준", "결과", "통과 여부"], [
        ["1. 비용을 뺀 차이가 0보다 크고, 운으로 보기 어려운가", f"달 평균 {pct(f1['mean_pct'])}<br>t값 {f1['t']} (필요 {f1['need_t']})", mark[0]],
        ["2. 비용을 뺀 차이가 앞 절반과 뒤 절반에서 모두 0보다 큰가",
         f"앞 {f2['half_months']}달 {pct(f2['front_pct'])}<br>뒤 {f2['half_months']}달 {pct(f2['back_pct'], 3)}", mark[1]],
        ["3. 모멘텀(최근 오른 정도)과 코인 크기의 영향을 빼고, 비용까지 빼도 0보다 큰가",
         f"비용을 뺀 뒤 {pct(f3['after_cost_pct'])}<br>빼기 전 {pct(f3['before_cost_pct'])}", mark[2]]], ["", "", "w"])
    st.caption("t값은 운으로 보기 어려운 정도다. 클수록 운으로 보기 어렵다.")

    st.header("평균이 플러스인데도 믿지 않은 이유")
    st.markdown(f"- 한 달이 차이의 대부분을 만들었다. 차이를 모두 더한 값의 {F['top_month_share']}이 {month(F['top_month'])} 한 달에서 나왔다. "
                f"이것은 비용을 뺀 차이로 센 값이고, 비용을 빼기 전으로 세면 약 {F['top_month_share_before_cost_pct']}%다. "
                f"싼 쪽이 이긴 달은 {F['months']}달 중 {F['cheap_won_months']}달이다.\n"
                f"- 뒤 절반은 {pct(f2['back_pct'], 3)}로 거의 0이다.\n"
                f"- 모멘텀과 코인 크기의 영향, 비용을 빼면 남는 게 없다({pct(f3['after_cost_pct'])}).\n"
                f"- 싼 쪽도 평균으로는 돈을 잃었다. 비용을 뺀 달 평균은 싼 쪽이 {pct(F['cheap_after_cost_pct'])}, 비싼 쪽이 {pct(F['rich_after_cost_pct'])}다. "
                f"이 둘을 그냥 빼면 {F['plain_gap_pct']:.2f}%로, 표의 {f1['mean_pct']:.2f}%와 다르다. "
                "표의 차이는 싼 쪽을 사고 비싼 쪽을 파는 것으로 보고, 양쪽의 거래비용을 모두 손해로 뺀 값이기 때문이다.")

    st.header("시험한 방법")
    st.markdown(f"- 기간은 {month(F['period'][0])}부터 {month(F['period'][1])}까지 {F['months']}달이고, 코인은 달마다 {F['coins'][0]}개에서 {F['coins'][1]}개였다.\n"
                "- 매달 1일에 [최근 90일에 앱에 남은 몫 ÷ 시가총액]으로 줄 세워, 싼 절반과 비싼 절반의 다음 한 달을 비교했다. 시가총액은 시장에 풀린 코인을 모두 합한 값이다.\n"
                "- 자료가 늦게 나오는 것을 생각해 8일 전까지의 수수료만 썼다.\n"
                f"- 거래비용은 살 때와 팔 때 0.3%씩으로 가정했다. 차이에서 뺀 비용은 달 평균 {F['cost_pct']:.2f}%다.\n"
                f"- 수익률을 보기 전에 기준을 잠그고, 진짜 시험은 {'한' if F['runs'] == 1 else F['runs']} 번만 돌렸다.")
    table(["한 일", "시각"], [["기준을 잠금", F["criteria_locked"]], ["코드와 자료를 처음 잠금", F["code_first_locked"]],
                             ["코인 명단과 그에 맞춘 코드를 고친 뒤 다시 잠금", F["code_locked"]], ["결과를 처음 봄", F["published"]]], ["", "n"])
    st.caption("한국 시간이다. 잠근다는 것은 결과를 보기 전에 정해 두고 바꾸지 않는다는 뜻이다.")

    st.header("약점")
    st.markdown("- 수수료 기록은 나중에 고쳐질 수 있다.\n"
                "- 자료에 처음부터 없던 망한 코인은 빠져 있다.\n"
                f"- {F['months']}달뿐이라 운의 영향이 크다.\n"
                "- 기준을 잠근 뒤 수익률을 보기 전에 코인 명단의 실수를 고쳤다.\n"
                "- 주제, 기준, 규칙은 AI의 제안을 듣고 사람이 골랐고 코드는 AI가 썼다. AI는 비슷한 논문이 있다는 것을 알고 있었다.\n"
                "- 불합격이 \"효과가 없다\"는 증명은 아니다.")

    st.caption(f"[Data: DefiLlama](https://defillama.com)({link('https://defillama.com')}, 앱 수수료). "
               f"시가총액은 Coin Metrics({link('https://github.com/coinmetrics/data')}, CC BY-NC 4.0), "
               f"가격은 Binance Vision({link('https://data.binance.vision')}, CC BY-NC-SA 4.0). "
               "원자료를 가공해 계산한 결과이고, 원자료는 싣지 않았다. "
               f"이 탭의 결과와 글은 CC BY-NC-SA 4.0({link('https://creativecommons.org/licenses/by-nc-sa/4.0/')})으로 공유한다. "
               "이 라이선스는 DefiLlama의 자료에는 적용되지 않는다. 비상업용이다. 세 회사가 이 프로젝트를 보증하거나 함께한 것은 아니다. 투자 권유가 아니다.")
