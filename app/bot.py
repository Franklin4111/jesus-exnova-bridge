"""Bot automático.

Reglas (configurables desde la app):
- Opera con velas de 1 minuto, una operación a la vez, expiración 1 minuto.
- Rondas de N operaciones (por defecto 20).
- Si en la ronda llega a M pérdidas (por defecto 4) el bot SE DETIENE solo.
- Si termina la ronda sin llegar a M pérdidas, empieza otra ronda y sigue.
- Elige el par con mejor valor esperado (probabilidad × pago del bróker).
  Si ningún par tiene ventaja, NO opera ese minuto (espera).
"""

from __future__ import annotations

import logging
import threading
import time

from app.analisis import analizar

log = logging.getLogger("bot")
TF = 60
PAGO_POR_DEFECTO = 0.80


class Bot:
    def __init__(self, fuente, obtener_candidatos, umbral: float):
        self.f = fuente
        self.obtener_candidatos = obtener_candidatos  # -> lista de pares a revisar
        self.umbral = umbral
        self.activo = False
        self.config = {"monto": 1.0, "par": "AUTO", "ops_ronda": 20, "max_perdidas": 4,
                       "confianza_min": "media"}
        self.ronda = 1
        self.ops_ronda = 0
        self.perdidas_ronda = 0
        self.total = {"ganadas": 0, "perdidas": 0, "empates": 0, "neto": 0.0}
        self.historial: list[dict] = []
        self.en_curso: dict | None = None
        self.mensaje = "Bot apagado (modo manual)"
        self._pagos: dict[str, float] = {}
        self._pagos_t = 0.0
        threading.Thread(target=self._bucle, daemon=True, name="bot").start()

    # ------------------------------------------------------------------
    def iniciar(self, config: dict) -> None:
        for k in ("monto", "ops_ronda", "max_perdidas"):
            if k in config:
                self.config[k] = float(config[k]) if k == "monto" else int(config[k])
        if config.get("par"):
            self.config["par"] = str(config["par"]).upper()
        if config.get("confianza_min") in ("alta", "media", "baja"):
            self.config["confianza_min"] = config["confianza_min"]
        self.config["monto"] = max(1.0, round(self.config["monto"], 2))
        self.config["ops_ronda"] = max(1, self.config["ops_ronda"])
        self.config["max_perdidas"] = max(1, self.config["max_perdidas"])
        self.ronda, self.ops_ronda, self.perdidas_ronda = self.ronda, 0, 0
        self.activo = True
        self.mensaje = "Bot encendido: buscando la mejor oportunidad…"

    def detener(self, motivo: str = "Detenido por ti") -> None:
        self.activo = False
        self.mensaje = motivo

    def reiniciar_contadores(self) -> None:
        self.total = {"ganadas": 0, "perdidas": 0, "empates": 0, "neto": 0.0}
        self.historial.clear()
        self.ronda, self.ops_ronda, self.perdidas_ronda = 1, 0, 0

    def estado(self) -> dict:
        t = self.total
        jugadas = t["ganadas"] + t["perdidas"]
        return {
            "activo": self.activo, "config": self.config, "mensaje": self.mensaje,
            "ronda": self.ronda, "ops_ronda": self.ops_ronda, "perdidas_ronda": self.perdidas_ronda,
            "total": {**t, "neto": round(t["neto"], 2),
                      "acierto": round(100 * t["ganadas"] / jugadas, 1) if jugadas else None},
            "en_curso": self.en_curso, "historial": self.historial[:40],
        }

    # ------------------------------------------------------------------
    def _pago(self, activo: str) -> float:
        if time.time() - self._pagos_t > 300:
            nuevos = self.f.pagos()
            if nuevos:
                self._pagos = nuevos
            self._pagos_t = time.time()
        return self._pagos.get(activo, PAGO_POR_DEFECTO)

    def _elegir(self) -> dict | None:
        par = self.config["par"]
        candidatos = [par] if par != "AUTO" else self.obtener_candidatos()
        niveles = {"baja": 0, "media": 1, "alta": 2}
        minimo = niveles[self.config["confianza_min"]]
        ahora = self.f.hora_servidor()
        mejor = None
        for activo in candidatos:
            try:
                velas = self.f.velas(activo, TF, 200)
            except Exception as e:  # noqa: BLE001
                log.warning("velas %s: %s", activo, e)
                continue
            velas = [v for v in velas if v["from"] + TF <= ahora + 1]  # solo velas cerradas
            if not velas or ahora - velas[-1]["from"] > TF * 3:
                continue  # mercado cerrado
            r = analizar(velas, self.umbral)
            if "error" in r or r["senal"] == "ESPERAR":
                continue
            if niveles.get(r["confianza"], 0) < minimo:
                continue
            p_modelo = max(r["prob_sube"], r["prob_baja"]) / 100
            acc = (r["backtest"]["acierto_pct"] or 50) / 100
            p = (p_modelo + acc) / 2  # estimación prudente: promedio con lo que ha acertado de verdad
            pago = self._pago(activo)
            ev = p * pago - (1 - p)  # ganancia esperada por cada dólar
            if ev <= 0:
                continue
            if mejor is None or ev > mejor["ev"]:
                mejor = {"activo": activo, "direccion": "call" if r["score"] > 0 else "put",
                         "p": round(100 * p, 1), "pago": round(100 * pago), "ev": ev,
                         "confianza": r["confianza"]}
        return mejor

    def _esperar_minuto(self) -> None:
        """Espera al inicio de la próxima vela de 1 minuto (segundo ~1)."""
        if getattr(self.f, "rapido", False):
            time.sleep(2)
            return
        s = self.f.hora_servidor() % 60
        if s <= 8:
            return  # ya estamos al comienzo de una vela
        time.sleep(60 - s + 1)

    def _bucle(self) -> None:
        while True:
            if not self.activo:
                time.sleep(0.5)
                continue
            try:
                self._turno()
            except Exception as e:  # noqa: BLE001
                log.exception("error del bot")
                self.mensaje = f"Error: {str(e)[:120]} (reintentando)"
                time.sleep(5)

    def _turno(self) -> None:
        self._esperar_minuto()
        if not self.activo:
            return
        saldo = self.f.saldo()
        if saldo and saldo["monto"] < self.config["monto"]:
            self.detener("Detenido: saldo insuficiente")
            return
        self.mensaje = "Analizando pares…"
        elegido = self._elegir()
        if not self.activo:
            return
        if elegido is None:
            self.mensaje = "Sin oportunidad clara este minuto. Esperando la siguiente vela…"
            time.sleep(10)
            return
        monto = self.config["monto"]
        ok, ticket = self.f.comprar(elegido["activo"], elegido["direccion"], monto, 1)
        if not ok:
            self.mensaje = f"No se pudo abrir en {elegido['activo']}: {ticket}"
            log.warning(self.mensaje)
            time.sleep(10)
            return
        op = {"hora": int(time.time()), "activo": elegido["activo"],
              "direccion": "SUBE" if elegido["direccion"] == "call" else "BAJA",
              "monto": monto, "p": elegido["p"], "pago": elegido["pago"],
              "cuenta": self.f.tipo_cuenta(), "ronda": self.ronda, "resultado": "en curso"}
        self.en_curso = op
        self.mensaje = f"Operación abierta: {op['activo']} {op['direccion']} ${monto}"
        ganancia = self.f.resultado(ticket)
        self.en_curso = None

        if ganancia is None:
            op["resultado"], op["ganancia"] = "desconocido", 0.0
            self.mensaje = "No llegó el resultado de la operación; revisa el historial en IQ Option"
        elif ganancia > 0:
            op["resultado"], op["ganancia"] = "ganada", ganancia
            self.total["ganadas"] += 1
        elif ganancia < 0:
            op["resultado"], op["ganancia"] = "perdida", ganancia
            self.total["perdidas"] += 1
            self.perdidas_ronda += 1
        else:
            op["resultado"], op["ganancia"] = "empate", 0.0
            self.total["empates"] += 1
        self.total["neto"] += op["ganancia"]
        self.historial.insert(0, op)
        self.ops_ronda += 1

        if self.perdidas_ronda >= self.config["max_perdidas"]:
            self.detener(f"🛑 Detenido: {self.perdidas_ronda} pérdidas en la ronda {self.ronda}. "
                         "Revisa antes de volver a encender.")
            self.ronda += 1
            self.ops_ronda = self.perdidas_ronda = 0
        elif self.ops_ronda >= self.config["ops_ronda"]:
            self.mensaje = f"✅ Ronda {self.ronda} completada. Empieza la ronda {self.ronda + 1}."
            self.ronda += 1
            self.ops_ronda = self.perdidas_ronda = 0
        else:
            self.mensaje = (f"Última: {op['activo']} {op['resultado']} "
                            f"({'+' if op['ganancia'] > 0 else ''}{op['ganancia']}). Buscando la siguiente…")
