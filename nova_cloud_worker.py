import os
import json
import time
import random
import datetime
import urllib.request
import urllib.parse

LOCAL_KEYS_FILE = r"C:\JarvisOS\keys.json"
STATE_FILE = "cloud_state.json"

def get_secret(env_name, local_key):
    val = os.environ.get(env_name, "").strip()
    if not val and os.path.exists(LOCAL_KEYS_FILE):
        try:
            with open(LOCAL_KEYS_FILE, "r") as f:
                val = json.load(f).get(local_key, "").strip()
        except Exception:
            pass
    return val

GEMINI_KEY = get_secret("GEMINI_API_KEY", "gemini")
TG_TOKEN = get_secret("TELEGRAM_TOKEN", "telegram_token")
TG_CHAT_ID = get_secret("TELEGRAM_CHAT_ID", "telegram_chat_id")

INDIA_SYMS = ["^NSEI", "^NSEBANK", "RELIANCE.NS", "TCS.NS", "HDFCBANK.NS", "INFY.NS", "ICICIBANK.NS", "SBIN.NS", "TATAMOTORS.NS"]
GLOBAL_SYMS = ["NVDA", "TSLA", "AAPL", "BTC-USD", "ETH-USD", "SOL-USD"]

def load_state():
    default = {"last_update_id": 0, "paper_trades": [], "daily_date": "", "daily_count": 0}
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                default.update(json.load(f))
        except Exception:
            pass
    return default

def save_state(st):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(st, f, indent=2)

def tg_send(text):
    if not TG_TOKEN or not TG_CHAT_ID:
        print("Missing Telegram Token/Chat ID!")
        return
    url = f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage"
    data = json.dumps({"chat_id": TG_CHAT_ID, "text": text[:4000]}).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=8.0)
    except Exception as e:
        print("TG Send Error:", e)

def tg_check_commands(st):
    if not TG_TOKEN:
        return []
    cmds = []
    offset = st.get("last_update_id", 0) + 1
    try:
        url = f"https://api.telegram.org/bot{TG_TOKEN}/getUpdates?offset={offset}&timeout=2"
        res = json.loads(urllib.request.urlopen(url, timeout=6.0).read().decode("utf-8"))
        for upd in res.get("result", []):
            st["last_update_id"] = max(st["last_update_id"], upd["update_id"])
            msg = upd.get("message", {})
            if str(msg.get("chat", {}).get("id", "")) == str(TG_CHAT_ID):
                txt = (msg.get("text") or "").strip().lower()
                if txt:
                    cmds.append(txt)
    except Exception:
        pass
    return cmds

def fetch_bars(symbol, interval="5m", rng="5d"):
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol)}?interval={interval}&range={rng}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    data = json.loads(urllib.request.urlopen(req, timeout=6.0).read().decode("utf-8"))
    q = data["chart"]["result"][0]["indicators"]["quote"][0]
    return [{"o": float(o), "h": float(h), "l": float(l), "c": float(c)} for o, h, l, c in zip(q.get("open", []), q.get("high", []), q.get("low", []), q.get("close", [])) if None not in (o, h, l, c)]

def ema(vals, p):
    if len(vals) < p:
        return vals[-1]
    k, e = 2 / (p + 1), sum(vals[:p]) / p
    for v in vals[p:]:
        e = (v * k) + (e * (1 - k))
    return e

def rsi(vals, p=14):
    if len(vals) < p + 1:
        return 50.0
    g = [max(0.0, vals[i] - vals[i - 1]) for i in range(-p, 0)]
    l = [max(0.0, vals[i - 1] - vals[i]) for i in range(-p, 0)]
    ag, al = sum(g) / p, sum(l) / p
    return 99.0 if al == 0 else 100.0 - (100.0 / (1.0 + (ag / al)))

def time_machine(bars, entry, stop, target, side="BUY", sims=1200):
    if len(bars) < 30:
        return 50.0
    rets = [(bars[i]["c"] - bars[i-1]["c"]) / bars[i-1]["c"] for i in range(1, len(bars)) if bars[i-1]["c"] > 0]
    wins = 0
    for _ in range(sims):
        px = entry
        for _ in range(24):
            px *= (1.0 + random.choice(rets))
            if side == "BUY":
                if px >= target: wins += 1; break
                if px <= stop: break
            else:
                if px <= target: wins += 1; break
                if px >= stop: break
    return round((wins / sims) * 100.0, 1)

def scan_market(symbols):
    cands = []
    for sym in symbols:
        try:
            bars = fetch_bars(sym, "5m", "5d")
            if len(bars) < 30:
                continue
            closes = [b["c"] for b in bars]
            e9, e21, r = ema(closes, 9), ema(closes, 21), rsi(closes, 14)
            atr = sum(b["h"] - b["l"] for b in bars[-14:]) / 14.0
            if atr <= 0:
                continue
            side = "BUY" if (e9 > e21 and 44 <= r <= 68) else ("SELL" if (e9 < e21 and 32 <= r <= 56) else None)
            if not side:
                continue
            entry = round(bars[-1]["c"], 2)
            stop = round(entry - 1.2 * atr if side == "BUY" else entry + 1.2 * atr, 2)
            target = round(entry + 2.4 * atr if side == "BUY" else entry - 2.4 * atr, 2)
            odds = time_machine(bars, entry, stop, target, side)
            cands.append({"symbol": sym, "side": side, "entry": entry, "stop": stop, "target": target, "rsi": round(r, 1), "odds": odds})
        except Exception:
            continue
    cands.sort(key=lambda x: x["odds"], reverse=True)
    return [c for c in cands if c["odds"] >= 42.0][:2] or cands[:2]

def update_pnl(st, today_ist):
    tot = 0.0
    lines = []
    for tr in st["paper_trades"]:
        if tr["date"] == today_ist:
            try:
                cur = fetch_bars(tr["symbol"], "5m", "1d")[-1]["c"]
                pnl = ((cur - tr["entry"]) if tr["side"] == "BUY" else (tr["entry"] - cur)) * tr["qty"]
                tr["pnl"] = round(pnl, 2)
                if tr["status"] == "OPEN":
                    if (tr["side"] == "BUY" and cur >= tr["target"]) or (tr["side"] == "SELL" and cur <= tr["target"]):
                        tr["status"] = "TARGET_HIT"
                    elif (tr["side"] == "BUY" and cur <= tr["stop"]) or (tr["side"] == "SELL" and cur >= tr["stop"]):
                        tr["status"] = "SL_HIT"
            except Exception:
                pass
            tot += tr.get("pnl", 0.0)
            lines.append(f"• {tr['side']} {tr['symbol']} @ {tr['entry']} -> P&L: {tr.get('pnl', 0.0)} [{tr['status']}]")
    return round(tot, 2), lines

def gemini_quick_idea(prompt_txt):
    if not GEMINI_KEY:
        return "Add GEMINI_API_KEY secret for AI client ideas."
    for gm in ("gemini-3.5-flash-lite", "gemini-3.8-flash"):
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{gm}:generateContent?key={GEMINI_KEY}"
            payload = json.dumps({"contents": [{"parts": [{"text": prompt_txt}]}], "generationConfig": {"maxOutputTokens": 180}}).encode("utf-8")
            req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
            res = json.loads(urllib.request.urlopen(req, timeout=10.0).read().decode("utf-8"))
            return res["candidates"][0]["content"]["parts"][0]["text"].strip()
        except Exception:
            continue
    return "Cloud AI standby."

def main():
    ist_now = datetime.datetime.utcnow() + datetime.timedelta(hours=5, minutes=30)
    today_ist = ist_now.strftime("%Y-%m-%d")
    hr, mn = ist_now.hour, ist_now.minute
    st = load_state()

    if st.get("daily_date") != today_ist:
        st["daily_date"] = today_ist
        st["daily_count"] = 0

    cmds = tg_check_commands(st)

    if any("profit" in c or "pnl" in c for c in cmds) or (hr == 15 and mn >= 25):
        tot, lines = update_pnl(st, today_ist)
        msg = f"📊 NOVA 24/7 EOD REPORT ({ist_now.strftime('%d %b %I:%M %p IST')})\n"
        msg += ("\n".join(lines) if lines else "No paper trades opened today.") + f"\n\n💰 Total Today P&L: {tot}"
        tg_send(msg)
    elif any("client" in c or "growth" in c for c in cmds):
        idea = gemini_quick_idea("Give 1 sharp agency client pitch idea for Indian/US businesses today in 3 short lines.")
        tg_send(f"🤝 NOVA GROWTH TEAM (24/7 CLOUD):\n{idea}")
    else:
        is_india_open = (9 <= hr <= 15) and (ist_now.weekday() < 5)
        market_name = "INDIA NSE" if (is_india_open or any("india" in c for c in cmds)) else "GLOBAL / CRYPTO"
        syms = INDIA_SYMS if market_name == "INDIA NSE" else GLOBAL_SYMS

        picks = scan_market(syms)
        lines = [f"🤖 NOVA 24/7 CLOUD REPORT ({ist_now.strftime('%d %b %I:%M %p IST')})", f"🌐 Market: {market_name}"]
        for p in picks:
            lines.append(f"• {p['side']} {p['symbol']} @ {p['entry']} | SL: {p['stop']} | TGT: {p['target']} | TimeMachine: {p['odds']}%")
            if st["daily_count"] < 2 and p["odds"] >= 42.0:
                st["paper_trades"].append({"date": today_ist, "symbol": p["symbol"], "side": p["side"], "entry": p["entry"], "stop": p["stop"], "target": p["target"], "qty": 10, "status": "OPEN", "pnl": 0.0})
                st["daily_count"] += 1

        tot, pnl_lines = update_pnl(st, today_ist)
        if pnl_lines:
            lines.append("\n📈 Active Paper Trades:")
            lines.extend(pnl_lines)
            lines.append(f"💰 Live Paper P&L: {tot}")

        if hr % 8 == 0 or not cmds:
            tip = gemini_quick_idea("In 2 short crisp sentences, give 1 daily business/agency growth action for NOVA AI Labs today.")
            lines.append(f"\n🤝 Growth Tip:\n{tip}")

        tg_send("\n".join(lines))

    save_state(st)
    print("24/7 Cloud Worker run finished!")

if __name__ == "__main__":
    main()
