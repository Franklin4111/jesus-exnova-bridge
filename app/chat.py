"""Chat del analista IA.

* Con ANTHROPIC_API_KEY usa un modelo de Claude con el estado real del mercado como contexto.
* Sin clave usa un analista local por reglas (funciona siempre, sin internet).
El chat NO puede operar: solo explica.
"""
from __future__ import annotations

import logging
from typing import List

import requests

from . import config

log = logging.getLogger("nexus.chat")

SYSTEM = """Eres NEXUS, el analista IA dentro de una mini app de trading de opciones binarias.
Hablas en español, claro, directo y con buena onda; respuestas cortas (máx. ~120 palabras) salvo que pidan detalle.
Usas SOLO los datos del bloque ESTADO que se te da; si algo no está ahí, dilo.
Reglas firmes:
- Nunca prometas ganancias ni certeza. Las probabilidades son estimaciones; ~50-60% es lo normal.
- Si la validación fuera de muestra no supera claramente el azar, dilo con honestidad.
- Recuerda el punto de equilibrio del payout: con 92% hay que ganar más de ~52% para no perder dinero.
- No puedes abrir operaciones ni cambiar ajustes; solo explicar, comparar y aconsejar gestión de riesgo.
- Si el usuario parece estar perdiendo más de lo que puede permitirse, sugiérele pausar."""


def reply(message: str, history: List[dict], context: str) -> dict:
    if config.ANTHROPIC_API_KEY:
        try:
            return {"text": _claude(message, history, context), "engine": "claude"}
        except Exception as e:
            log.warning("claude chat falló: %s", e)
            txt = _local(message, context)
            return {"text": txt + "\n\n(Nota: el modelo en la nube no respondió; te contesté con el analista local.)",
                    "engine": "local"}
    return {"text": _local(message, context), "engine": "local"}


def _claude(message: str, history: List[dict], context: str) -> str:
    msgs = []
    for h in history[-10:]:
        if h.get("role") in ("user", "assistant") and h.get("content"):
            msgs.append({"role": h["role"], "content": str(h["content"])[:2000]})
    msgs.append({"role": "user", "content": f"ESTADO ACTUAL:\n{context}\n\nPREGUNTA: {message[:2000]}"})
    # La API exige alternar roles empezando por user
    fixed = []
    for m in msgs:
        if fixed and fixed[-1]["role"] == m["role"]:
            fixed[-1]["content"] += "\n" + m["content"]
        else:
            fixed.append(m)
    if fixed[0]["role"] != "user":
        fixed.insert(0, {"role": "user", "content": "Hola"})
    r = requests.post(
        "https://api.anthropic.com/v1/messages",
        headers={"x-api-key": config.ANTHROPIC_API_KEY, "anthropic-version": "2023-06-01",
                 "content-type": "application/json"},
        json={"model": config.CHAT_MODEL, "max_tokens": 500, "system": SYSTEM, "messages": fixed},
        timeout=30,
    )
    r.raise_for_status()
    parts = r.json().get("content", [])
    return "".join(p.get("text", "") for p in parts if p.get("type") == "text").strip() or "No obtuve respuesta."


def _local(message: str, context: str) -> str:
    m = message.lower()
    ctx = {}
    for line in context.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            ctx[k.strip()] = v.strip()
    señal = ctx.get("Señal")
    if any(w in m for w in ("hola", "buenas", "hey", "qué tal", "que tal")):
        return "¡Hola! Soy NEXUS. Pregúntame por la señal actual, el riesgo, qué significa algún indicador o cómo van tus rondas."
    if any(w in m for w in ("riesgo", "stake", "cuánto", "cuanto", "gestión", "gestion", "pérdida", "perdida")):
        return ("Gestión de riesgo básica: arriesga 1-2% del saldo por operación, respeta el máximo de pérdidas por ronda "
                "y no subas el stake para recuperar. Con payout ~90% necesitas acertar más de ~52.6% solo para empatar; "
                "una racha de 4 pérdidas es normal incluso con 55% de acierto.")
    if any(w in m for w in ("rsi", "macd", "bollinger", "ema", "estoc")):
        return ("RSI mide sobrecompra/sobreventa (>70 / <30). MACD compara dos medias para ver impulso. "
                "Bollinger muestra qué tan estirado está el precio vs. su media. EMA5/EMA20 indica la tendencia corta. "
                "Ninguno predice por sí solo: el cerebro los combina y comprueba si funcionó en el pasado reciente.")
    if any(w in m for w in ("probab", "señal", "senal", "comprar", "vender", "call", "put", "sube", "baja", "entrar", "opera")):
        if señal:
            return (f"Ahora mismo → {señal}\n{ctx.get('Validación fuera de muestra', '')}\n"
                    "Solo entra si la señal supera el equilibrio del payout y la validación fuera de muestra no es floja. "
                    "Y recuerda: es una estimación, no una promesa.")
        return "Todavía no tengo un análisis listo para este activo; dame unos segundos para reunir velas."
    if any(w in m for w in ("sesión", "sesion", "ganad", "perdid", "resultado", "ronda", "piloto")):
        return ctx.get("Sesión", "Aún no hay operaciones en esta sesión.")
    if any(w in m for w in ("mejor", "mercado", "activo", "ranking", "escáner", "escaner")):
        return ctx.get("Ranking escáner", "El escáner todavía está reuniendo datos.")
    return ("Puedo explicarte la señal actual, comparar mercados, repasar tus rondas o aclarar indicadores y riesgo. "
            "¿Qué quieres saber?")
