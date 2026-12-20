# -*- coding: utf-8 -*-
"""GitHub Actions が定時に走らせて data.json を作る（スマホはそれを表示するだけ）。

  1. ドル円の 1時間足（2年）と日足（2004年〜）、ドル指数 DXY の 1時間足と日足、
     米 13 週国債の利回り（スワップの計算用）を Yahoo から取る（キー不要）
  2. 1時間ごとに『その時刻で締めた日足』で RSI を計算し、しきい値を越えた最初の時刻をサインにする
     （判定の時刻を固定しない。いつ開いても最新）。行きすぎが円だけの動きでなく、ドル全体の動きなら入らない。
     強い上げの途中の売りも入らない（3年来の高値の近くを除く）
  3. 損切り幅・次の1時間のサイン価格・スワップの目安・検証成績を data.json に書く

使い方:  python build.py            （ネットから取る）
         python build.py --cache    （research/cache の保存データで作る・動作確認用）
"""
import bisect, datetime as dt, io, json, os, sys, time, urllib.request
import logic

HERE = os.path.dirname(os.path.abspath(__file__))
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
PIP = 0.01
SPREAD = 0.2           # DMM FX のドル円の原則固定スプレッド（銭・公式 2026-09-18 現在）。検証成績から差し引く
COST = SPREAD * PIP
ERAS = [("2005〜10年", "2004-01-01", "2011-01-01"), ("2011〜14年", "2011-01-01", "2015-01-01"),
        ("2015〜18年", "2015-01-01", "2019-01-01"), ("2019〜21年", "2019-01-01", "2021-09-01"),
        ("直近5年", "2021-09-01", "2100-01-01")]
DELAYS = [0, 3, 6, 8, 12, 24]
JST = dt.timezone(dt.timedelta(hours=9))


def get(url):
    return json.load(urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60))


def yahoo(sym, interval, extra, host="query1"):
    d = get(f"https://{host}.finance.yahoo.com/v8/finance/chart/{sym}?interval={interval}&{extra}")
    r = d["chart"]["result"][0]
    q = r["indicators"]["quote"][0]
    out = {"t": [], "o": [], "h": [], "l": [], "c": []}
    for i, t in enumerate(r["timestamp"]):
        o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
        if None in (o, h, l, c) or l <= 0 or h < l:
            continue
        out["t"].append(t); out["o"].append(o); out["h"].append(h); out["l"].append(l); out["c"].append(c)
    return out


def yahoo_merged(sym, interval, extra, n=3):
    """Yahoo の1時間足は、取るたびに違う足が十数本欠けることがある（GitHub Actions から取ると起きる。欠けると RSI の山が
    ずれて、無いサインが出たり、あるサインが消えたりする）。2つの窓口から n 回取り、時刻ごとにまとめる。
    同じ時刻の足が何回かに入っていれば、後で取った値を使う。何本埋めたかを fill に返す"""
    got, err = [], None
    for k in range(n):
        try:
            got.append(yahoo(sym, interval, extra, "query1" if k % 2 == 0 else "query2"))
        except Exception as e:
            err = e
    if not got:
        raise err
    m = {}
    for g in reversed(got):
        for i, t in enumerate(g["t"]):
            m.setdefault(t, (g["o"][i], g["h"][i], g["l"][i], g["c"][i]))
    ts = sorted(m)
    out = {"t": ts, "o": [m[t][0] for t in ts], "h": [m[t][1] for t in ts], "l": [m[t][2] for t in ts], "c": [m[t][3] for t in ts]}
    out["fill"] = len(ts) - len(got[-1]["t"])
    out["tries"] = len(got)
    return out


def retry(fn, tries=3):
    for k in range(tries):
        try:
            return fn()
        except Exception as e:
            err = e
            time.sleep(5 * (k + 1))
    raise err


def load(use_cache):
    """1時間足・日足・米金利・ドル指数（1時間足と日足）。どれか取れなければ例外（main が前回の結果を残す）"""
    if use_cache:
        cd = os.path.join(HERE, "research", "cache")
        rd = lambda n: json.load(io.open(os.path.join(cd, n)))
        return (rd("yahoo_h_USDJPY.json"), rd("yahoo_d_USDJPY.json"), rd("yahoo_IRX.json"),
                {"h": rd("yahoo_h_DXY.json"), "d": rd("yahoo_DXY.json")})
    now = int(time.time())
    span = f"period1=1072915200&period2={now}"
    tc = lambda x: {"t": x["t"], "c": x["c"]}
    h = retry(lambda: yahoo_merged("JPY=X", "60m", "range=730d"))
    d = retry(lambda: yahoo("JPY=X", "1d", span))
    irx = retry(lambda: yahoo("%5EIRX", "1d", span))
    dxy = {"h": tc(retry(lambda: yahoo_merged("DX-Y.NYB", "60m", "range=730d"))), "d": tc(retry(lambda: yahoo("DX-Y.NYB", "1d", span)))}
    return h, d, tc(irx), dxy


def london_date(t):
    return (dt.datetime.fromtimestamp(t, dt.timezone.utc) + dt.timedelta(hours=3)).date()


def daily_bars(d, now):
    """22年の検証用：確定した日足だけ（東京9時締めに並べ直す）"""
    today = now.date()
    dates, o, hi, lo, c = [], [], [], [], []
    for t, a, b, e, f in zip(d["t"], d["o"], d["h"], d["l"], d["c"]):
        x = london_date(t)
        if x >= today or (dates and dates[-1] == x):
            continue
        dates.append(x); o.append(a); hi.append(b); lo.append(e); c.append(f)
    return logic.make_bars(dates, o, hi, lo, c)


def resample_rsi(h, hours):
    """1時間足を UTC の hours 時間ごとに束ねた終値で RSI(14) と短期・長期の向き"""
    blocks = {}
    for t, c in zip(h["t"], h["c"]):
        blocks[t // (hours * 3600)] = c
    cl = [blocks[k] for k in sorted(blocks)]
    r = logic.rsi_series(cl)
    s5, s25 = logic.sma_series(cl, 5), logic.sma_series(cl, 25)
    if r[-1] is None or s25[-1] is None:
        return None
    return {"rsi": round(r[-1], 1), "up": s5[-1] > s25[-1]}


def rp(x):
    return None if x is None else round(x, 3)


def compute(hr, d, irx, dxy, now):
    nowts = now.timestamp()
    # 終わった1時間足だけで判定する（進行中の足は「いまの値」としてだけ使う）
    keep = [i for i, t in enumerate(hr["t"]) if t + 3600 <= nowts]
    h = {k: [hr[k][i] for i in keep] for k in ("t", "o", "h", "l", "c")}
    if len(h["t"]) < 24 * 5 * 40:
        raise ValueError(f"1時間足が少なすぎる（{len(h['t'])}本）")
    ph = logic.phase_series(h["t"], h["h"], h["l"], h["c"])
    st = logic.rolling_state(ph)
    ev = logic.rolling_events(st)
    # 円だけの動き（YEN_N 日前と比べたドル円の％ − ドル指数の％）。ドル全体の動きで行きすぎたサインは入らない
    dxh = dxy["h"]

    def yen_at(t):
        s, k = ph[st[t]["hh"]], st[t]["k"]
        n = logic.YEN_N
        uj, dx, dx0 = s["C"][k], logic.asof(dxh, t), logic.asof(dxh, s["t"][k - n])
        return {"move": logic.yen_move(uj, s["C"][k - n], dx, dx0), "uj": (uj / s["C"][k - n] - 1) * 100,
                "dxy": (dx / dx0 - 1) * 100 if dx and dx0 else None}
    # 強い上げの途中の売りは入らない（3年来の高値の近くを除く）。3年来の高値は朝9時締めの日足から取る
    b = daily_bars(d, now)
    bts = lambda i: dt.datetime.combine(b["date"][i], dt.time(), dt.timezone.utc).timestamp()
    BT = [bts(i) for i in range(len(b["C"]))]

    def trend_at(t):
        s, k = ph[st[t]["hh"]], st[t]["k"]
        c, a = s["C"][k], st[t]["atr"]
        c0 = s["C"][k - logic.TREND_N] if k >= logic.TREND_N else None
        j = bisect.bisect_right(BT, t) - 1
        high = max([c] + b["C"][max(0, j - logic.HIGH_N + 1):j + 1])
        return {"rise": None if c0 is None else round(c - c0, 2), "lim": round(logic.TREND_K * a, 2), "high": rp(high),
                "near": c >= high * (1 - logic.HIGH_NEAR / 100), "ok": logic.trend_ok(-1, c, c0, a, high)}

    # 金利差が広がっている途中の売りは入らない（RATE_N 本前と比べる）
    def rate_at(t):
        s, k = ph[st[t]["hh"]], st[t]["k"]
        chg = logic.rate_change(irx, t, s["t"][k - logic.RATE_N] if k >= logic.RATE_N else None)
        return {"chg": None if chg is None else round(chg, 2), "lim": logic.RATE_UP,
                "now": round(logic.rate_diff(irx, t - 86400), 2), "ok": logic.rate_ok(-1, chg)}
    for e in ev:
        e["yen"] = yen_at(e["t"])
        e["trend"] = trend_at(e["t"])
        e["yenOk"] = logic.yen_ok(e["dir"], e["yen"]["move"])
        e["trendOk"] = e["dir"] == 1 or e["trend"]["ok"]
        e["rate"] = rate_at(e["t"])
        e["rateOk"] = e["dir"] == 1 or e["rate"]["ok"]
        e["ok"] = e["yenOk"] and e["trendOk"] and e["rateOk"]
    evok = [e for e in ev if e["ok"]]

    def roll_at(delay):
        out = logic.rolling_backtest(h, ph, st, evok, cost=COST, delay=delay)
        for x in out:
            x["swap"] = logic.swap_pct(irx, x["te"], x["tx"], x["dir"])
            x["ret"] += x["swap"]
            x["R"] = x["ret"] / (logic.SL_ATR * st[x["t"]]["atr"] / x["entry"] * 100)   # 損益÷損切り幅
        return out
    roll = roll_at(0)
    delay = [{"h": k, **(logic.stats(roll_at(k)) or {})} for k in DELAYS]

    tlast = max(st)
    cur = st[tlast]
    # 直近 ENTRY_LIMIT_H 時間以内に越えた（同じ山の2回目でない・DMM が開いている時刻の）サイン
    sig = next((e for e in reversed(ev) if e["fresh"] and logic.dmm_open(e["t"])
                and nowts - e["t"] <= logic.ENTRY_LIMIT_H * 3600), None)
    # 直近 8 日のサイン（その時刻に入った場合の手仕舞い前の取引の目安）
    end = {x + 3600: i for i, x in enumerate(h["t"])}
    active = []
    for e in evok:
        if not e["fresh"] or not logic.dmm_open(e["t"]) or nowts - e["t"] > 8 * 86400:
            continue
        tx = logic.exit_time(e["t"])
        en = st[e["t"]]["c"]
        stop = en - e["dir"] * logic.SL_ATR * st[e["t"]]["atr"]
        hit = None
        for x in range(e["t"] + 3600, int(min(tx, tlast)) + 1, 3600):
            i = end.get(x)
            if i is not None and ((h["l"][i] <= stop) if e["dir"] == 1 else (h["h"][i] >= stop)):
                hit = x
                break
        active.append({"t": e["t"], "dir": e["dir"], "entry": rp(en), "stop": rp(stop), "exit": tx,
                       "stopped": hit, "done": tx <= tlast})
    tb, ts = logic.next_hour_triggers(st, tlast)
    s = ph[cur["hh"]]
    k = cur["k"]
    C = s["C"][:k + 1]
    rs = logic.rsi_series(C)
    bb = logic.boll_at(C, k)
    s5, s25 = logic.sma_series(C, 5)[k], logic.sma_series(C, 25)[k]
    mc = logic.macd_at(C)
    prev_t = max(x for x in st if x < tlast)
    live = hr["c"][-1] if hr["t"] else cur["c"]

    # 22年の検証（朝9時締めの日足）。アプリと同じ3つの絞り込みを入れる
    dsig, _ = logic.signals(b["C"])
    n, tn = logic.YEN_N, logic.TREND_N

    def daily_ok(i, x):
        C = b["C"]
        if i >= n and not logic.yen_ok(x, logic.yen_move(C[i], C[i - n], logic.asof(dxy["d"], bts(i)), logic.asof(dxy["d"], bts(i - n)))):
            return False
        if not logic.rate_ok(x, logic.rate_change(irx, bts(i), bts(i - logic.RATE_N) if i >= logic.RATE_N else None)):
            return False
        return logic.trend_ok(x, C[i], C[i - tn] if i >= tn else None, logic.atr_at(b["H"], b["L"], C, i),
                              max(C[max(0, i - logic.HIGH_N + 1):i + 1]))
    dsig = [x if not x or daily_ok(i, x) else 0 for i, x in enumerate(dsig)]
    lt = logic.backtest(b, dsig, cost=COST)
    for x in lt:
        x["date"] = b["date"][x["i"]].isoformat()
        x["t0"] = dt.datetime.combine(b["date"][x["i"]], dt.time(), dt.timezone.utc).timestamp()
        x["t1"] = dt.datetime.combine(b["date"][x["j"]], dt.time(), dt.timezone.utc).timestamp()
        x["ret"] += logic.swap_pct(irx, x["t0"], x["t1"], x["dir"])
        x["R"] = x["ret"] / (logic.SL_ATR * x["atr"] / x["entry"] * 100)

    def between(a, z):
        return logic.stats([t for t in lt if a <= t["date"] < z])
    years = {}
    for t in lt:
        years.setdefault(t["date"][:4], []).append(t)

    # いまのスワップの目安（1万通貨・1日・円）。金利差から計算（DMM の実際の値とは数円ずれる）
    diff = logic.rate_diff(irx, nowts)
    swap = {"diff": round(diff, 2), "boj": logic.BOJ_RATE[-1][1],
            "buy": round(diff / 100 / 365 * live * 10000),
            "sell": round(-(diff + logic.SELL_EXTRA) / 100 / 365 * live * 10000)}

    # 1時間足の月ごとの本数と終値の合計（取ってきた値が手元と同じかを見比べるため）。gaps は DMM が開いている時刻の欠け
    src = {}
    for t, c in zip(h["t"], h["c"]):
        m = src.setdefault(dt.datetime.fromtimestamp(t, JST).strftime("%Y-%m"), [0, 0.0])
        m[0] += 1; m[1] += c
    tset = set(h["t"])
    gaps = sum(1 for x in range(h["t"][0], h["t"][-1], 3600) if x not in tset and logic.dmm_open(x) and logic.dmm_open(x + 3600))

    sa = st[sig["t"]] if sig else None
    return {
        "src": {"bars": len(h["t"]), "gaps": gaps, "fill": hr.get("fill"), "tries": hr.get("tries"), "gapList": [x for x in range(h["t"][0], h["t"][-1], 3600) if x not in tset and logic.dmm_open(x) and logic.dmm_open(x + 3600)], "month": {k: [v[0], round(v[1], 2)] for k, v in sorted(src.items())}},
        "t": tlast, "price": rp(cur["c"]), "live": {"p": rp(live), "t": hr["t"][-1]},
        "rsi": round(cur["rsi"], 1), "rsiPrev": round(st[prev_t]["rsi"], 1),
        "atr": rp(cur["atr"]), "atrPips": round(cur["atr"] / PIP, 1),
        "sig": {"dir": sig["dir"], "t": sig["t"], "from": round(sig["from"], 1), "to": round(sig["to"], 1),
                "price": rp(sa["c"]), "atr": rp(sa["atr"]), "atrPips": round(sa["atr"] / PIP, 1),
                "exit": logic.exit_time(sig["t"]), "yenOk": sig["yenOk"], "trendOk": sig["trendOk"], "trend": sig["trend"],
                "rateOk": sig["rateOk"], "rate": sig["rate"],
                "yen": {k: None if v is None else round(v, 2) for k, v in sig["yen"].items()}} if sig else None,
        "yen": {k: None if v is None else round(v, 2) for k, v in yen_at(tlast).items()},
        "trend": trend_at(tlast),
        "rate": rate_at(tlast),
        "trig": {"buy": rp(tb), "sell": rp(ts)},
        "active": active,
        "swap": swap,
        "chart": {"t": s["t"][max(0, k - 89):k + 1], "c": [rp(x) for x in C[-90:]],
                  "r": [round(x, 1) for x in rs[-90:]],
                  "ev": [{"t": e["t"], "dir": e["dir"]} for e in evok if e["fresh"] and e["t"] >= s["t"][max(0, k - 89)]]},
        "ref": {"bb": round((C[k] - bb[0]) / (bb[2] - bb[0]) * 100) if bb and bb[2] > bb[0] else None,
                "ma": (1 if s5 > s25 else -1) if s25 else None,
                "macd": (1 if mc[0] > mc[1] else -1) if mc else None,
                "dev25": round((C[k] - s25) / s25 * 100, 2) if s25 else None,
                "h4": resample_rsi(h, 4), "h8": resample_rsi(h, 8)},
        "stats": {
            "roll": {**(logic.stats(roll) or {"n": 0}), "from": min(x["t"] for x in roll) if roll else h["t"][0],
                     "buy": logic.stats([t for t in roll if t["dir"] == 1]),
                     "sell": logic.stats([t for t in roll if t["dir"] == -1])},
            "delay": delay,
            # 資金に対する増え方（1回のリスク＝資金の1%あたり。画面で設定のリスク%を掛ける）
            "money": {"roll": logic.equity([{**x, "t1": x["tx"]} for x in roll]), "long": logic.equity(lt)},
            "long": {**logic.stats(lt), "from": min(t["date"] for t in lt)[:4],
                     "buy": logic.stats([t for t in lt if t["dir"] == 1]),
                     "sell": logic.stats([t for t in lt if t["dir"] == -1]),
                     "eras": [{"name": nm, **(between(a, z) or {})} for nm, a, z in ERAS],
                     "years": [{"y": y, "n": len(v), "sum": round(sum(t["ret"] for t in v), 1)}
                               for y, v in sorted(years.items())]},
        },
        "recent": [{"t": x["t"], "tx": x["tx"], "dir": x["dir"], "ret": round(x["ret"], 2), "how": x["how"]}
                   for x in roll[-12:]][::-1],
    }


def main():
    use_cache = "--cache" in sys.argv
    now = dt.datetime.now(dt.timezone.utc)
    if use_cache:
        now = dt.datetime.fromtimestamp(json.load(io.open(os.path.join(HERE, "research", "cache", "yahoo_h_USDJPY.json")))["t"][-1] + 1800, dt.timezone.utc)
    try:
        hr, d, irx, dxy = load(use_cache)
        body = compute(hr, d, irx, dxy, now)
    except Exception as e:
        # 取れなかった時は止まる。data 枝の前回の結果がそのまま残る
        raise SystemExit(f"計算できなかった（前回の data.json を残す）: {e}")
    out = {"updated": now.astimezone(JST).strftime("%Y-%m-%d %H:%M"), "updatedTs": int(now.timestamp()),
           "pair": "USDJPY",
           "rule": {"rsiN": logic.RSI_N, "buyAt": logic.BUY_AT, "sellAt": logic.SELL_AT, "slAtr": logic.SL_ATR,
                    "hold": logic.HOLD, "best": logic.ENTRY_BEST_H, "limit": logic.ENTRY_LIMIT_H, "spread": SPREAD,
                    "yenN": logic.YEN_N, "trendN": logic.TREND_N, "trendK": logic.TREND_K, "highNear": logic.HIGH_NEAR,
                    "rateN": logic.RATE_N, "rateUp": logic.RATE_UP},
           **body}
    io.open(os.path.join(HERE, "data.json"), "w", encoding="utf-8").write(
        json.dumps(out, ensure_ascii=False, separators=(",", ":")))
    r, L = out["stats"]["roll"], out["stats"]["long"]
    print(f"{dt.datetime.fromtimestamp(out['t'], JST):%m-%d %H:%M} RSI {out['rsi']} サイン {out['sig']['dir'] if out['sig'] else 0}"
          f" | 1時間ごと {r['n']}回 PF{r.get('pf')} | 22年 {L['n']}回 PF{L['pf']} | スワップ 買い{out['swap']['buy']}円 売り{out['swap']['sell']}円", flush=True)


if __name__ == "__main__":
    main()
