def ema(v, n):
    k = 2 / (n + 1); e = v[0]; out = []
    for x in v:
        e = x * k + e * (1 - k); out.append(e)
    return out

def rsi(v, n=14):
    g = l = 0.0
    for i in range(1, n + 1):
        d = v[i] - v[i - 1]; g += max(d, 0); l += max(-d, 0)
    g /= n; l /= n
    for i in range(n + 1, len(v)):
        d = v[i] - v[i - 1]
        g = (g * (n - 1) + max(d, 0)) / n; l = (l * (n - 1) + max(-d, 0)) / n
    return 100.0 if l == 0 else 100 - 100 / (1 + g / l)

def analyze(closes):
    """Puntaje -100..100 combinando EMA, RSI, MACD, momentum y Bollinger."""
    if len(closes) < 35:
        return {"signal": "ESPERAR", "confidence": 0, "reasons": ["Pocas velas"], "score": 0}
    score, why = 0, []
    f, s = ema(closes, 9), ema(closes, 21)
    if f[-1] > s[-1]: score += 25; why.append("EMA9 sobre EMA21 (alcista)")
    else: score -= 25; why.append("EMA9 bajo EMA21 (bajista)")
    r = rsi(closes)
    if r < 30: score += 25; why.append(f"RSI {r:.0f}: sobreventa")
    elif r > 70: score -= 25; why.append(f"RSI {r:.0f}: sobrecompra")
    else:
        score += (r - 50) * 0.5; why.append(f"RSI {r:.0f}: neutral")
    m = [a - b for a, b in zip(ema(closes, 12), ema(closes, 26))]
    sig = ema(m, 9)
    if m[-1] > sig[-1]: score += 20; why.append("MACD alcista")
    else: score -= 20; why.append("MACD bajista")
    mom = closes[-1] - closes[-6]
    score += 15 if mom > 0 else -15
    w = closes[-20:]; mid = sum(w) / 20
    sd = (sum((x - mid) ** 2 for x in w) / 20) ** 0.5 or 1e-9
    z = (closes[-1] - mid) / sd
    if z < -2: score += 15; why.append("Precio bajo banda Bollinger")
    elif z > 2: score -= 15; why.append("Precio sobre banda Bollinger")
    score = max(-100, min(100, score))
    conf = abs(score)
    sg = "COMPRAR" if score >= 35 else "VENDER" if score <= -35 else "ESPERAR"
    return {"signal": sg, "confidence": round(conf), "score": round(score), "reasons": why, "price": closes[-1]}
