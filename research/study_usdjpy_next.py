# -*- coding: utf-8 -*-
"""RSI30/70・ATR×4・1週間・円だけの動き・強い上げの途中の売りを外す規則を、さらに良くできるかを調べる。
採ったのは K（金利差 60本で 0.25% より広がっている途中の売りを外す＝logic.rate_ok）。最後に採った規則を出す。

試すもの:
  G. 持っている間の損切りの動かし方：含み益が ATR×k に届いたら損切りを入った値へ（建値）／高値から ATR×k の追いかけ
  H. 持っている間に逆向きのサインが出たら手仕舞う（そのまま逆へ入る案も）
  I. 持っている間に同じ向きのサインが出たら、そこから1週間に延ばす
  J. 絞り込みで見送ったサイン：RSI がしきい値の外にいる間に絞り込みが外れたら入る（m 日以内）
  K. 金利差（米短期金利 − 日銀）の流れ：n 日で下がっている時の買い・上がっている時の売りを外す
  L. 買いと売りでしきい値を変える（25〜35 × 65〜75）
  M. サインの日の値動きの大きさ（1日で ATR×k 以上動いた日のサイン）
選び方は study_usdjpy.py と同じ（のぞき見を防ぐ）:
  設計期間 2004〜2018 の 3 つの時代それぞれの PF の最小値で選び、選ぶのに使っていない 2019〜 で確かめる。
python research/fetch.py USDJPY のあとで動かす（DXY と IRX はキャッシュにあるもの）。"""
import sys, io, os, json, bisect, datetime as dt
from common import load_bars, load_irx, SPREAD, pip, logic, HERE

sys.stdout.reconfigure(encoding="utf-8")
P = "USDJPY"
COST = SPREAD[P] * pip(P)
ERAS = [("2004", "2011"), ("2011", "2015"), ("2015", "2019"), ("2019", "2021-09"), ("2021-09", "2100")]
SPLIT = "2019"
b = load_bars(P)
D = [x.isoformat() for x in b["date"]]
H, L, C = b["H"], b["L"], b["C"]
N = len(C)
irx = load_irx()
dxy = json.load(io.open(os.path.join(HERE, "cache", "yahoo_DXY.json")))
DXD = {"t": dxy["t"], "c": dxy["c"]}
A = [logic.atr_at(H, L, C, i) for i in range(N)]


def ts(i):
    return dt.datetime.combine(b["date"][i], dt.time(), dt.timezone.utc).timestamp()


def yen(i):
    n = logic.YEN_N
    return None if i < n else logic.yen_move(C[i], C[i - n], logic.asof(DXD, ts(i)), logic.asof(DXD, ts(i - n)))


def filt_ok(i, d):
    """いまの2つの絞り込み（build.py の daily_ok と同じ）"""
    if not logic.yen_ok(d, yen(i)):
        return False
    tn = logic.TREND_N
    return logic.trend_ok(d, C[i], C[i - tn] if i >= tn else None, A[i], max(C[max(0, i - logic.HIGH_N + 1):i + 1]))


def pf(tr):
    g = sum(t["ret"] for t in tr if t["ret"] > 0); l = -sum(t["ret"] for t in tr if t["ret"] < 0)
    return g / l if l > 0 else 9.99


def era(tr, a, z):
    return [t for t in tr if a <= D[t["i"]] < z]


def score(tr):
    dsg = [t for t in tr if D[t["i"]] < SPLIT]; tst = [t for t in tr if D[t["i"]] >= SPLIT]
    return {"worst": min(pf(era(tr, a, z)) for a, z in ERAS[:3]), "nd": len(dsg), "pfd": pf(dsg),
            "nt": len(tst), "pft": pf(tst), "sumt": sum(t["ret"] for t in tst),
            "all": pf(tr), "n": len(tr), "sum": sum(t["ret"] for t in tr), "eras": [pf(era(tr, a, z)) for a, z in ERAS]}


def show(name, s):
    print(f"{name:44s} 設計 最悪{s['worst']:4.2f} PF{s['pfd']:4.2f}({s['nd']:3d}) | 確かめ PF{s['pft']:4.2f}({s['nt']:2d}) 計{s['sumt']:+5.1f}% | "
          f"全体 PF{s['all']:4.2f}({s['n']:3d}) 計{s['sum']:+5.1f}% | " + " ".join(f"{x:4.2f}" for x in s["eras"]))


def raw_signals(lo=30, hi=70):
    return logic.signals(C, lo, hi)


def sim(lo=30, hi=70, ok=filt_ok, be=None, trail=None, opp=None, extend=False, late=0, extra=None, hold=5, sl=4.0):
    """日足（朝9時）で1つずつ持つ。
    be … 含み益が ATR×be に届いたら損切りを入った値へ／trail … 一番有利な値から ATR×trail の追いかけ
    opp … 'exit' 逆向きのサインで手仕舞う／'flip' 手仕舞ってそのまま逆へ入る
    extend … 同じ向きのサインで、そこから hold 日に延ばす
    late … 絞り込みで見送ったサインを、RSI がしきい値の外にいる間 late 日まで待つ
    extra(i, d) … 追加の絞り込み"""
    sig, r = raw_signals(lo, hi)
    good = lambda i, d: ok(i, d) and (extra is None or extra(i, d))
    out, i = [], logic.WARMUP
    pend = None                                   # 見送ったサイン (向き, 期限)
    while i < N:
        d = 0
        if sig[i] and good(i, sig[i]):
            d = sig[i]
        elif sig[i]:
            pend = (sig[i], i + late) if late else None
        elif pend and i <= pend[1]:
            pd = pend[0]
            still = (r[i] <= lo) if pd == 1 else (r[i] >= hi)
            if not still:
                pend = None
            elif good(i, pd):
                d, pend = pd, None
        if not d:
            i += 1
            continue
        pend = None
        e, a = C[i], A[i]
        if not a:
            i += 1
            continue
        stop = e - d * sl * a
        end = i + hold
        if end >= N:
            break
        best = e
        ex = how = None
        k = i + 1
        nxt = None
        while k <= end:
            if (L[k] <= stop) if d == 1 else (H[k] >= stop):
                ex, how = stop, "sl"
                break
            # その日の値で損切りを動かす（翌日から効く）
            best = max(best, H[k]) if d == 1 else min(best, L[k])
            if be and (best - e) * d >= be * a:
                stop = max(stop, e) if d == 1 else min(stop, e)
            if trail:
                ts_ = best - d * trail * a
                stop = max(stop, ts_) if d == 1 else min(stop, ts_)
            if sig[k] and good(k, sig[k]):
                if sig[k] == -d and opp:
                    ex, how = C[k], "opp"
                    if opp == "flip":
                        nxt = k
                    break
                if sig[k] == d and extend:
                    end = min(N - 1, k + hold)
            k += 1
        if ex is None:
            if k > end and end < N:
                k = end
                ex, how = C[end], "time"
            else:
                break
        out.append({"i": i, "j": k, "dir": d, "entry": e, "exit": ex, "how": how,
                    "ret": ((ex - e) * d - COST) / e * 100 + logic.swap_pct(irx, ts(i), ts(k), d)})
        i = nxt if nxt is not None else k + 1
    return out


base = sim()
print("時代: 2004-10 2011-14 2015-18 | 2019-21 2021-")
show("2つの絞り込み（円だけ・強い上げ）", score(base))
sig0, _ = raw_signals()
show("  同じ規則を logic.backtest で", score([{**t, "ret": t["ret"] + logic.swap_pct(irx, ts(t["i"]), ts(t["j"]), t["dir"])}
                                       for t in logic.backtest(b, [x if not x or filt_ok(i, x) else 0 for i, x in enumerate(sig0)], cost=COST)]))

print("\n== G. 損切りの動かし方 ==")
for k in (1.0, 1.5, 2.0, 3.0):
    show(f"含み益 ATR×{k} で損切りを建値へ", score(sim(be=k)))
for k in (2.0, 3.0, 4.0):
    show(f"一番有利な値から ATR×{k} の追いかけ", score(sim(trail=k)))

print("\n== H・I. 持っている間のサイン ==")
show("逆向きのサインで手仕舞う", score(sim(opp="exit")))
show("逆向きのサインで手仕舞って逆へ入る", score(sim(opp="flip")))
show("同じ向きのサインで1週間に延ばす", score(sim(extend=True)))

print("\n== J. 見送ったサインを待つ ==")
for m in (1, 2, 3, 5):
    show(f"絞り込みが外れたら入る（{m}日以内）", score(sim(late=m)))

print("\n== K. 金利差の流れ ==")
IT, IC = irx["t"], irx["c"]


def diff_chg(i, n):
    if i < n:
        return None
    return logic.rate_diff(irx, ts(i) - 86400) - logic.rate_diff(irx, ts(i - n) - 86400)
for n in (20, 60, 120):
    for x in (0.0, 0.25, 0.5):
        show(f"金利差 {n}日で {x}% 超 下げ中は買わない", score(sim(extra=lambda i, d, n=n, x=x: d == -1 or diff_chg(i, n) is None or diff_chg(i, n) > -x)))
    show(f"金利差 {n}日で上げ中は売らない", score(sim(extra=lambda i, d, n=n: d == 1 or diff_chg(i, n) is None or diff_chg(i, n) <= 0)))

print("\n== L. 買いと売りでしきい値を変える ==")
rows = []
for lo in (25, 28, 30, 32, 35):
    for hi in (65, 68, 70, 72, 75):
        rows.append((lo, hi, score(sim(lo, hi))))
print("設計の最悪時代 PF（行＝買い、列＝売り）")
print("      " + "  ".join(f"{hi:5d}" for hi in (65, 68, 70, 72, 75)))
for lo in (25, 28, 30, 32, 35):
    print(f"  {lo:3d} " + "  ".join(f"{s['worst']:5.2f}" for a, z, s in rows if a == lo))
print("全体の合計 %")
for lo in (25, 28, 30, 32, 35):
    print(f"  {lo:3d} " + "  ".join(f"{s['sum']:+5.0f}" for a, z, s in rows if a == lo))
print("2019年以降の PF")
for lo in (25, 28, 30, 32, 35):
    print(f"  {lo:3d} " + "  ".join(f"{s['pft']:5.2f}" for a, z, s in rows if a == lo))

print("\n== M. サインの日の値動き ==")
for k in (1.0, 1.5, 2.0):
    big = lambda i, d, k=k: A[i] and abs(C[i] - C[i - 1]) >= k * A[i]
    show(f"1日で ATR×{k} 以上動いた日のサインは入らない", score(sim(extra=lambda i, d, big=big: not big(i, d))))
    show(f"1日で ATR×{k} 以上動いた日のサインだけ", score(sim(extra=big)))

print("\n== 採った規則：3つの絞り込み（logic.rate_ok を足す） ==")
rate = lambda i, d: logic.rate_ok(d, logic.rate_change(irx, ts(i), ts(i - logic.RATE_N) if i >= logic.RATE_N else None))
show("3つの絞り込み", score(sim(extra=rate)))
print("日数 × しきい値（設計の最悪時代 PF / 2019年以降の PF / 全体の合計 %）")
for n in (40, 50, 60, 70, 80):
    row = []
    for x in (0.1, 0.15, 0.25, 0.4, 0.5):
        f = lambda i, d, n=n, x=x: d == 1 or i < n or logic.rate_change(irx, ts(i), ts(i - n)) <= x
        s = score(sim(extra=f))
        row.append(f"{s['worst']:4.2f}/{s['pft']:4.2f}/{s['sum']:+3.0f}")
    print(f"  {n:3d}本  " + "  ".join(row))
