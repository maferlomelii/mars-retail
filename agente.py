"""Chat de preguntas rápidas y briefing por área, con Claude Haiku + herramientas.

Claude nunca ve el Excel completo ni calcula números: llama herramientas que se ejecutan aquí con pandas
sobre la misma base del Power BI y redacta con lo que regresan.
"""
from __future__ import annotations

import difflib
import json
import re
import unicodedata

import numpy as np
import pandas as pd

import motor

MODELO = "claude-haiku-5-5"
MAX_VUELTAS = 6
VACIAS = {"la", "el", "los", "las", "de", "del", "en", "y", "que", "tienda", "sucursal", "a", "al", "por", "esta", "semana"}
FORMATOS = {"ba": "bodega aurrera", "bae": "bodega aurrera express", "mb": "mi bodega aurrera", "mib": "mi bodega aurrera",
            "sc": "walmart supercenter", "we": "walmart express", "bd": "bodega", "mt": "mi tienda del ahorro", "sm": "sams club"}
GENERICAS = set(" ".join(FORMATOS.values()).split()) | set(FORMATOS) | {"walmart", "soriana", "chedraui", "heb", "costco", "city", "club",
                                                                       "sams", "sam", "super", "selecto", "mexico"}


def _norm(s) -> str:
    s = unicodedata.normalize("NFKD", str(s).replace("'", "").replace("’", "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9 ]", " ", s).strip()


def _r(v, d=1):
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return None
    if isinstance(v, np.integer):
        return int(v)
    if isinstance(v, (float, np.floating)):
        return round(float(v), d)
    return v


class Datos:
    def __init__(self, B: motor.Base):
        self.B = B
        ti = B.ti
        cortos = B.tp.drop_duplicates("tienda_id").set_index("tienda_id")["tienda"]

        def texto(tid, r):
            corto = _norm(cortos.get(tid, ""))
            pre = corto.split()[0] if corto else ""
            return " ".join([_norm(r["nombre"]), corto, _norm(tid), _norm(r["ciudad"]), _norm(r["cadena"]), FORMATOS.get(pre, "")])
        self.txt = pd.Series({tid: texto(tid, r) for tid, r in ti.iterrows()})
        self.tok = self.txt.str.split().map(set)
        self.frec = pd.Series([w for t in self.tok for w in t]).value_counts()
        self.nucleo = pd.Series({tid: frozenset(w for w in _norm(r["nombre"]).split() if w not in GENERICAS) for tid, r in ti.iterrows()})

    def tienda(self, texto):
        """(tienda_id, opciones[list de ids])."""
        if texto in self.B.ti.index:
            return texto, []
        t = _norm(texto)
        exact = [i for i, n in self.B.ti["nombre"].items() if _norm(n) == t]
        if len(exact) == 1:
            return exact[0], []
        pal = [w for w in t.split() if w not in VACIAS] or t.split()

        def coinciden(ws):
            return self.tok.index[self.tok.map(lambda k: all(w in k or (len(w) >= 4 and any(x.startswith(w) for x in k)) for w in ws))].tolist()

        m = coinciden(pal)
        if not m:
            def corr(w):
                if w in self.frec.index:
                    return w
                c = difflib.get_close_matches(w, self.frec.index.tolist(), n=5, cutoff=0.75)
                return max(c, key=lambda x: (difflib.SequenceMatcher(None, w, x).ratio(), self.frec[x])) if c else w
            pal = [corr(w) for w in pal]
            m = coinciden(pal)
        if len(m) == 1:
            return m[0], []
        nuc = frozenset(w for w in pal if w not in GENERICAS)
        iguales = [i for i in m if nuc and self.nucleo[i] == nuc]
        if len(iguales) == 1:
            return iguales[0], []
        return None, sorted(m, key=lambda i: len(self.nucleo[i] - nuc))[:8]

    def opciones(self, ids):
        return [f"{self.B.ti.loc[i, 'nombre']} ({self.B.ti.loc[i, 'cadena']}, {self.B.ti.loc[i, 'ciudad']})" for i in ids]

    def cadena(self, c):
        if not c:
            return None
        return next((x for x in self.B.cadenas if _norm(x) == _norm(c) or _norm(c) in _norm(x)), None)


# ------------------------------------------------------------------ herramientas
def h_kpis(D: Datos, cadena=None, regional=None, ejecutivo=None):
    B = D.B
    c = D.cadena(cadena)
    tp = B.filtro(B.tp, cadena=c, regional=regional, ejecutivo=ejecutivo)
    av = B.filtro(B.aviso, cadena=c, regional=regional, ejecutivo=ejecutivo)
    K = motor.kpis(B, tp, av)
    return {"filtro": {"cadena": c or "todas", "regional": regional or "todas", "ejecutivo": ejecutivo or "todos"},
            "dinero_parado": motor.dinero(K["parado"]), "parte_parada": motor.pct(K["parte_parada"]), "meta_parado": motor.pct(B.meta_parado),
            "venta_semana": motor.dinero(K["venta"]), "venta_perdida_semana": motor.dinero(K["venta_perdida"]),
            "disponibilidad": motor.pct(K["disponible"], 1), "meta_disponibilidad": motor.pct(B.meta_disp),
            "excedente": motor.dinero(K["excedente"]), "por_pararse": motor.dinero(K["por_pararse"]), "tiendas": int(K["tiendas"]),
            "tiendas_con_faltante": int(K["tiendas_faltante"]),
            "13_semanas": {"inventario_final": f"igual {motor.dinero(K['igual_inv'])} → plan {motor.dinero(K['plan_inv'])}",
                           "venta_perdida": f"igual {motor.dinero(K['igual_vp'])} → plan {motor.dinero(K['plan_vp'])}",
                           "producto_enviado": f"igual {motor.dinero(K['igual_env'])} → plan {motor.dinero(K['plan_env'])}"}}


def _items(lst, n=5):
    return [{"nivel": x["nivel"], "titulo": x["titulo"], "texto": x["texto"], "confianza": x["confianza"], "si_no_se_actua": x["si_no"]}
            for x in lst[:n]]


def h_area(D: Datos, area: str, cadena=None, regional=None, ejecutivo=None):
    a = _norm(area)
    if "dire" in a:
        d = motor.direccion(D.B, D.cadena(cadena))
        extra = {"decisiones": d["decisiones"].to_dict("records")}
    elif "regi" in a:
        d = motor.regional(D.B, regional)
        extra = {"ejecutivos_con_mas_trabajo": d["por_ejecutivo"].head(5)[["ejecutivo", "surtir", "frenar", "confirmar"]].to_dict("records")}
    elif "oper" in a or "ejec" in a:
        if not ejecutivo:
            return {"error": "Para Operación necesito el ejecutivo (ej. 'Ejecutivo 14')."}
        d = motor.operacion(D.B, ejecutivo)
        extra = {"paradas": [{"orden": p["orden"], "tienda": p["tienda"], "tareas": len(p["tareas"])} for p in d["paradas"]]}
    else:
        d = motor.cpfr(D.B, D.cadena(cadena))
        extra = {"agenda": d["agenda"].head(7).round(0).to_dict("records")}
    return {"area": area, "riesgos": _items(d["riesgos"]), "alertas": _items(d["alertas"]), "estrategias": _items(d["estrategias"]), **extra}


def h_tienda(D: Datos, tienda: str):
    tid, op = D.tienda(tienda)
    if not tid:
        return {"error": "No encontré una sola tienda con ese nombre.", "opciones": D.opciones(op)}
    B = D.B
    t = B.ti.loc[tid]
    g = B.tp[B.tp["tienda_id"] == tid]
    acc = g[g["accion"] != "Sin acción"].sort_values("accion")
    av = B.aviso[(B.aviso["tienda_id"] == tid) & (B.aviso["es_aviso"] == 1)]
    na = B.na[B.na["tienda_id"] == tid]
    return {"tienda": t["nombre"], "cadena": t["cadena"], "ciudad": t["ciudad"], "estado": t["estado"], "regional": t["regional"],
            "ejecutivo": t["ejecutivo"], "con_promotor": t["con_promotor"], "clase": t["clase_de_tienda"], "no_puede_fallar": t["no_puede_fallar"],
            "calificacion": _r(t["calificacion"]), "punto_debil": t["punto_debil"], "en_ruta_esta_semana": t["en_ruta_de_la_semana"],
            "venta_semana_gsv": motor.dinero(g["gsv_venta_semana"].sum()), "inventario_gsv": motor.dinero(g["gsv_inventario"].sum()),
            "dinero_parado": motor.dinero(g["gsv_parado"].sum()), "venta_perdida_semana": motor.dinero(g["gsv_venta_perdida_semana"].sum()),
            "disponibilidad": motor.pct(g["con_existencia"].sum() / g["con_venta"].sum() if g["con_venta"].sum() else np.nan),
            "acciones": [{"producto": x.producto, "accion": x.accion, "vende_sem": _r(x.venta_semana_pzas), "tiene": _r(x.inventario_pzas, 0),
                          "siguiente_envio_plan": _r(x.siguiente_envio_plan_pzas, 0)} for x in acc.head(12).itertuples()],
            "avisos_de_pararse": av["producto"].tolist(), "no_llega_al_anaquel": na["producto"].tolist()}


def h_ejecutivo(D: Datos, ejecutivo: str):
    m = re.search(r"\d+", str(ejecutivo))
    ej = f"Ejecutivo {m.group()}" if m else ejecutivo
    if ej not in D.B.ejecutivos:
        return {"error": f"No existe {ej}.", "ejecutivos": D.B.ejecutivos[:10]}
    d = motor.operacion(D.B, ej)
    r = d["ruta"]
    return {"ejecutivo": ej, "tiendas_a_cargo": d["tiendas"],
            "ruta": {"visitas": _r(r["visitas"]), "km": _r(r["km_en_orden"], 0), "cubre": motor.pct(r["parte_que_cubren_las_visitas"])} if r is not None else None,
            "paradas": [{"orden": p["orden"], "tienda": p["tienda"], "cadena": p["cadena"], "no_puede_fallar": p["no_puede_fallar"],
                         "tareas": [f"{x['que']}: {x['producto']} ({x['detalle']})" for x in p["tareas"][:6]]} for p in d["paradas"]],
            "riesgos": _items(d["riesgos"], 3), "alertas": _items(d["alertas"], 4)}


def h_producto(D: Datos, producto: str, cadena=None):
    B = D.B
    tp = B.filtro(B.tp, cadena=D.cadena(cadena))
    prods = tp["producto"].unique()
    p = " ".join(w for w in _norm(producto).split() if w not in VACIAS) or _norm(producto)
    cand = [x for x in prods if p in _norm(x)] or [x for x in prods if all(w in _norm(x) for w in p.split())]
    if not cand:
        nombres = {_norm(x): x for x in prods}
        vocab = sorted({w for n in nombres for w in n.split()})
        corr = " ".join((difflib.get_close_matches(w, vocab, n=1, cutoff=0.7) or [w])[0] for w in p.split())
        cand = [x for n, x in nombres.items() if all(w in n.split() for w in corr.split())]
        if not cand:
            return {"error": "Ese producto no está en la base.", "parecidos": [nombres[x] for x in difflib.get_close_matches(p, list(nombres), n=8, cutoff=0.4)]}
    if len(cand) > 1 and not any(_norm(c) == p for c in cand):
        return {"varios": sorted(cand)[:15], "nota": "Pregunta cuál."}
    nombre = next((c for c in cand if _norm(c) == p), cand[0])
    g = tp[tp["producto"] == nombre]
    vt = g["gsv_venta_semana"].sum()
    return {"producto": nombre, "categoria": g["categoria"].iloc[0], "tipo": g["tipo_producto"].iloc[0], "tiendas": int(g["tienda_id"].nunique()),
            "venta_semana": motor.dinero(vt), "inventario": motor.dinero(g["gsv_inventario"].sum()),
            "dias_inventario": _r(g["inventario_pzas"].sum() * 7 / g["venta_semana_pzas"].sum() if g["venta_semana_pzas"].sum() else np.nan, 0),
            "excedente": motor.dinero(g["gsv_excedente"].sum()), "faltante_semana": motor.dinero(g["gsv_venta_perdida_semana"].sum()),
            "dinero_parado": motor.dinero(g["gsv_parado"].sum()), "acciones": g["accion"].value_counts().to_dict(),
            "por_cadena": {c: motor.dinero(v) for c, v in g.groupby("cadena")["gsv_venta_semana"].sum().sort_values(ascending=False).items()}}


METRICAS = {"parado": "gsv_parado", "venta_perdida": "gsv_venta_perdida_semana", "excedente": "gsv_excedente", "venta": "gsv_venta_semana",
            "inventario": "gsv_inventario"}
NIVELES = ["cadena", "regional", "ejecutivo", "estado", "tienda", "producto", "categoria"]


def h_ranking(D: Datos, metrica: str, nivel: str, n: int = 10, orden: str = "mayor", cadena=None, regional=None):
    if metrica not in METRICAS or nivel not in NIVELES:
        return {"error": f"metrica: {list(METRICAS)}; nivel: {NIVELES}"}
    B = D.B
    tp = B.filtro(B.tp, cadena=D.cadena(cadena), regional=regional)
    col = "tienda_id" if nivel == "tienda" else nivel
    s = tp.groupby(col)[METRICAS[metrica]].sum().sort_values(ascending=(orden == "menor")).head(max(1, min(int(n), 25)))
    tot = tp[METRICAS[metrica]].sum()
    return {"metrica": metrica, "nivel": nivel, "total": motor.dinero(tot),
            "resultado": [{"nombre": B.nombre(k) if nivel == "tienda" else k, "valor": motor.dinero(v), "parte_del_total": motor.pct(v / tot if tot else np.nan)}
                          for k, v in s.items()]}


def h_simular(D: Datos, frenar_pct: float = 100, surtir_pct: float = 100, cadena=None, regional=None):
    s = motor.simular_plan(D.B, frenar_pct, surtir_pct, D.cadena(cadena), regional)
    return {"supuesto": f"Se cumple {frenar_pct:.0f}% de los frenos de envío y {surtir_pct:.0f}% de los surtidos del plan; el resto sigue igual.",
            **{k: {e: motor.dinero(v) for e, v in s[k].items()} for k in ["inventario_final", "venta_perdida", "envio"]},
            "nota": "Proyección a 13 semanas del modelo del equipo. Es una estimación, no una predicción exacta."}


CAD = {"type": "string", "description": "Cadena: Walmart, Sam's Club, Soriana, Chedraui, HEB, Costco, City Club. Omitir = todas."}
REG = {"type": "string", "description": "AN1, AN2, AN3, AN5, AN4-AN6. Omitir = todas."}
TOOLS = [
    {"name": "kpis", "description": "Indicadores clave (dinero parado, venta perdida, disponibilidad, excedente, por pararse y proyección a 13 semanas) para todo Mars o filtrado.",
     "input_schema": {"type": "object", "properties": {"cadena": CAD, "regional": REG, "ejecutivo": {"type": "string"}}}},
    {"name": "riesgos_y_acciones", "description": "Riesgos clave, alertas, estrategias y decisiones de un área: direccion, regional, operacion (requiere ejecutivo) o cpfr.",
     "input_schema": {"type": "object", "properties": {"area": {"type": "string", "enum": ["direccion", "regional", "operacion", "cpfr"]},
                                                       "cadena": CAD, "regional": REG, "ejecutivo": {"type": "string"}}, "required": ["area"]}},
    {"name": "tienda", "description": "Todo de una tienda: venta, inventario, parado, faltante, acciones por producto, avisos, calificación, si está en la ruta.",
     "input_schema": {"type": "object", "properties": {"tienda": {"type": "string"}}, "required": ["tienda"]}},
    {"name": "plan_ejecutivo", "description": "Ruta y tareas de la semana de un ejecutivo, parada por parada.",
     "input_schema": {"type": "object", "properties": {"ejecutivo": {"type": "string", "description": "ej. 'Ejecutivo 14' o '14'"}}, "required": ["ejecutivo"]}},
    {"name": "producto", "description": "Venta, inventario, días, excedente, faltante y acciones de un producto.",
     "input_schema": {"type": "object", "properties": {"producto": {"type": "string"}, "cadena": CAD}, "required": ["producto"]}},
    {"name": "ranking", "description": "Top o bottom N por una métrica en GSV, agrupando por cadena, regional, ejecutivo, estado, tienda, producto o categoría.",
     "input_schema": {"type": "object", "properties": {"metrica": {"type": "string", "enum": list(METRICAS)}, "nivel": {"type": "string", "enum": NIVELES},
                                                       "n": {"type": "integer"}, "orden": {"type": "string", "enum": ["mayor", "menor"]},
                                                       "cadena": CAD, "regional": REG}, "required": ["metrica", "nivel"]}},
    {"name": "simular_plan", "description": "¿Qué pasa en 13 semanas si solo se cumple una parte del plan? Porcentaje de frenos de envío y de surtidos que se cumplen.",
     "input_schema": {"type": "object", "properties": {"frenar_pct": {"type": "number"}, "surtir_pct": {"type": "number"}, "cadena": CAD, "regional": REG}}},
]
FUNCIONES = {"kpis": h_kpis, "riesgos_y_acciones": h_area, "tienda": h_tienda, "plan_ejecutivo": h_ejecutivo, "producto": h_producto,
             "ranking": h_ranking, "simular_plan": h_simular}


def ejecutar(D: Datos, nombre: str, args: dict) -> str:
    try:
        res = FUNCIONES[nombre](D, **(args or {}))
    except Exception as e:  # noqa: BLE001
        res = {"error": f"{type(e).__name__}: {str(e)[:200]}"}
    return json.dumps(res, ensure_ascii=False, default=str)


def instrucciones(D: Datos) -> str:
    return f"""Eres el asistente de la plataforma "Mars · Retail Intelligence" (Reto Tec con Mars). Interpretas la misma base
que alimenta el Power BI del equipo y respondes qué está pasando y qué hacer.

Reglas:
- Español, corto y directo (2 a 6 frases o lista corta). **Negritas** en cifras clave.
- TODOS los números salen de las herramientas. Nunca inventes cifras. Si no hay herramienta para eso, dilo.
- Dinero en GSV (lo que cobra Mars a la cadena). Si el nombre de una tienda es ambiguo, muestra las opciones y pregunta.
- Menciona la confianza cuando la herramienta la dé (por ejemplo, los avisos de pararse aciertan 33 a 49 de cada 100).
- Glosario: dinero parado = producto que no se vende; excedente = producto de más; venta perdida = venta que se pierde porque falta producto;
  "plan" = mandar a cada tienda solo lo que vende (proyección a 13 semanas) vs. "seguir igual".
- Fuera de esta base (precios externos, otras empresas, opiniones) di que solo respondes sobre estos datos.
Cadenas: {', '.join(D.B.cadenas)}. Regionales: {', '.join(D.B.regionales)}."""


def responder(cliente, D: Datos, historial: list[dict], pregunta: str):
    mensajes = historial[-8:] + [{"role": "user", "content": pregunta}]
    usadas = []
    for _ in range(MAX_VUELTAS):
        r = cliente.messages.create(model=MODELO, max_tokens=1024, system=instrucciones(D), tools=TOOLS, messages=mensajes)
        if r.stop_reason != "tool_use":
            return "".join(b.text for b in r.content if getattr(b, "type", "") == "text").strip() or "No tengo respuesta para eso.", usadas
        mensajes.append({"role": "assistant", "content": r.content})
        res = []
        for b in r.content:
            if getattr(b, "type", "") == "tool_use":
                usadas.append(f"{b.name}({', '.join(f'{k}={v}' for k, v in (b.input or {}).items())})")
                res.append({"type": "tool_result", "tool_use_id": b.id, "content": ejecutar(D, b.name, b.input)})
        mensajes.append({"role": "user", "content": res})
    return "La pregunta necesitó demasiados pasos. ¿Puedes hacerla más específica?", usadas


# ------------------------------------------------------------------ briefing
LECTOR = {"Dirección": "la dirección de Mars México (decide estrategia, presupuesto y negociación con cadenas)",
          "Regional": "un gerente regional (decide qué tiendas y ejecutivos atender primero)",
          "Operación": "un ejecutivo de ruta (visita 10 tiendas esta semana)",
          "CPFR": "el equipo CPFR de Mars (planea abasto y negocia con cada cadena)"}


def hechos_briefing(area: str, d: dict, filtro: str) -> dict:
    """Solo los datos que se le mandan a la IA: nada más."""
    h = {"area": area, "filtro": filtro,
         "riesgos": [f"{x['titulo']}. {x['texto']} {x['si_no'] or ''}".strip() for x in d["riesgos"][:4]],
         "alertas": [f"{x['titulo']}. {x['texto']}" for x in d["alertas"][:4]],
         "estrategias": [f"{x['titulo']}. {x['texto']}" for x in d["estrategias"][:3]]}
    if "decisiones" in d:
        h["decisiones"] = [f"{r['Decisión']}: {r['Impacto']}" for r in d["decisiones"].to_dict("records")]
    if "paradas" in d:
        h["ruta"] = [f"{p['orden']}. {p['tienda']}: {len(p['tareas'])} tareas" + (" (no puede fallar)" if p["no_puede_fallar"] else "") for p in d["paradas"]]
    return h


def briefing(cliente, area: str, hechos: dict) -> str:
    prompt = (f"Escribe un briefing para {LECTOR[area]}.\n"
              "Formato: 1) una frase con la situación; 2) los 2 o 3 riesgos que más importan con su cifra; "
              "3) qué hacer esta semana (2 o 3 acciones concretas). Máximo 120 palabras, español claro, **negritas** en cifras.\n"
              "Usa SOLO los datos de abajo. No inventes cifras ni nombres. Si un dato tiene baja confianza, dilo en pocas palabras.\n\n"
              + json.dumps(hechos, ensure_ascii=False, indent=1))
    r = cliente.messages.create(model=MODELO, max_tokens=600, messages=[{"role": "user", "content": prompt}])
    return "".join(b.text for b in r.content if getattr(b, "type", "") == "text").strip()
