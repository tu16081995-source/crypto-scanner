import os
import time
import requests

OKX = "https://www.okx.com"
BIN = "https://data-api.binance.vision"
MAX_COINS = 600
MIN_VOL_USDT = 3000000
NEAR_EMA = 5.0
MIN_SCORE = 2
STABLES = {"USDC", "DAI", "TUSD", "FDUSD", "USDD", "PYUSD", "USDG",
           "USDP", "EUR", "AEUR", "USD1", "XUSD", "U"}
TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")


def get(url, params):
    time.sleep(0.15)
    return requests.get(url, params=params, timeout=20).json()


def okx_candles(sym):
    r = get(OKX + "/api/v5/market/candles",
            {"instId": sym, "bar": "1Dutc", "limit": "300"})
    rows = [x for x in r.get("data", []) if x[8] == "1"]
    rows.reverse()
    return [(float(x[1]), float(x[2]), float(x[3]),
             float(x[4]), float(x[5])) for x in rows]


def bin_candles(sym):
    r = get(BIN + "/api/v3/klines",
            {"symbol": sym, "interval": "1d", "limit": "300"})
    now = time.time() * 1000
    rows = [x for x in r if x[6] < now]
    return [(float(x[1]), float(x[2]), float(x[3]),
             float(x[4]), float(x[5])) for x in rows]


def okx_list():
    t = get(OKX + "/api/v5/market/tickers", {"instType": "SPOT"})["data"]
    out = {}
    for x in t:
        if not x["instId"].endswith("-USDT"):
            continue
        base = x["instId"].split("-")[0]
        if base in STABLES or float(x["volCcy24h"]) < MIN_VOL_USDT:
            continue
        out[base] = ("OKX", x["instId"], float(x["volCcy24h"]))
    return out


def bin_list():
    t = get(BIN + "/api/v3/ticker/24hr", {})
    out = {}
    bad = ("UP", "DOWN", "BULL", "BEAR")
    for x in t:
        s = x["symbol"]
        if not s.endswith("USDT"):
            continue
        base = s[:-4]
        if base in STABLES or base.endswith(bad):
            continue
        v = float(x["quoteVolume"])
        if v < MIN_VOL_USDT:
            continue
        out[base] = ("BIN", s, v)
    return out


def ema(values, n):
    k = 2 / (n + 1)
    e = values[0]
    for v in values[1:]:
        e = v * k + e * (1 - k)
    return e


def rsi(closes, n=6):
    gains, losses = [], []
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        gains.append(max(d, 0))
        losses.append(max(-d, 0))
    ag = sum(gains[:n]) / n
    al = sum(losses[:n]) / n
    for i in range(n, len(gains)):
        ag = (ag * (n - 1) + gains[i]) / n
        al = (al * (n - 1) + losses[i]) / n
    if al == 0:
        return 100.0
    return 100 - 100 / (1 + ag / al)


def analyze(name, cs):
    if len(cs) < 210:
        return None
    closes = [x[3] for x in cs]
    es = [ema(closes, 34), ema(closes, 89), ema(closes, 200)]
    po, ph, pl, pc, pv = cs[-2]
    o, h, l, c, v = cs[-1]
    if c == o:
        return None
    side = None
    if pc > po and c < o and o >= pc and c <= po and c < min(es):
        side, sl = "SHORT", h
        dist = (min(es) - c) / c * 100
    elif pc < po and c > o and o <= pc and c >= po and c > max(es):
        side, sl = "LONG", l
        dist = (c - max(es)) / c * 100
    if not side:
        return None
    risk = abs(sl - c)
    if risk == 0 or risk / c * 100 < 0.5:
        return None
    body = abs(c - o)
    avg_body = sum(abs(x[3] - x[0]) for x in cs[-12:-2]) / 10
    avg_vol = sum(x[4] for x in cs[-22:-2]) / 20
    r6 = rsi(closes, 6)
    score, why = 0, []
    if body >= avg_body:
        score += 1
        why.append("thân nến lớn hơn trung bình")
    if v >= 1.2 * avg_vol:
        score += 1
        why.append("volume cao")
    if dist <= NEAR_EMA:
        score += 1
        why.append("gần EMA")
    if (side == "SHORT" and r6 >= 25) or (side == "LONG" and r6 <= 75):
        score += 1
        why.append("RSI chưa cực đoan")
    sgn = -1 if side == "SHORT" else 1
    return {
        "inst": name, "side": side, "entry": c, "sl": sl,
        "risk_pct": risk / c * 100, "dist": dist, "rsi": r6,
        "tp2": c + sgn * 2 * risk, "tp3": c + sgn * 3 * risk,
        "score": score, "why": why,
    }


def send(text):
    print(text)
    if not (TOKEN and CHAT_ID):
        return
    requests.post(
        f"https://api.telegram.org/bot{TOKEN}/sendMessage",
        data={"chat_id": CHAT_ID, "text": text[:4000]},
        timeout=15,
    )


def main():
    coins = {}
    note = ""
    try:
        coins.update(okx_list())
    except Exception as e:
        note += "OKX lỗi. "
        print("okx", e)
    try:
        b = bin_list()
        coins.update(b)
        if not b:
            note += "Binance không trả dữ liệu. "
    except Exception as e:
        note += "Binance không truy cập được. "
        print("bin", e)
    items = sorted(coins.items(), key=lambda kv: -kv[1][2])[:MAX_COINS]
    nb = sum(1 for _, v in items if v[0] == "BIN")
    found = []
    for base, (src, sym, vol) in items:
        try:
            cs = bin_candles(sym) if src == "BIN" else okx_candles(sym)
            res = analyze(f"{base}-USDT ({src})", cs)
            if res:
                found.append(res)
        except Exception as e:
            print("loi", sym, e)
    found.sort(key=lambda r: (-r["score"], r["side"] != "SHORT", r["dist"]))
    picks = [r for r in found if r["score"] >= MIN_SCORE][:2]
    head = (f"(Đã quét {len(items)} coin: Binance {nb}, "
            f"OKX {len(items) - nb}. Khối lượng từ 3 triệu USDT)\n"
            f"Nhấn chìm ngoài 3 EMA: {len(found)} coin, "
            f"đạt từ {MIN_SCORE}/4 điểm: "
            f"{sum(1 for r in found if r['score'] >= MIN_SCORE)} coin\n")
    if note:
        head += f"Lưu ý: {note}\n"
    if not picks:
        send(head + "Không có kèo đủ điểm hôm nay.\n"
             "Không có kèo thì nghỉ, đừng ép vào lệnh.")
        return
    msg = "Kèo nhấn chìm, nến ngày vừa đóng\n" + head
    msg += "Theo backtest: SHORT có lợi thế, LONG gần hòa vốn.\n"
    for i, r in enumerate(picks, 1):
        tag = "" if r["side"] == "SHORT" else " (kèo yếu hơn)"
        msg += (
            f"\n{i}) {r['inst']} - {r['side']}{tag} "
            f"(điểm {r['score']}/4)\n"
            f"Vào ~{r['entry']:.6g}\n"
            f"SL tham khảo (đỉnh/đáy nến): {r['sl']:.6g} "
            f"({r['risk_pct']:.1f}%)\n"
            f"TP 2R: {r['tp2']:.6g} | TP 3R: {r['tp3']:.6g}\n"
            f"Cách EMA gần nhất: {r['dist']:.1f}% | "
            f"RSI6: {r['rsi']:.0f}\n"
            f"Lý do: {'; '.join(r['why'])}\n"
        )
    msg += ("\nTự xem biểu đồ, vùng cung cầu và SL trước khi vào lệnh. "
            "Không phải lời khuyên đầu tư.")
    send(msg)


main()
