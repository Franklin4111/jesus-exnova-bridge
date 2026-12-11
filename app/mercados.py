"""Catálogo de mercados agrupados para la lista desplegable."""

from __future__ import annotations

import iqoptionapi.constants as OP

MONEDAS = {"EUR", "USD", "GBP", "JPY", "AUD", "CAD", "CHF", "NZD", "NOK", "SEK", "DKK", "PLN", "TRY",
           "ZAR", "MXN", "SGD", "HKD", "INR", "BRL", "RUB", "CZK", "HUF", "THB", "ILS"}
MATERIAS = {"XAUUSD": "Oro", "XAGUSD": "Plata", "XPTUSD": "Platino",
            "UKOUSD": "Petróleo Brent", "USOUSD": "Petróleo WTI"}
INDICES = {"US30": "Dow Jones", "USNDAQ100": "Nasdaq 100", "USSPX500": "S&P 500", "GERMANY30": "DAX Alemania",
           "UK100": "FTSE 100", "FRANCE40": "CAC 40", "SPAIN35": "IBEX 35", "JAPAN225": "Nikkei 225",
           "HONGKONG50": "Hang Seng", "AUS200": "ASX 200", "DUBAI": "Dubái", "TA25": "Tel Aviv 25"}
ETFS = {"SPY", "QQQ", "DIA", "IWM", "EEM", "FXI", "GDX", "XOP", "XLK", "XLE", "XLU", "IEMG", "XLY", "IYR",
        "SQQQ", "OIH", "SMH", "EWJ", "XLB", "TLT", "SDS", "EWW", "XME", "QID", "MJ"}
CRIPTO = {"BTC": "Bitcoin", "ETH": "Ethereum", "XRP": "Ripple", "LTC": "Litecoin", "DSH": "Dash",
          "BCH": "Bitcoin Cash", "OMG": "OMG", "ZEC": "Zcash", "ETC": "Ethereum Classic", "BTG": "Bitcoin Gold",
          "QTM": "Qtum", "XLM": "Stellar", "TRX": "Tron", "EOS": "EOS", "IOT": "IOTA", "NEO": "NEO",
          "ADA": "Cardano", "XEM": "NEM", "BNB": "Binance Coin", "BSV": "Bitcoin SV", "ONT": "Ontology",
          "ATOM": "Cosmos", "DOT": "Polkadot", "DOGE": "Dogecoin", "LINK": "Chainlink"}
ORDEN_GRUPOS = ["Forex OTC", "Forex", "Materias primas", "Cripto", "Índices", "ETF", "Acciones"]


def _es_par(nombre: str) -> bool:
    return len(nombre) == 6 and nombre[:3] in MONEDAS and nombre[3:] in MONEDAS


def clasificar(nombre: str) -> tuple[str, str]:
    """Devuelve (grupo, etiqueta legible)."""
    base = nombre.removesuffix("-OTC")
    if nombre.endswith("-OTC") and _es_par(base):
        return "Forex OTC", f"{base[:3]}/{base[3:]} OTC"
    if _es_par(nombre):
        return "Forex", f"{nombre[:3]}/{nombre[3:]}"
    if nombre in MATERIAS:
        return "Materias primas", MATERIAS[nombre]
    if nombre in INDICES:
        return "Índices", INDICES[nombre]
    if nombre in ETFS:
        return "ETF", nombre
    cripto = nombre.removesuffix("-L").removesuffix("USD")
    if nombre.removesuffix("-L").endswith("USD") and cripto in CRIPTO:
        return "Cripto", f"{CRIPTO[cripto]} ({cripto})" + (" L" if nombre.endswith("-L") else "")
    return "Acciones", nombre.replace(":US", "").replace("-CHIX", "")


def catalogo(abiertos: set[str] | None) -> list[dict]:
    """Lista de grupos con sus mercados. Si se sabe cuáles están abiertos, van primero y marcados."""
    grupos: dict[str, list[dict]] = {g: [] for g in ORDEN_GRUPOS}
    for nombre in OP.ACTIVES:
        g, etiqueta = clasificar(nombre)
        abierto = None if abiertos is None else (nombre in abiertos)
        grupos[g].append({"id": nombre, "nombre": etiqueta, "abierto": abierto})
    salida = []
    for g in ORDEN_GRUPOS:
        items = sorted(grupos[g], key=lambda x: (x["abierto"] is False, x["nombre"]))
        if items:
            salida.append({"grupo": g, "mercados": items})
    return salida
