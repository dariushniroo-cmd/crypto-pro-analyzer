import sqlite3, requests
from flask import Flask, request, jsonify, render_template_string

app = Flask(__name__)
SUBSCRIPTION_PRICE = 10.0
TOLERANCE = 1.5

WALLETS = {
    "TRC20": "TTVqyrdG66kM96fh2pt11Kr32kSPo71woP",
    "BEP20": "0x1020f25cD7f1e38BAcb41A0aeea44046B2bab504",
    "Polygon": "0x1020f25cD7f1e38BAcb41A0aeea44046B2bab504",
    "TON": "UQCePItMe9eJV1xKOyP0C1eGoXdeN6ia20yuuc6QMOPFOTrC",
    "ERC20": "0x1020f25cD7f1e38BAcb41A0aeea44046B2bab504"
}
USDT_CONTRACTS = {
    "TRC20": "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t",
    "BEP20": "0x55d398326f99059ff775485246999027b3197955",
    "Polygon": "0xc2132d05d31c914a87c6611c10748aeb04b58e8f",
    "ERC20": "0xdac17f958d2ee523a2206206994597c13d831ec7"
}
def init_db():
    conn = sqlite3.connect("payments.db")
    conn.execute("CREATE TABLE IF NOT EXISTS verified_txids (txid TEXT PRIMARY KEY, network TEXT, amount REAL)")
    conn.commit()
    conn.close()
init_db()

def is_txid_used(txid):
    conn = sqlite3.connect("payments.db")
    res = conn.execute("SELECT 1 FROM verified_txids WHERE txid = ?", (txid,)).fetchone() is not None
    conn.close()
    return res

def save_txid(txid, network, amount):
    conn = sqlite3.connect("payments.db")
    conn.execute("INSERT INTO verified_txids VALUES (?, ?, ?)", (txid, network, amount))
    conn.commit()
    conn.close()

def verify_trc20(txid):
    try:
        data = requests.get(f"https://apilist.tronscanapi.com/api/transaction-info?hash={txid}", timeout=12).json()
        if data.get("contractRet") != "SUCCESS": return False, "TX failed or not found."
        for tr in data.get("trc20TransferInfo", []):
            if tr.get("contract_address") == USDT_CONTRACTS["TRC20"] and tr.get("to_address") == WALLETS["TRC20"]:
                amt = float(tr.get("amount_str", 0)) / (10 ** int(tr.get("decimals", 6)))
                return (True, amt) if amt >= SUBSCRIPTION_PRICE - TOLERANCE else (False, f"Low amount: {amt}")
        return False, "Wallet mismatch."
    except Exception as e: return False, str(e)
def verify_evm(txid, net):
    urls = {
        "BEP20": f"https://api.routescan.io/v2/network/mainnet/evm/56/etherscan/api?module=proxy&action=eth_getTransactionReceipt&txhash={txid}",
        "Polygon": f"https://polygon.blockscout.com/api/v2/transactions/{txid}",
        "ERC20": f"https://eth.blockscout.com/api/v2/transactions/{txid}"
    }
    w, c, m = WALLETS[net].lower(), USDT_CONTRACTS[net].lower(), SUBSCRIPTION_PRICE - TOLERANCE
    try:
        data = requests.get(urls[net], timeout=12).json()
        if net in ["Polygon", "ERC20"]:
            if data.get("status") != "ok": return False, "TX failed."
            for tr in data.get("token_transfers", []):
                if tr.get("token", {}).get("address", "").lower() == c and tr.get("to", {}).get("hash", "").lower() == w:
                    amt = float(tr.get("total", {}).get("value", 0)) / (10 ** int(tr.get("token", {}).get("decimals", 6)))
                    return (True, amt) if amt >= m else (False, f"Low amount: {amt}")
            return False, "USDT transfer not found."
        res = data.get("result", {})
        if not res or res.get("status") != "0x1": return False, "BSC TX failed."
        for log in res.get("logs", []):
            t = log.get("topics", [])
            if log.get("address", "").lower() == c and len(t) >= 3 and ("0x" + t[2][-40:].lower()) == w:
                amt = int(log.get("data", "0x0"), 16) / (10 ** 18)
                return (True, amt) if amt >= m else (False, f"Low amount: {amt}")
        return False, "BEP20 wallet mismatch."
    except Exception as e: return False, str(e)

def verify_ton(txid):
    try:
        data = requests.get(f"https://tonapi.io/v2/blockchain/transactions/{txid}", timeout=12).json()
        if not data.get("success"): return False, "TON TX failed."
        for msg in data.get("out_msgs", []):
            b = msg.get("decoded_body", {})
            if WALLETS["TON"][-20:] in str(b.get("destination", "")) or WALLETS["TON"][-20:] in str(msg):
                amt = float(b.get("amount", 0)) / (10 ** 6)
                return (True, amt) if amt >= SUBSCRIPTION_PRICE - TOLERANCE else (False, f"Low amount: {amt}")
        return False, "TON USDT not verified."
    except Exception as e: return False, str(e)

@app.route("/api/verify_payment", methods=["POST"])
def verify_payment():
    req = request.get_json(silent=True) or {}
    txid, net = req.get("txid", "").strip(), req.get("network", "TRC20").strip()
    if len(txid) < 15: return jsonify({"success": False, "message": "Invalid TXID."})
    if is_txid_used(txid): return jsonify({"success": False, "message": "TXID already used!"})
    ok, res = verify_trc20(txid) if net == "TRC20" else (verify_ton(txid) if net == "TON" else verify_evm(txid, net))
    if ok:
        save_txid(txid, net, res)
        return jsonify({"success": True, "message": f"Verified {round(res, 2)} USDT on {net}! VIP Unlocked."})
    return jsonify({"success": False, "message": res})
def calc_ema(p, n):
    if len(p) < n: return sum(p) / len(p)
    k, e = 2 / (n + 1), sum(p[:n]) / n
    for x in p[n:]: e = x * k + e * (1 - k)
    return e

def calc_rsi(p, n=14):
    if len(p) <= n: return 50.0
    g = [max(p[i] - p[i-1], 0) for i in range(1, len(p))]
    l = [max(p[i-1] - p[i], 0) for i in range(1, len(p))]
    ag, al = sum(g[:n]) / n, sum(l[:n]) / n
    for i in range(n, len(g)):
        ag, al = (ag * (n - 1) + g[i]) / n, (al * (n - 1) + l[i]) / n
    return 100.0 if al == 0 else round(100 - (100 / (1 + ag / al)), 2)

@app.route("/api/analyze")
def analyze():
    sym, tf, vip = request.args.get("symbol", "ETH-USDT"), request.args.get("tf", "1hour"), request.args.get("vip", "0") == "1"
    if not vip and (sym not in ["ETH-USDT", "BTC-USDT"] or tf not in ["1hour", "4hour"]):
        return jsonify({"error": "VIP subscription required."}), 403
    try:
        if sym.startswith("FX:"):
            yf_sym = sym.replace("FX:", "")
            tf_map = {"1min": ("1m", "1d"), "5min": ("5m", "5d"), "15min": ("15m", "5d"), "30min": ("30m", "1mo"), "1hour": ("60m", "1mo"), "4hour": ("60m", "3mo"), "1day": ("1d", "1y"), "1week": ("1wk", "2y")}
            iv, rng = tf_map.get(tf, ("60m", "1mo"))
            res_y = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{yf_sym}?interval={iv}&range={rng}", headers={"User-Agent": "Mozilla/5.0"}, timeout=10).json()["chart"]["result"][0]
            ts = res_y.get("timestamp", [])
            q = res_y["indicators"]["quote"][0]
            candles = [{"time": int(ts[i]), "open": round(float(q["open"][i]), 4), "high": round(float(q["high"][i]), 4), "low": round(float(q["low"][i]), 4), "close": round(float(q["close"][i]), 4)} for i in range(len(ts)) if q["close"][i] is not None][-100:]
            if not candles: return jsonify({"error": "Forex data unavailable."}), 500
        else:
            raw = requests.get(f"https://api.kucoin.com/api/v1/market/candles?type={tf}&symbol={sym}", timeout=10).json().get("data", [])
            if not raw: return jsonify({"error": "Market data unavailable."}), 500
            raw.reverse()
            candles = [{"time": int(x[0]), "open": float(x[1]), "high": float(x[3]), "low": float(x[4]), "close": float(x[2])} for x in raw[-100:]]
        closes = [c["close"] for c in candles]
        last, rsi, e20, e50 = closes[-1], calc_rsi(closes), round(calc_ema(closes, 20), 4), round(calc_ema(closes, 50), 4)
        sig, sl, tp1, tp2 = ("BUY / LONG", round(last*0.985, 4), round(last*1.015, 4), round(last*1.03, 4)) if (e20 > e50 and rsi < 70) else (("SELL / SHORT", round(last*1.015, 4), round(last*0.985, 4), round(last*0.97, 4)) if (e20 < e50 and rsi > 30) else ("NEUTRAL", round(last*0.99, 4), round(last*1.01, 4), round(last*1.02, 4)))
        return jsonify({"symbol": sym, "tf": tf, "signal": sig, "entry": last, "tp1": tp1, "tp2": tp2, "sl": sl, "rsi": rsi, "ema20": e20, "ema50": e50, "candles": candles})
    except Exception as e: return jsonify({"error": str(e)}), 500

TRANSLATIONS = {
    "en": {"dir": "ltr", "title": "Smart Crypto & Forex Analyzer", "analyze_btn": "Analyze & Draw Chart", "vip_title": "VIP Pro Access", "vip_desc": "Select USDT network and transfer amount:", "select_net": "Select Network:", "copy_btn": "Copy Wallet Address", "copied": "Copied!", "txid_ph": "Enter Transaction Hash (TXID)", "verify_btn": "Verify Payment & Activate VIP", "vip_active": "VIP Subscription Active"},
    "es": {"dir": "ltr", "title": "Analizador Crypto y Forex", "analyze_btn": "Analizar y Graficar", "vip_title": "Acceso VIP Pro", "vip_desc": "Seleccione red USDT y transfiera:", "select_net": "Seleccionar Red:", "copy_btn": "Copiar Direcci\u00f3n", "copied": "\u00a1Copiado!", "txid_ph": "Ingrese Hash (TXID)", "verify_btn": "Verificar Pago y Activar VIP", "vip_active": "Suscripci\u00f3n VIP Activa"},
    "fr": {"dir": "ltr", "title": "Analyseur Crypto & Forex", "analyze_btn": "Analyser et Tracer", "vip_title": "Acc\u00e8s VIP Pro", "vip_desc": "Choisissez le r\u00e9seau USDT:", "select_net": "R\u00e9seau:", "copy_btn": "Copier l'Adresse", "copied": "Copi\u00e9!", "txid_ph": "Entrez le TXID", "verify_btn": "V\u00e9rifier et Activer VIP", "vip_active": "Abonnement VIP Actif"},
    "de": {"dir": "ltr", "title": "Krypto & Forex Analysator", "analyze_btn": "Analysieren & Zeichnen", "vip_title": "VIP Pro Zugang", "vip_desc": "USDT-Netzwerk w\u00e4hlen:", "select_net": "Netzwerk:", "copy_btn": "Adresse Kopieren", "copied": "Kopiert!", "txid_ph": "TXID eingeben", "verify_btn": "Zahlung Pr\u00fcfen & VIP", "vip_active": "VIP-Abonnement Aktiv"},
    "it": {"dir": "ltr", "title": "Analizzatore Crypto & Forex", "analyze_btn": "Analizza e Disegna", "vip_title": "Accesso VIP Pro", "vip_desc": "Seleziona rete USDT:", "select_net": "Rete:", "copy_btn": "Copia Indirizzo", "copied": "Copiato!", "txid_ph": "Inserisci TXID", "verify_btn": "Verifica e Attiva VIP", "vip_active": "Abbonamento VIP Attivo"},
    "fa": {"dir": "rtl", "title": "\u062a\u062d\u0644\u06cc\u0644\u06af\u0631 \u06a9\u0631\u06cc\u067e\u062a\u0648 \u0648 \u0641\u0627\u0631\u06a9\u0633", "analyze_btn": "\u0634\u0631\u0648\u0639 \u062a\u062d\u0644\u06cc\u0644 \u0648 \u0646\u0645\u0648\u062f\u0627\u0631", "vip_title": "\u0646\u0633\u062e\u0647 \u0648\u06cc\u0698\u0647 VIP", "vip_desc": "\u0634\u0628\u06a9\u0647 \u0631\u0627 \u0627\u0646\u062a\u062e\u0627\u0628 \u0648 \u0648\u0627\u0631\u06cc\u0632 \u06a9\u0646\u06cc\u062f:", "select_net": "\u0627\u0646\u062a\u062e\u0627\u0628 \u0634\u0628\u06a9\u0647:", "copy_btn": "\u06a9\u067e\u06cc \u0622\u062f\u0631\\u0633 \u0648\u0644\\u062a", "copied": "\u06a9\u067e\u06cc \u0634\u062f!", "txid_ph": "\u06a9\u062f \u067e\u06cc\u06af\u06cc\u0631\u06cc (TXID)", "verify_btn": "\u062a\u0623\u06cc\u06cc\u062f \u067e\u0631\u062f\u0627\u062e\u062a \u0648 VIP", "vip_active": "\u0627\u0634\u062a\u0631\u0627\u06a9 VIP \u0641\u0639\u0627\u0644 \u0627\u0633\u062a"},
    "ar": {"dir": "rtl", "title": "\u0645\u062d\u0644\u0644 \u0627\u0644\u0639\u0645\u0644\u0627\u062a \u0648\u0627\u0644\\u0641\u0648\u0631\u0643\u0633", "analyze_btn": "\u0628\u062f\u0621 \u0627\u0644\u062a\u062d\u0644\u064a\u0644", "vip_title": "\u0627\u0644\u0646\u0633\u062e\u0629 VIP", "vip_desc": "\u0627\u062e\u062a\u0631 \\u0627\u0644\u0634\u0628\u0643\u0629 \u0648\u062d\u0648\u0644:", "select_net": "\u0627\u0644\u0634\u0628\u0643\u0629:", "copy_btn": "\u0646\u0633\u062e \u0627\u0644\u0639\u0646\u0648\u0627\u0646", "copied": "\u062a\u0645 \u0627\u0644\u0646\u0633\u062e!", "txid_ph": "\u0631\u0645\u0632 \u0627\u0644\u0645\u0639\u0627\u0645\u0644\u0629 (TXID)", "verify_btn": "\u062a\u0623\u0643\u064a\u062f \u0648\u062a\u0641\u0639\u064a\u0644 VIP", "vip_active": "\u0627\u0634\u062a\u0631\u0627\u0643 VIP \u0646\u0634\u0637"},
    "tr": {"dir": "ltr", "title": "Kripto & Forex Analiz", "analyze_btn": "Analiz Et ve \u00c7iz", "vip_title": "VIP Pro Eri\u015fim", "vip_desc": "USDT a\u011f\\u0131n\u0131 se\u00e7in:", "select_net": "A\u011f:", "copy_btn": "Adresi Kopyala", "copied": "Kopyaland\u0131!", "txid_ph": "TXID Girin", "verify_btn": "Do\u011frula ve VIP A\u00e7", "vip_active": "VIP Aktif"},
    "ru": {"dir": "ltr", "title": "\u041a\u0440\u0438\u043f\u0442\u043e \u0438 \u0424\u043e\u0440\u0435\u043a\u0441 \u0410\u043d\u0430\u043b\u0438\u0437", "analyze_btn": "\u0410\u043d\u0430\u043b\u0438\u0437 \u0438 \u0413\u0440\u0430\u0444\u0438\u043a", "vip_title": "VIP Pro \u0414\u043e\u0441\u0442\u0443\u043f", "vip_desc": "\u0412\u044b\u0431\u0435\u0440\u0438\u0442\u0435 \u0441\u0435\u0442\u044c USDT:", "select_net": "\u0421\u0435\u0442\u044c:", "copy_btn": "\u041a\u043e\u043f\u0438\u0440\u043e\u0432\u0430\u0442\u044c", "copied": "\u0421\u043a\u043e\u043f\u0438\u0440\u043e\u0432\u0430\u043d\u043e!", "txid_ph": "\u0412\u0432\u0435\u0434\u0438\u0442\u0435 TXID", "verify_btn": "\u041f\u0440\u043e\u0432\u0435\u0440\u0438\u0442\u044c \u0438 VIP", "vip_active": "VIP \u0430\u043a\u0442\u0438\u0432\u0435\u043d"},
    "zh": {"dir": "ltr", "title": "\u52a0\u5bc6\u8d27\u5e01\u4e0e\u5916\u6c47\u5206\u6790", "analyze_btn": "\u5206\u6790\u5e76\u7ed8\u56fe", "vip_title": "VIP \u4e13\u4e1a\u7248", "vip_desc": "\u9009\u62e9 USDT \u7f51\u7edc:", "select_net": "\u7f51\u7edc:", "copy_btn": "\u590d\u5236\u5730\u5740", "copied": "\u5df2\u590d\u5236!", "txid_ph": "\u8f93\u5165 TXID", "verify_btn": "\u9a8c\u8bc1\u5e76\u6fc0\u6d3b VIP", "vip_active": "VIP \u5df2\u6fc0\u6d3b"},
    "ja": {"dir": "ltr", "title": "\u4eee\u60f3\u901a\u8ca8\u30fbFX\u5206\u6790", "analyze_btn": "\u5206\u6790\u3068\u30c1\u30e3\u30fc\u30c8", "vip_title": "VIP \u30d7\u30ed\u7248", "vip_desc": "USDT\u30cd\u30c3\u30c8\u30ef\u30fc\u30af\u9078\u629e:", "select_net": "\u30cd\u30c3\u30c8\u30ef\u30fc\u30af:", "copy_btn": "\u30b3\u30d4\u30fc", "copied": "\u5b8c\u4e86!", "txid_ph": "TXID\u3092\u5165\u529b", "verify_btn": "\u78ba\u8a8d\u3057\u3066VIP\u6709\u52b9\u5316", "vip_active": "VIP\u6709\u52b9"},
    "ko": {"dir": "ltr", "title": "\uc554\ud638\ud654\ud3d0 \ubc0f \uc678\ud658 \ubd84\uc11d", "analyze_btn": "\ubd84\uc11d \ubc0f \ucc28\ud2b8", "vip_title": "VIP \ud504\ub85c", "vip_desc": "USDT \ub124\ud2b8\uc6cc\ud06c \uc120\ud0dd:", "select_net": "\ub124\ud2b8\uc6cc\ud06c:", "copy_btn": "\uc8fc\uc18c \ubcf5\uc0ac", "copied": "\ubcf5\uc0ac\ub428!", "txid_ph": "TXID \uc785\ub825", "verify_btn": "\ud655\uc778 \ubc0f VIP \ud65c\uc131\ud654", "vip_active": "VIP \ud65c\uc131\ud654\ub428"}
}

HTML_UI = """<!DOCTYPE html>
<html lang="{{ lang }}" dir="{{ t.dir }}">
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"><title>{{ t.title }}</title>
<script src="https://unpkg.com/lightweight-charts@4.1.1/dist/lightweight-charts.standalone.production.js"></script>
<style>
body { background:#0b0f19; color:#e2e8f0; font-family:sans-serif; margin:0; padding:16px; }
.header { display:flex; justify-content:space-between; align-items:center; margin-bottom:14px; }
.title { font-size:20px; font-weight:bold; color:#38bdf8; }
select, input, button { width:100%; padding:12px; margin:6px 0; border-radius:10px; border:1px solid #334155; background:#1e293b; color:#fff; font-size:15px; box-sizing:border-box; }
.btn-primary { background:#0284c7; border:none; font-weight:bold; cursor:pointer; }
.btn-green { background:#16a34a; border:none; font-weight:bold; cursor:pointer; }
.btn-copy { background:#334155; border:none; cursor:pointer; font-size:14px; }
.vip-box { background:linear-gradient(145deg,#1e1b4b,#172554); border:1px solid #4338ca; border-radius:14px; padding:16px; margin-top:16px; }
.wallet-addr { font-family:monospace; font-size:13px; background:#0f172a; padding:10px; border-radius:8px; word-break:break-all; color:#34d399; border:1px solid #1e293b; }
#chart { width:100%; height:340px; margin-top:14px; border-radius:10px; overflow:hidden; }
.stats { display:grid; grid-template-columns:repeat(2,1fr); gap:8px; margin-top:12px; }
.stat-card { background:#1e293b; padding:10px; border-radius:8px; font-size:13px; }
#msg { margin-top:10px; font-size:14px; text-align:center; font-weight:bold; }
</style></head>
<body>
<div class="header">
  <select style="width:auto;padding:6px 12px;" onchange="location.href='/?lang='+this.value"><option value="en" {% if lang=='en' %}selected{% endif %}>English</option><option value="es" {% if lang=='es' %}selected{% endif %}>Español</option><option value="fr" {% if lang=='fr' %}selected{% endif %}>Français</option><option value="de" {% if lang=='de' %}selected{% endif %}>Deutsch</option><option value="it" {% if lang=='it' %}selected{% endif %}>Italiano</option><option value="fa" {% if lang=='fa' %}selected{% endif %}>فارسی</option><option value="ar" {% if lang=='ar' %}selected{% endif %}>العربية</option><option value="tr" {% if lang=='tr' %}selected{% endif %}>Türkçe</option><option value="ru" {% if lang=='ru' %}selected{% endif %}>Русский</option><option value="zh" {% if lang=='zh' %}selected{% endif %}>中文</option><option value="ja" {% if lang=='ja' %}selected{% endif %}>日本語</option><option value="ko" {% if lang=='ko' %}selected{% endif %}>한국어</option></select>
  <div class="title">{{ t.title }}</div>
</div>
<input type="text" id="sym-search" placeholder="Search Crypto / Forex..." onkeyup="filterSymbols()"><select id="symbol"><optgroup label="--- Crypto ---"><option value="ETH-USDT">Ethereum (ETH)</option><option value="BTC-USDT">Bitcoin (BTC)</option><option value="SOL-USDT">Solana (SOL) 🔒</option><option value="XRP-USDT">Ripple (XRP) 🔒</option><option value="TON-USDT">Toncoin (TON) 🔒</option><option value="DOGE-USDT">Dogecoin (DOGE) 🔒</option><option value="ADA-USDT">Cardano (ADA) 🔒</option><option value="TRX-USDT">TRON (TRX) 🔒</option><option value="AVAX-USDT">Avalanche (AVAX) 🔒</option><option value="SHIB-USDT">Shiba Inu (SHIB) 🔒</option><option value="DOT-USDT">Polkadot (DOT) 🔒</option><option value="LINK-USDT">Chainlink (LINK) 🔒</option><option value="BCH-USDT">Bitcoin Cash (BCH) 🔒</option><option value="NEAR-USDT">NEAR Protocol (NEAR) 🔒</option><option value="LTC-USDT">Litecoin (LTC) 🔒</option><option value="UNI-USDT">Uniswap (UNI) 🔒</option><option value="ICP-USDT">Internet Computer (ICP) 🔒</option><option value="APT-USDT">Aptos (APT) 🔒</option><option value="ETC-USDT">Ethereum Classic (ETC) 🔒</option><option value="FIL-USDT">Filecoin (FIL) 🔒</option><option value="ATOM-USDT">Cosmos (ATOM) 🔒</option><option value="XLM-USDT">Stellar (XLM) 🔒</option><option value="ARB-USDT">Arbitrum (ARB) 🔒</option><option value="OP-USDT">Optimism (OP) 🔒</option><option value="SUI-USDT">Sui (SUI) 🔒</option><option value="INJ-USDT">Injective (INJ) 🔒</option><option value="RENDER-USDT">Render (RENDER) 🔒</option><option value="FET-USDT">Fetch.ai (FET) 🔒</option><option value="PEPE-USDT">Pepe (PEPE) 🔒</option><option value="FLOKI-USDT">Floki (FLOKI) 🔒</option><option value="BONK-USDT">Bonk (BONK) 🔒</option><option value="WIF-USDT">dogwifhat (WIF) 🔒</option><option value="AAVE-USDT">Aave (AAVE) 🔒</option><option value="MKR-USDT">Maker (MKR) 🔒</option><option value="GRT-USDT">The Graph (GRT) 🔒</option><option value="ALGO-USDT">Algorand (ALGO) 🔒</option><option value="VET-USDT">VeChain (VET) 🔒</option><option value="FTM-USDT">Fantom (FTM) 🔒</option><option value="SAND-USDT">The Sandbox (SAND) 🔒</option><option value="MANA-USDT">Decentraland (MANA) 🔒</option><option value="AXS-USDT">Axie Infinity (AXS) 🔒</option><option value="GALA-USDT">Gala (GALA) 🔒</option><option value="THETA-USDT">Theta Network (THETA) 🔒</option><option value="RUNE-USDT">THORChain (RUNE) 🔒</option><option value="SEI-USDT">Sei (SEI) 🔒</option><option value="TIA-USDT">Celestia (TIA) 🔒</option><option value="NOT-USDT">Notcoin (NOT) 🔒</option><option value="DOGS-USDT">DOGS (DOGS) 🔒</option><option value="ONE-USDT">Harmony (ONE) 🔒</option><option value="CHZ-USDT">Chiliz (CHZ) 🔒</option></select>
<select id="tf"><option value="1min">1 Min 🔒</option><option value="5min">5 Min 🔒</option><option value="15min">15 Min 🔒</option><option value="30min">30 Min 🔒</option><option value="1hour" selected>1 Hour</option><option value="4hour">4 Hour</option><option value="1day">1 Day 🔒</option><option value="1week">1 Week 🔒</option></select>
<button class="btn-primary" onclick="runAnalysis()">{{ t.analyze_btn }}</button>
<div id="result-box" style="display:none;"><div class="stats" id="stats-grid"></div><div id="chart"></div></div>
<div class="vip-box" id="vip-section">
  <div style="font-size:17px;font-weight:bold;margin-bottom:6px;">{{ t.vip_title }} - {{ price }} USDT</div>
  <div style="font-size:13px;color:#cbd5e1;margin-bottom:10px;">{{ t.vip_desc }}</div>
  <label style="font-size:13px;">{{ t.select_net }}</label>
  <select id="network" onchange="updateWallet()"><option value="TRC20">TRON (TRC20)</option><option value="BEP20">BNB Smart Chain (BEP20)</option><option value="Polygon">Polygon (POS)</option><option value="TON">TON Network</option><option value="ERC20">Ethereum (ERC20)</option></select>
  <div class="wallet-addr" id="wallet-display">{{ wallets['TRC20'] }}</div>
  <button class="btn-copy" id="copy-btn" onclick="copyWallet()">{{ t.copy_btn }}</button>
  <input type="text" id="txid" placeholder="{{ t.txid_ph }}">
  <button class="btn-green" onclick="verifyPay()">{{ t.verify_btn }}</button>
  <div id="msg"></div>
</div>
<script>
const WALLETS = {{ wallets | tojson }};
function filterSymbols(){const q=document.getElementById("sym-search").value.toLowerCase(),s=document.getElementById("symbol");let f=null;for(let o of s.options){const m=o.text.toLowerCase().includes(q)||o.value.toLowerCase().includes(q);o.style.display=m?"":"none";if(m&&!f)f=o;}if(f&&s.selectedOptions[0]&&s.selectedOptions[0].style.display==="none")s.value=f.value;}function isVip() { return localStorage.getItem("crypto_vip") === "1"; }
function refreshVipUI() { if (isVip()) { document.querySelectorAll("option").forEach(o => o.text = o.text.replace(" ", "")); } if (isVip()) document.getElementById("vip-section").innerHTML = "<div style='color:#4ade80;font-weight:bold;text-align:center;'>{{ t.vip_active }}</div>"; }
function updateWallet() { document.getElementById("wallet-display").innerText = WALLETS[document.getElementById("network").value]; }
function copyWallet() {
  navigator.clipboard.writeText(document.getElementById("wallet-display").innerText);
  const b = document.getElementById("copy-btn"); b.innerText = "{{ t.copied }}";
  setTimeout(() => b.innerText = "{{ t.copy_btn }}", 2000);
}
async function verifyPay() {
  const txid = document.getElementById("txid").value.trim(), network = document.getElementById("network").value, msg = document.getElementById("msg");
  msg.style.color = "#facc15"; msg.innerText = "Checking blockchain...";
  const data = await (await fetch("/api/verify_payment", { method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({txid, network}) })).json();
  if (data.success) { localStorage.setItem("crypto_vip", "1"); msg.style.color = "#4ade80"; msg.innerText = data.message; setTimeout(refreshVipUI, 1500); }
  else { msg.style.color = "#f87171"; msg.innerText = data.message; }
}
async function runAnalysis() {
  const symbol = document.getElementById("symbol").value, tf = document.getElementById("tf").value, vip = isVip() ? "1" : "0";
  const d = await (await fetch(`/api/analyze?symbol=${symbol}&tf=${tf}&vip=${vip}`)).json();
  if (d.error) { alert(d.error); return; }
  document.getElementById("result-box").style.display = "block";
  document.getElementById("stats-grid").innerHTML = `<div class="stat-card">Signal: <b>${d.signal}</b></div><div class="stat-card">Entry: <b>${d.entry}</b></div><div class="stat-card">TP1 / TP2: <b>${d.tp1} / ${d.tp2}</b></div><div class="stat-card">SL: <b>${d.sl}</b></div><div class="stat-card">RSI (14): <b>${d.rsi}</b></div><div class="stat-card">EMA20 / 50: <b>${d.ema20} / ${d.ema50}</b></div>`;
  const chartEl = document.getElementById("chart"); chartEl.innerHTML = "";
  const chart = LightweightCharts.createChart(chartEl, { layout: { background: { color: "#0f172a" }, textColor: "#cbd5e1" }, grid: { vertLines: { color: "#1e293b" }, horzLines: { color: "#1e293b" } }, width: chartEl.clientWidth, height: 340 });
  const cs = chart.addCandlestickSeries(); cs.setData(d.candles);
  cs.createPriceLine({ price: d.entry, color: "#38bdf8", lineWidth: 2, title: "ENTRY" });
  cs.createPriceLine({ price: d.tp1, color: "#22c55e", lineWidth: 2, lineStyle: 2, title: "TP1" });
  cs.createPriceLine({ price: d.sl, color: "#ef4444", lineWidth: 2, lineStyle: 2, title: "SL" });
  chart.timeScale().fitContent();
}
refreshVipUI();
</script></body></html>"""

@app.route("/")
def index():
    lang = request.args.get("lang", "en")
    return render_template_string(HTML_UI, t=TRANSLATIONS.get(lang, TRANSLATIONS["en"]), lang=lang, wallets=WALLETS, price=SUBSCRIPTION_PRICE)

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5050)
