"""훔친 돈 추적 규칙 세 가지(poison, haircut, fifo). 모든 금액은 wei 정수.

거래는 장부 순서대로 정렬돼 있어야 하고, 주소는 글자가 똑같아야 같은 주소로 봄.
"""
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import NamedTuple

WEI = 10 ** 18
METHODS = ("poison", "haircut", "fifo")


class Tx(NamedTuple):
    sender: str
    receiver: str
    value: int          # wei
    fee: int = 0        # wei
    success: bool = True


@dataclass(frozen=True)
class Config:
    hub_n: int = 1000
    min_eth: str = "0.1"
    max_hop: int = 10


@dataclass
class Result:
    received: dict      # 주소별 받은 훔친 돈의 누적 (큰 가게와 마지막 단계 주소 포함, 부스러기 제외)
    remaining: dict     # 주소별 마지막에 남은 훔친 돈 (큰 가게와 마지막 단계에서 멈춘 돈은 제외)
    totals: dict        # held 머문 돈, hub 큰 가게 도착, hop 열 번에서 멈춤, dust 작아서 멈춘 돈, fee 수수료
    hops: dict          # 주소별 단계
    overlap: int = 0    # 출발 거래를 보낸 주소에 이미 있던 훔친 돈이 그 출발 금액에 섞여 나간 몫 (한 번만 셈)


def eth_to_wei(eth):
    """ETH 글자를 소수 계산 없이 wei 정수로 바꿈."""
    whole, _, frac = str(eth).partition(".")
    if not (whole + frac).isdecimal() or len(frac) > 18:
        raise ValueError(f"ETH 금액을 읽을 수 없음: {eth!r}")
    return int(whole or "0") * WEI + int(frac.ljust(18, "0"))


def _checked(txs):
    for i, t in enumerate(txs):
        sender, receiver, value, fee, _ = t
        if not sender or not receiver:
            raise ValueError(f"{i}번째 거래에 주소가 비어 있음")
        if type(value) is not int or type(fee) is not int or value < 0 or fee < 0:
            raise ValueError(f"{i}번째 거래의 금액이나 수수료가 0 이상의 정수가 아님")
        yield t


def _put(d, key, n):
    """0이면 지워서 메모리를 아낌."""
    if n:
        d[key] = n
    else:
        d.pop(key, None)


def initial_balances(txs, tracked=None):
    """잔액이 한 번도 음수가 되지 않을 최소 처음 잔액."""
    balance, low = {}, {}
    for sender, receiver, value, fee, success in txs:
        moves = success and sender != receiver
        if tracked is None or sender in tracked:
            n = balance.get(sender, 0) - fee - (value if moves else 0)
            _put(balance, sender, n)
            if n < low.get(sender, 0):
                low[sender] = n
        if moves and (tracked is None or receiver in tracked):
            _put(balance, receiver, balance.get(receiver, 0) + value)
    return {a: -v for a, v in low.items()}


def find_hubs(txs, hub_n):
    """금액이 0보다 큰 성공 거래의 서로 다른 상대가 hub_n 이상인 주소."""
    peers = defaultdict(set)
    for sender, receiver, value, _, success in txs:
        if success and value > 0 and sender != receiver:
            peers[sender].add(receiver)
            peers[receiver].add(sender)
    return {a for a, p in peers.items() if len(p) >= hub_n}


# 장부(책)마다 하는 일은 셋: spend(내보내기), add(받기), left(남은 훔친 돈).
# "조각"은 (금액, 훔친 돈인지) 목록이고, 앞에 있을수록 먼저 나감.

def _minus(balance, a, amount):
    n = balance.get(a, 0) - amount
    if n < 0:
        raise RuntimeError(f"잔액이 음수가 됨: {a}")
    _put(balance, a, n)


class _Poison:
    def __init__(self, initial):
        self.balance, self.dirty = dict(initial), set()

    def spend(self, a, fee, value):
        _minus(self.balance, a, fee + value)
        dirty = value if a in self.dirty else 0
        return 0, dirty, [(value, dirty > 0)]    # 금액만 훔친 것으로 셈

    def add(self, a, pieces):
        _put(self.balance, a, self.balance.get(a, 0) + sum(n for n, _ in pieces))
        if any(d and n for n, d in pieces):
            self.dirty.add(a)

    def left(self):
        return {a: self.balance[a] for a in self.dirty if a in self.balance}


class _Haircut:
    def __init__(self, initial):
        self.balance, self.stolen = dict(initial), {}

    def spend(self, a, fee, value):
        stolen = self.stolen.get(a, 0)
        bal = self.balance.get(a, 0)
        _minus(self.balance, a, fee + value)
        if not stolen or not bal:
            return 0, 0, [(value, False)]
        part = min(stolen, bal)                  # 버림 때문에 1 wei 넘칠 수 있어 비율이 1을 넘지 않게 함
        dirty_fee, dirty = fee * part // bal, value * part // bal
        _put(self.stolen, a, stolen - dirty_fee - dirty)    # 버림한 나머지는 보낸 주소에 남음
        return dirty_fee, dirty, [(dirty, True), (value - dirty, False)]

    def add(self, a, pieces):
        _put(self.balance, a, self.balance.get(a, 0) + sum(n for n, _ in pieces))
        _put(self.stolen, a, self.stolen.get(a, 0) + sum(n for n, d in pieces if d))

    def left(self):
        return dict(self.stolen)


class _Fifo:
    """훔친 돈이 없는 주소는 줄(queue) 대신 숫자 하나로 기억해 메모리를 아낌."""

    def __init__(self, initial):
        self.clean, self.queue = dict(initial), {}

    @staticmethod
    def _take(q, amount):
        out = []
        while amount:
            n, dirty = q.popleft()
            used = min(n, amount)
            if n > used:
                q.appendleft((n - used, dirty))
            out.append((used, dirty))
            amount -= used
        return out

    def spend(self, a, fee, value):
        q = self.queue.get(a)
        if q is None:
            _minus(self.clean, a, fee + value)
            return 0, 0, [(value, False)]
        dirty_fee = sum(n for n, d in self._take(q, fee) if d)
        pieces = self._take(q, value)
        if not q or (len(q) == 1 and not q[0][1]):    # 이웃 조각은 종류가 늘 다르므로 이때만 훔친 돈이 없음
            del self.queue[a]
            _put(self.clean, a, q[0][0] if q else 0)
        return dirty_fee, sum(n for n, d in pieces if d), pieces

    def add(self, a, pieces):
        q = self.queue.get(a)
        if q is None:
            if not any(d and n for n, d in pieces):
                _put(self.clean, a, self.clean.get(a, 0) + sum(n for n, _ in pieces))
                return
            old = self.clean.pop(a, 0)
            q = self.queue[a] = deque([(old, False)] if old else [])
        for n, dirty in pieces:
            if not n:
                continue
            if q and q[-1][1] == dirty:          # 바로 앞 조각과 종류가 같으면 합침
                n += q.pop()[0]
            q.append((n, dirty))

    def left(self):
        return {a: sum(n for n, d in q if d) for a, q in self.queue.items()}


def as_starts(start, stolen):
    """출발 하나 또는 목록을 [(주소, 금액)]으로. 한 주소가 여러 번 받았으면 받은 만큼 적음."""
    if not isinstance(start, (list, tuple)):
        start, stolen = [start], [stolen]
    if not start or len(start) != len(stolen):
        raise ValueError("출발 주소와 금액의 수가 다름")
    if any(type(n) is not int or n <= 0 for n in stolen):
        raise ValueError("훔친 금액은 0보다 큰 wei 정수여야 함")
    return list(zip(start, stolen))


def trace(txs, start, stolen, method, config=Config(), hubs=None, tracked=None, on_arrival=None):
    """start가 stolen(wei)을 처음 받은 거래부터 훔친 돈을 따라감.

    출발이 여러 건이면 start와 stolen에 같은 길이의 목록을 넣음. 한 주소가 나눠 받았으면 주소를 여러 번 적음.
    돈은 합쳐서 하나로 계산하고, 출발 주소는 모두 0번째.

    txs     거래 목록. 너무 크면, 부를 때마다 처음부터 다시 읽어 주는 함수를 넣어도 됨.
    hubs    밖에서 미리 센 큰 가게 목록. 없으면 여기서 셈.
    tracked 훔친 돈이 머물 수 있는 주소 모음. 그 밖의 주소는 잔액을 기억하지 않음. 없으면 모두 기억함.
    on_arrival 훔친 돈이 도착할 때마다 부르는 함수(보낸 주소, 받은 주소, 훔친 금액). 결과에는 영향 없음.
    """
    if not callable(txs):
        rows = [Tx(*t) for t in txs]
        txs = lambda: rows
    if method not in METHODS:
        raise ValueError(f"모르는 규칙: {method}")
    deposits = as_starts(start, stolen)
    starts = {a for a, _ in deposits}
    initial = initial_balances(_checked(txs()), tracked)
    thefts, waiting = set(), list(deposits)     # 출발마다 조건에 맞는 첫 거래
    for i, (sender, receiver, value, _, success) in enumerate(txs()):
        if success and sender != receiver and (receiver, value) in waiting:
            thefts.add(i)
            waiting.remove((receiver, value))
            if not waiting:
                break
    if waiting:
        raise ValueError("출발 주소가 훔친 금액을 받은 거래가 없음")

    book = {"poison": _Poison, "haircut": _Haircut, "fifo": _Fifo}[method](initial)
    if hubs is None:
        hubs = find_hubs(txs(), config.hub_n)
    min_wei = eth_to_wei(config.min_eth)
    received, hops, overlap = defaultdict(int), {}, 0
    totals = dict(held=0, hub=0, hop=0, dust=0, fee=0)

    for i, (sender, receiver, value, fee, success) in enumerate(txs()):
        moves = success and sender != receiver
        if tracked is None or sender in tracked:
            dirty_fee, dirty, pieces = book.spend(sender, fee, value if moves else 0)
            totals["fee"] += dirty_fee
        else:
            dirty, pieces = 0, None
        if not moves:
            continue
        if i in thefts:
            if method != "poison":
                overlap += dirty
            dirty, pieces = value, [(value, True)]
        elif 0 < dirty < min_wei:
            totals["dust"] += dirty
            dirty = 0
        if dirty:
            hops.setdefault(receiver, 0 if receiver in starts else hops[sender] + 1)
            received[receiver] += dirty
            if on_arrival:
                on_arrival(sender, receiver, dirty)
            stop = "hub" if receiver in hubs else "hop" if hops[receiver] >= config.max_hop else None
            if stop:
                totals[stop] += dirty
                dirty = 0
        if tracked is None or receiver in tracked:
            # 멈춘 돈은 받은 주소에 깨끗한 돈으로 들어감
            book.add(receiver, pieces if dirty else [(value, False)])
        elif dirty:
            raise RuntimeError(f"골라낸 목록에서 빠진 주소에 훔친 돈이 도착함: {receiver}")

    remaining = book.left()
    totals["held"] = sum(remaining.values())
    return Result(dict(received), remaining, totals, hops, overlap)
