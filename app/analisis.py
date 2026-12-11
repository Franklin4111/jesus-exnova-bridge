"""Núcleo del escáner: indicadores, probabilidad de subida/bajada y backtest.

Todo en Python puro (sin pandas/numpy) para que sea liviano en Railway.
Cada vela es un dict con: open, close, max, min, volume, from (timestamp).
"""

from __future__ import annotations

import math

# ----------------------------------------------------------------------------
# Indicadores (devuelven una serie completa, None donde aún no hay datos)
# ----------------------------------------------------------------------------


def ema(valores: list[float], periodo: int) -> list[float | None]:
    out: list[float | None] = [None] * len(valores)
    if len(valores) < periodo:
        return out
    k = 2 / (periodo + 1)
    prev = sum(valores[:periodo]) / periodo
    out[periodo - 1] = prev
    for i in range(periodo, len(valores)):
        prev = valores[i] * k + prev * (1 - k)
        out[i] = prev
    return out


def sma(valores: list[float], periodo: int) -> list[float | None]:
    out: list[float | None] = [None] * len(valores)
    s = 0.0
    for i, v in enumerate(valores):
        s += v
        if i >= periodo:
            s -= valores[i - periodo]
        if i >= periodo - 1:
            out[i] = s / periodo
    return out


def rsi(cierres: list[float], periodo: int = 14) -> list[float | None]:
    out: list[float | None] = [None] * len(cierres)
    if len(cierres) <= periodo:
        return out
    ganancia = perdida = 0.0
    for i in range(1, periodo + 1):
        d = cierres[i] - cierres[i - 1]
        ganancia += max(d, 0)
        perdida += max(-d, 0)
    ganancia /= periodo
    perdida /= periodo
    out[periodo] = 100.0 if perdida == 0 else 100 - 100 / (1 + ganancia / perdida)
    for i in range(periodo + 1, len(cierres)):
        d = cierres[i] - cierres[i - 1]
        ganancia = (ganancia * (periodo - 1) + max(d, 0)) / periodo
        perdida = (perdida * (periodo - 1) + max(-d, 0)) / periodo
        out[i] = 100.0 if perdida == 0 else 100 - 100 / (1 + ganancia / perdida)
    return out


def macd_hist(cierres: list[float]) -> list[float | None]:
    e12, e26 = ema(cierres, 12), ema(cierres, 26)
    linea = [a - b if a is not None and b is not None else None for a, b in zip(e12, e26)]
    validos = [x for x in linea if x is not None]
    senal_parcial = ema(validos, 9)
    offset = len(linea) - len(validos)
    out: list[float | None] = [None] * len(cierres)
    for j, s in enumerate(senal_parcial):
        if s is not None:
            i = j + offset
            out[i] = linea[i] - s  # type: ignore[operator]
    return out


def bollinger_pct_b(cierres: list[float], periodo: int = 20, k: float = 2.0) -> list[float | None]:
    out: list[float | None] = [None] * len(cierres)
    for i in range(periodo - 1, len(cierres)):
        ventana = cierres[i - periodo + 1 : i + 1]
        m = sum(ventana) / periodo
        sd = math.sqrt(sum((x - m) ** 2 for x in ventana) / periodo)
        if sd == 0:
            out[i] = 0.5
        else:
            sup, inf = m + k * sd, m - k * sd
            out[i] = (cierres[i] - inf) / (sup - inf)
    return out


def estocastico(velas: list[dict], periodo: int = 14, suav: int = 3):
    k_raw: list[float | None] = [None] * len(velas)
    for i in range(periodo - 1, len(velas)):
        v = velas[i - periodo + 1 : i + 1]
        hi, lo = max(x["max"] for x in v), min(x["min"] for x in v)
        k_raw[i] = 50.0 if hi == lo else 100 * (velas[i]["close"] - lo) / (hi - lo)
    validos = [x for x in k_raw if x is not None]
    off = len(k_raw) - len(validos)
    k_s = sma(validos, suav)
    d_s = sma([x for x in k_s if x is not None], suav)
    k_out: list[float | None] = [None] * len(velas)
    d_out: list[float | None] = [None] * len(velas)
    for j, x in enumerate(k_s):
        k_out[j + off] = x
    off_d = len(velas) - len(d_s)
    for j, x in enumerate(d_s):
        d_out[j + off_d] = x
    return k_out, d_out


def atr(velas: list[dict], periodo: int = 14) -> list[float | None]:
    tr = []
    for i, v in enumerate(velas):
        if i == 0:
            tr.append(v["max"] - v["min"])
        else:
            pc = velas[i - 1]["close"]
            tr.append(max(v["max"] - v["min"], abs(v["max"] - pc), abs(v["min"] - pc)))
    return sma(tr, periodo)


# ----------------------------------------------------------------------------
# Puntuación y probabilidad
# ----------------------------------------------------------------------------

MIN_VELAS = 60  # mínimo para que todos los indicadores tengan valor
LIMITE_PROB = 0.75  # nunca mostramos más de 75 %: en temporalidades cortas sería mentir


def _clip(x: float, a: float = -1.0, b: float = 1.0) -> float:
    return max(a, min(b, x))


class Series:
    """Calcula todos los indicadores una sola vez sobre la lista de velas."""

    def __init__(self, velas: list[dict]):
        self.velas = velas
        c = [v["close"] for v in velas]
        self.c = c
        self.e9, self.e21, self.e50 = ema(c, 9), ema(c, 21), ema(c, 50)
        self.rsi = rsi(c, 14)
        self.macd = macd_hist(c)
        self.pb = bollinger_pct_b(c, 20)
        self.k, self.d = estocastico(velas, 14, 3)
        self.atr = atr(velas, 14)


def puntuar(s: Series, i: int) -> tuple[float, list[dict]]:
    """Devuelve (puntaje entre -1 y 1, detalle de cada factor) usando velas 0..i."""
    a = s.atr[i] or 1e-9
    c = s.c[i]
    factores: list[tuple[str, float, float, str]] = []  # nombre, voto, peso, texto

    # 1) Tendencia corta: EMA9 vs EMA21
    if s.e9[i] is not None and s.e21[i] is not None:
        dist = (s.e9[i] - s.e21[i]) / a
        factores.append(("Tendencia EMA 9/21", _clip(dist), 1.2,
                         "alcista" if dist > 0 else "bajista"))
    # 2) Precio vs EMA50
    if s.e50[i] is not None:
        dist = (c - s.e50[i]) / (2 * a)
        factores.append(("Precio vs EMA 50", _clip(dist), 0.8,
                         "encima" if dist > 0 else "debajo"))
    # 3) RSI (sobrecompra/sobreventa → reversión; zona media → impulso)
    r = s.rsi[i]
    if r is not None:
        if r >= 70:
            voto, txt = -_clip((r - 70) / 15 + 0.4), f"{r:.0f} sobrecompra"
        elif r <= 30:
            voto, txt = _clip((30 - r) / 15 + 0.4), f"{r:.0f} sobreventa"
        else:
            voto, txt = (r - 50) / 40, f"{r:.0f}"
        factores.append(("RSI 14", voto, 1.0, txt))
    # 4) MACD: signo del histograma y si está creciendo
    h, hp = s.macd[i], s.macd[i - 1] if i > 0 else None
    if h is not None and hp is not None:
        voto = _clip(h / (0.3 * a)) * 0.6 + (0.4 if h > hp else -0.4)
        factores.append(("MACD", _clip(voto), 1.0,
                         ("positivo" if h > 0 else "negativo") + (", subiendo" if h > hp else ", bajando")))
    # 5) Bollinger %B (extremos → reversión)
    pb = s.pb[i]
    if pb is not None:
        if pb > 1:
            voto, txt = -0.8, "rompió banda superior"
        elif pb < 0:
            voto, txt = 0.8, "rompió banda inferior"
        else:
            voto, txt = -(pb - 0.5) * 0.6, f"{pb * 100:.0f}% del canal"
        factores.append(("Bollinger", voto, 0.8, txt))
    # 6) Estocástico: cruce K/D y extremos
    k, d = s.k[i], s.d[i]
    if k is not None and d is not None:
        voto = _clip((k - d) / 15)
        if k > 80:
            voto -= 0.4
        elif k < 20:
            voto += 0.4
        factores.append(("Estocástico", _clip(voto), 0.8, f"K {k:.0f} / D {d:.0f}"))
    # 7) Impulso de las últimas 3 velas
    if i >= 3:
        mov = (c - s.c[i - 3]) / a
        verdes = sum(1 for v in s.velas[i - 2 : i + 1] if v["close"] > v["open"])
        factores.append(("Últimas 3 velas", _clip(mov / 2), 0.6, f"{verdes} verdes / {3 - verdes} rojas"))

    # 8) Patrón de la última vela (envolvente, martillo, estrella fugaz)
    if i >= 1:
        v, ant = s.velas[i], s.velas[i - 1]
        cuerpo = abs(v["close"] - v["open"])
        rango = (v["max"] - v["min"]) or 1e-9
        mecha_inf = min(v["open"], v["close"]) - v["min"]
        mecha_sup = v["max"] - max(v["open"], v["close"])
        voto, txt = 0.0, "sin patrón"
        if (v["close"] > v["open"] and ant["close"] < ant["open"]
                and v["close"] >= ant["open"] and v["open"] <= ant["close"]):
            voto, txt = 0.7, "envolvente alcista"
        elif (v["close"] < v["open"] and ant["close"] > ant["open"]
                and v["close"] <= ant["open"] and v["open"] >= ant["close"]):
            voto, txt = -0.7, "envolvente bajista"
        elif mecha_inf > 2 * cuerpo and mecha_inf > 0.55 * rango:
            voto, txt = 0.5, "martillo (rechazo abajo)"
        elif mecha_sup > 2 * cuerpo and mecha_sup > 0.55 * rango:
            voto, txt = -0.5, "estrella fugaz (rechazo arriba)"
        factores.append(("Patrón de vela", voto, 0.7, txt))

    peso_total = sum(f[2] for f in factores) or 1
    score = sum(f[1] * f[2] for f in factores) / peso_total
    detalle = [
        {"factor": n, "voto": round(v, 2), "lectura": t,
         "sesgo": "SUBE" if v > 0.1 else "BAJA" if v < -0.1 else "neutral"}
        for n, v, _, t in factores
    ]
    return score, detalle


def prob_desde_score(score: float) -> float:
    """Convierte el puntaje en probabilidad de que la próxima vela cierre arriba."""
    p = 1 / (1 + math.exp(-2.2 * score))
    return max(1 - LIMITE_PROB, min(LIMITE_PROB, p))


# ----------------------------------------------------------------------------
# Backtest: ¿cuántas veces acertó esta misma lógica en las velas recientes?
# ----------------------------------------------------------------------------


def backtest(s: Series, umbral: float = 0.08) -> dict:
    aciertos = total = 0
    for i in range(MIN_VELAS, len(s.velas) - 1):
        score, _ = puntuar(s, i)
        if abs(score) < umbral:
            continue
        sig = s.velas[i + 1]
        if sig["close"] == sig["open"]:
            continue  # empate: no cuenta
        subio = sig["close"] > sig["open"]
        total += 1
        if (score > 0) == subio:
            aciertos += 1
    return {
        "senales": total,
        "aciertos": aciertos,
        "acierto_pct": round(100 * aciertos / total, 1) if total else None,
    }


def analizar_completo(velas_1m: list[dict], velas_5m: list[dict] | None, umbral: float = 0.08) -> dict:
    """Análisis de 1 minuto + confirmación con la tendencia de 5 minutos.

    Veredicto: COMPRAR (sube), VENDER (baja) o NO ENTRAR.
    """
    r = analizar(velas_1m, umbral)
    if "error" in r:
        return r
    sesgo5 = 0.0
    if velas_5m and len(velas_5m) >= MIN_VELAS + 5:
        s5 = Series(velas_5m)
        sesgo5, _ = puntuar(s5, len(velas_5m) - 1)
        r["detalle"].append({
            "factor": "Tendencia de 5 minutos", "voto": round(sesgo5, 2),
            "lectura": "alcista" if sesgo5 > 0.05 else "bajista" if sesgo5 < -0.05 else "lateral",
            "sesgo": "SUBE" if sesgo5 > 0.1 else "BAJA" if sesgo5 < -0.1 else "neutral"})

    score = r["score"]
    if r["senal"] == "ESPERAR":
        veredicto, motivo = "NO ENTRAR", "Los indicadores no se ponen de acuerdo."
    elif score * sesgo5 < 0 and abs(sesgo5) > 0.15:
        veredicto = "NO ENTRAR"
        motivo = "La señal de 1 minuto va en contra de la tendencia de 5 minutos."
        r["confianza"] = "baja"
    else:
        veredicto = "COMPRAR" if score > 0 else "VENDER"
        if score * sesgo5 > 0 and abs(sesgo5) > 0.1:
            motivo = "La señal de 1 minuto coincide con la tendencia de 5 minutos."
            if r["confianza"] == "media":
                r["confianza"] = "alta" if (r["backtest"]["acierto_pct"] or 0) >= 54 else "media"
        else:
            motivo = "Señal de 1 minuto sin confirmación clara en 5 minutos."
        if r["confianza"] == "baja":
            motivo += " Confianza baja: mejor no entrar o entrar con poco."
    r["veredicto"], r["motivo"], r["tendencia_5m"] = veredicto, motivo, round(sesgo5, 3)
    return r


def analizar(velas: list[dict], umbral: float = 0.08) -> dict:
    """Analiza la serie y devuelve la señal para la PRÓXIMA vela."""
    if len(velas) < MIN_VELAS + 5:
        return {"error": f"pocas velas ({len(velas)})"}
    s = Series(velas)
    i = len(velas) - 1
    score, detalle = puntuar(s, i)
    p_sube = prob_desde_score(score)
    bt = backtest(s, umbral)

    if abs(score) < umbral:
        senal = "ESPERAR"
    else:
        senal = "SUBE (CALL)" if score > 0 else "BAJA (PUT)"

    acc = bt["acierto_pct"]
    p_max = max(p_sube, 1 - p_sube)
    if senal == "ESPERAR" or acc is None or bt["senales"] < 20:
        confianza = "baja"
    elif p_max >= 0.62 and acc >= 56:
        confianza = "alta"
    elif p_max >= 0.56 and acc >= 52:
        confianza = "media"
    else:
        confianza = "baja"

    return {
        "precio": round(velas[-1]["close"], 6),
        "score": round(score, 3),
        "prob_sube": round(100 * p_sube, 1),
        "prob_baja": round(100 * (1 - p_sube), 1),
        "senal": senal,
        "confianza": confianza,
        "backtest": bt,
        "detalle": detalle,
    }
