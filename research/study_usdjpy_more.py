# -*- coding: utf-8 -*-
"""いまの規則（RSI30/70・ATR×4・1週間・円だけの動き7日で絞る）を、さらに良くできるかを調べる。

試すもの:
  A. 円だけの動きの測り方：ドル指数との差（いま）／円の対主要5通貨（ユーロ・ポンド・豪ドル・スイス・カナダ）の平均
  B. 円だけの動きの大きさのしきい値（0 より強く円高・円安で動いた時だけ）
  C. 入り方：サインの翌日以降、値が戻り始めてから入る（落ちるナイフを避ける）
  D. 値動きの荒さ（ATR が1年の中央値より大きいか）で絞る
  E. 売りだけに追加の条件
選び方は study_usdjpy.py と同じ（のぞき見を防ぐ）:
  設計期間 2004〜2018 の 3 つの時代それぞれの PF の最小値で選び、選ぶのに使っていない 2019〜 で確かめる。
python research/fetch.py USDJPY EURJPY GBPJPY AUDJPY CHFJPY CADJPY のあとで動かす。"""
import sys, io, os, json, datetime as dt
from common import load_bars, load_irx, SPREAD, pip, logic, HERE

sys.stdout.reconfigure(encoding="utf-8")
P = "USDJPY"
COST = SPREAD[P] * pip(P)
ERAS = [("2004", "2011"), ("2011", "2015"), ("2015", "2019"), ("2019", "2021-09"), ("2021-09", "2100")]
SPLIT = "2019"
b = load_bars(P)
D = [x.isoformat() for x in b["date"]]
irx = load_irx()
CROSS = ["EURJPY", "GBPJPY", "AUDJPY", "CHFJPY", "CADJPY"]
XB = {}
for p in CROSS:
    x = load_bars(p)
    XB[p] = dict(zip(x["date"], x["C"]))
dxy = json.load(io.open(os.path.join(HERE, "cache", "yahoo_DXY.json")))
DXD = {"t": dxy["t"], "c": dxy["c"]}


def ts(i):
    return dt.datetime.combine(b["date"][i], dt.time(), dt.timezone.utc).timestamp()


def pf(tr):
    g = sum(t["ret"] for t in tr if t["ret"] > 0); l = -sum(t["ret"] for t in tr if t["ret"] < 0)
    return g / l if l > 0 else 9.99


def era(tr, a, z):
    return [t for t in tr if a <= D[t["i"]] < z]


def score(tr):
    dsg = [t for t in tr if D[t["i"]] < SPLIT]; tst = [t for t in tr if D[t["i"]] >= SPLIT]
    return {"worst": min(pf(era(tr, a, z)) for a, z in ERAS[:3]), "nd": len(dsg), "pfd": pf(dsg),
            "nt": len(tst), "pft": pf(tst), "expt": sum(t["ret"] for t in tst) / max(1, len(tst)),
            "all": pf(tr), "n": len(tr), "eras": [pf(era(tr, a, z)) for a, z in ERAS]}


def show(name, s):
    print(f"{name:46s} 設計 最悪{s['worst']:4.2f} PF{s['pfd']:4.2f}({s['nd']:3d}) | 確かめ PF{s['pft']:4.2f}({s['nt']:2d}) 平均{s['expt']:+.2f}% | "
          f"全体 {s['all']:4.2f}({s['n']:3d}) | " + " ".join(f"{x:4.2f}" for x in s["eras"]))


def with_swap(tr):
    for t in tr:
        t["ret"] += logic.swap_pct(irx, ts(t["i"]), ts(t["j"]), t["dir"])
    return tr


def yen_dxy(i, n=logic.YEN_N):
    if i < n:
        return None
    return logic.yen_move(b["C"][i], b["C"][i - n], logic.asof(DXD, ts(i)), logic.asof(DXD, ts(i - n)))


def yen_basket(i, n=logic.YEN_N):
    """円の対主要5通貨の平均の動き（＋＝円安）。ドル円の動き − これ ＝ ドルだけの動き"""
    if i < n:
        return None
    a, z = b["date"][i - n], b["date"][i]
    ch = [(XB[p][z] / XB[p][a] - 1) * 100 for p in CROSS if a in XB[p] and z in XB[p]]
    return sum(ch) / len(ch) if len(ch) >= 3 else None


def uj_move(i, n):
    return (b["C"][i] / b["C"][i - n] - 1) * 100


SIG, RSI = logic.signals(b["C"])


def run(filt=None, entry=None, sl=4.0, hold=5):
    """filt(i, d) が偽のサインは捨てる。entry(i, d) は入る足の位置（None なら入らない）を返す"""
    s = [x if not x or filt is None or filt(i, x) else 0 for i, x in enumerate(SIG)]
    if entry is None:
        return with_swap(logic.backtest(b, s, sl_atr=sl, hold=hold, cost=COST))
    s2 = [0] * len(s)
    for i, x in enumerate(s):
        if x:
            k = entry(i, x)
            if k is not None and k < len(s):
                s2[k] = x
    return with_swap(logic.backtest(b, s2, sl_atr=sl, hold=hold, cost=COST))


base0 = run()
now = run(lambda i, d: logic.yen_ok(d, yen_dxy(i)))
print("時代: 2004-10 2011-14 2015-18 | 2019-21 2021-")
show("絞り込みなし", score(base0))
show("いまの規則（ドル指数との差 7日）", score(now))
show("  買いだけ", score([t for t in now if t["dir"] == 1]))
show("  売りだけ", score([t for t in now if t["dir"] == -1]))

print("\n== A. 円だけの動きの測り方 ==")
for n in (3, 5, 7, 10):
    show(f"円の対主要5通貨 {n}日（円安なら売り・円高なら買い）", score(run(lambda i, d, n=n: (yen_basket(i, n) is None) or yen_basket(i, n) * d <= 0)))
for n in (5, 7, 10):
    # ドルだけの動き＝ドル円 − 円の対主要通貨。ドルだけで動いた時の行きすぎは入らない
    def f(i, d, n=n):
        y = yen_basket(i, n)
        return y is None or (uj_move(i, n) - y) * d >= 0
    show(f"ドルだけの動き {n}日が逆向きなら入らない", score(run(f)))
for n in (5, 7, 10):
    def f(i, d, n=n):
        y, z = yen_basket(i, n), yen_dxy(i, n)
        return logic.yen_ok(d, z) and (y is None or y * d <= 0)
    show(f"ドル指数との差 7日 かつ 対主要5通貨 {n}日", score(run(f)))

print("\n== B. 円だけの動きの大きさ（ドル指数との差 7日） ==")
for x in (0.25, 0.5, 0.75, 1.0):
    show(f"円だけで {x}% 以上動いた時だけ", score(run(lambda i, d, x=x: yen_dxy(i) is None or yen_dxy(i) * d <= -x)))
for x in (0.5, 1.0):
    show(f"売りだけ 円だけで {x}% 以上円安の時だけ", score(run(lambda i, d, x=x: logic.yen_ok(d, yen_dxy(i)) and (d == 1 or yen_dxy(i) is None or yen_dxy(i) >= x))))

print("\n== C. 入り方：値が戻り始めてから入る（いまの絞り込みのうえで） ==")
ok = lambda i, d: logic.yen_ok(d, yen_dxy(i))
for wait in (1, 2, 3):
    def ent(i, d, wait=wait):
        for k in range(i + 1, min(i + 1 + wait, len(b["C"]))):
            if (b["C"][k] - b["C"][k - 1]) * d > 0:
                return k
        return None
    show(f"{wait}日以内に1日戻ったら入る", score(run(ok, ent)))
show("翌日の朝に入る（1日待つだけ）", score(run(ok, lambda i, d: i + 1)))

print("\n== D. 値動きの荒さ ==")
A = [logic.atr_at(b["H"], b["L"], b["C"], i) for i in range(len(b["C"]))]


def calm(i):
    w = sorted(x for x in A[max(0, i - 250):i] if x)
    return A[i] / w[len(w) // 2] if w and A[i] else None
for lo, hi in ((0, 1.0), (1.0, 9), (0, 1.3), (0, 1.6), (0.8, 9)):
    show(f"ATR が1年の中央値の {lo}〜{hi} 倍", score(run(lambda i, d, lo=lo, hi=hi: ok(i, d) and (calm(i) is None or lo <= calm(i) < hi))))

print("\n== E. 売りだけに追加の条件 ==")
S200 = logic.sma_series(b["C"], 200)
show("売りは200日平均より上の時だけ", score(run(lambda i, d: ok(i, d) and (d == 1 or S200[i] is None or b["C"][i] > S200[i]))))
show("売りは200日平均より下の時だけ", score(run(lambda i, d: ok(i, d) and (d == 1 or S200[i] is None or b["C"][i] < S200[i]))))
for n in (20, 60):
    show(f"売りは{n}日の上げが ATR×3 未満の時だけ", score(run(lambda i, d, n=n: ok(i, d) and (d == 1 or i < n or (b["C"][i] - b["C"][i - n]) < 3 * A[i]))))
    show(f"売りは{n}日の上げが ATR×3 以上の時だけ", score(run(lambda i, d, n=n: ok(i, d) and (d == 1 or i < n or (b["C"][i] - b["C"][i - n]) >= 3 * A[i]))))
show("売りをやめる（買いだけ）", score([t for t in now if t["dir"] == 1]))

print("\n== F. 持つ期間（いまの絞り込みのうえで） ==")
for hold in (3, 4, 5, 6, 7, 10):
    show(f"{hold}日で手仕舞い", score(run(ok, hold=hold)))
for sl in (2.0, 3.0, 4.0, 5.0):
    show(f"損切り ATR×{sl}", score(run(ok, sl=sl)))
