"""Motor de análisis: velas a partir de ticks reales y señales por criterios medibles."""

MIN_VELAS = 35
TOTAL_CRITERIOS = 7


def construir_velas(ticks, tf):
    """ticks: lista ordenada de (epoch, precio). No rellena huecos con velas inventadas."""
    velas = []
    for epoch, precio in ticks:
        inicio = int(epoch // tf) * tf
        if velas and velas[-1]["t"] == inicio:
            v = velas[-1]
            v["h"] = max(v["h"], precio)
            v["l"] = min(v["l"], precio)
            v["c"] = precio
        else:
            velas.append({"t": inicio, "o": precio, "h": precio, "l": precio, "c": precio})
    return velas


def ema(valores, n):
    k, e, salida = 2 / (n + 1), valores[0], []
    for x in valores:
        e = x * k + e * (1 - k)
        salida.append(e)
    return salida


def rsi(valores, n=14):
    sube = baja = 0.0
    for i in range(1, len(valores)):
        d = valores[i] - valores[i - 1]
        m = min(i, n)
        sube += (max(d, 0) - sube) / m
        baja += (max(-d, 0) - baja) / m
    return 100 * sube / (sube + baja) if sube + baja else 50.0


def resultado(senal, confianza, motivos, **extra):
    return {"senal": senal, "confianza": confianza, "motivos": motivos, **extra}


def analizar(velas, tf):
    """Analiza solo velas ya cerradas."""
    if len(velas) < MIN_VELAS:
        return resultado("SIN DATOS", 0, [f"Faltan velas: {len(velas)} de {MIN_VELAS}"])
    velas = velas[-120:]
    if velas[-1]["t"] - velas[-MIN_VELAS]["t"] > (MIN_VELAS - 1) * tf * 1.5:
        return resultado("SIN DATOS", 0, ["Hay huecos en los datos recientes"])

    cierres = [v["c"] for v in velas]
    ultima = velas[-1]
    rapida, lenta = ema(cierres, 9), ema(cierres, 21)
    fuerza_rsi = rsi(cierres)
    atr = sum(v["h"] - v["l"] for v in velas[-14:]) / 14
    rango_corto = sum(v["h"] - v["l"] for v in velas[-5:]) / 5
    rango_largo = sum(v["h"] - v["l"] for v in velas[-30:]) / 30
    previas = velas[-33:-3]
    soporte = min(v["l"] for v in previas)
    resistencia = max(v["h"] for v in previas)

    votos = []  # (+1 compra, -1 venta, texto)

    def votar(sube, baja, texto_sube, texto_baja):
        if sube:
            votos.append((1, texto_sube))
        elif baja:
            votos.append((-1, texto_baja))

    votar(rapida[-1] > lenta[-1], rapida[-1] < lenta[-1],
          "EMA 9 sobre EMA 21", "EMA 9 bajo EMA 21")
    votar(lenta[-1] > lenta[-6], lenta[-1] < lenta[-6],
          "Tendencia (EMA 21) subiendo", "Tendencia (EMA 21) bajando")
    verdes = sum(v["c"] > v["o"] for v in velas[-5:])
    rojas = sum(v["c"] < v["o"] for v in velas[-5:])
    votar(verdes >= 4, rojas >= 4,
          f"{verdes} de 5 velas alcistas", f"{rojas} de 5 velas bajistas")
    compra = sum(max(v["c"] - v["o"], 0) for v in velas[-10:])
    venta = sum(max(v["o"] - v["c"], 0) for v in velas[-10:])
    votar(compra > venta * 1.5, venta > compra * 1.5,
          "Fuerza compradora domina", "Fuerza vendedora domina")
    ahora, antes = cierres[-1] - cierres[-4], cierres[-4] - cierres[-7]
    votar(ahora > 0 and ahora > antes, ahora < 0 and ahora < antes,
          "Impulso alcista en aumento", "Impulso bajista en aumento")
    votar(55 <= fuerza_rsi < 70, 30 < fuerza_rsi <= 45,
          f"RSI {fuerza_rsi:.0f} favorece subida", f"RSI {fuerza_rsi:.0f} favorece bajada")
    votar(min(v["l"] for v in velas[-3:]) <= soporte + atr * 0.5 and ultima["c"] > ultima["o"] and ultima["c"] > soporte,
          max(v["h"] for v in velas[-3:]) >= resistencia - atr * 0.5 and ultima["c"] < ultima["o"] and ultima["c"] < resistencia,
          "Rebote en soporte", "Rebote en resistencia")

    alza = [t for s, t in votos if s > 0]
    baja = [t for s, t in votos if s < 0]
    extra = {"rsi": round(fuerza_rsi, 1), "soporte": soporte, "resistencia": resistencia}

    if atr == 0 or rango_corto < rango_largo * 0.3:
        return resultado("ESPERAR", 0, ["Volatilidad muy baja"], **extra)
    if len(alza) >= 4 and len(baja) <= 1:
        if fuerza_rsi >= 70:
            return resultado("ESPERAR", len(alza), ["RSI en sobrecompra"] + alza, **extra)
        if 0 <= resistencia - ultima["c"] < atr * 0.5:
            return resultado("ESPERAR", len(alza), ["Precio pegado a la resistencia"] + alza, **extra)
        return resultado("COMPRA", len(alza), alza, **extra)
    if len(baja) >= 4 and len(alza) <= 1:
        if fuerza_rsi <= 30:
            return resultado("ESPERAR", len(baja), ["RSI en sobreventa"] + baja, **extra)
        if 0 <= ultima["c"] - soporte < atr * 0.5:
            return resultado("ESPERAR", len(baja), ["Precio pegado al soporte"] + baja, **extra)
        return resultado("VENTA", len(baja), baja, **extra)
    motivo = f"Sin acuerdo suficiente: {len(alza)} a favor de subir, {len(baja)} de bajar"
    return resultado("ESPERAR", max(len(alza), len(baja)), [motivo] + alza + baja, **extra)


def ultimas_senales(cerradas, tf, maximo=15):
    """Qué habría dicho el motor en velas anteriores y qué pasó en la vela siguiente."""
    salida = []
    for i in range(len(cerradas) - 1, MIN_VELAS - 1, -1):
        previa, siguiente = cerradas[i - 1], cerradas[i]
        if siguiente["t"] - previa["t"] != tf:
            continue
        a = analizar(cerradas[max(0, i - 120):i], tf)
        if a["senal"] not in ("COMPRA", "VENTA"):
            continue
        d = (siguiente["c"] - previa["c"]) * (1 if a["senal"] == "COMPRA" else -1)
        salida.append({"hora": previa["t"] + tf, "senal": a["senal"], "precio": previa["c"],
                       "resultado": "Acertó" if d > 0 else "Falló" if d < 0 else "Empate"})
        if len(salida) == maximo:
            break
    return salida
