"""Motor de interpretación: lee el Excel que alimenta el Power BI (Mars_PowerBI_modelo.xlsx) y lo convierte
en riesgos, alertas, acciones y estrategias por área (Dirección, Regional, Operación, CPFR).

Todo en GSV (lo que cobra Mars a la cadena), igual que el Power BI. No depende de Streamlit.
Cada riesgo / alerta / estrategia es un dict:
  {"nivel": "rojo"|"ambar"|"verde", "titulo", "texto", "valor" (pesos, para ordenar), "confianza", "si_no"}
"""
from __future__ import annotations

import io

import numpy as np
import pandas as pd

HOJAS = ["TiendaProducto", "Tiendas", "Aviso", "NoAnaquel", "RutasEjecutivo", "Ejecutivos", "Regionales",
         "Estados", "Metas", "CadenaSemana", "LlegadaEnCamino", "AgotadosQueSiguen", "TiendaSemana", "Surtido"]
ACCIONES_ORDEN = ["Surtir primero", "Frenar el siguiente envío", "Por confirmar en tienda", "Surtir y ver si la venta sube",
                  "Esperar: apenas llega"]


# ------------------------------------------------------------------ formato
def dinero(v) -> str:
    if v is None or pd.isna(v):
        return "—"
    s = "−" if v < 0 else ""
    v = abs(float(v))
    if v >= 1e6:
        return f"{s}${v / 1e6:,.1f} M"
    if v >= 1e4:
        return f"{s}${v / 1e3:,.0f} mil"
    if v >= 1e3:
        return f"{s}${v / 1e3:,.1f} mil"
    return f"{s}${v:,.0f}"


def pct(v, d=0) -> str:
    return "—" if v is None or pd.isna(v) else f"{v * 100:.{d}f} %"


def num(v) -> str:
    return "—" if v is None or pd.isna(v) else f"{v:,.0f}"


def item(nivel, titulo, texto, valor=0.0, confianza=None, si_no=None):
    return {"nivel": nivel, "titulo": titulo, "texto": texto, "valor": float(valor or 0), "confianza": confianza, "si_no": si_no}


def ordenar(items):
    peso = {"rojo": 0, "ambar": 1, "verde": 2}
    return sorted(items, key=lambda x: (peso[x["nivel"]], -x["valor"]))


# ------------------------------------------------------------------ carga
class Base:
    """Todas las hojas del Excel + columnas derivadas en GSV."""

    def __init__(self, contenido):
        fuente = io.BytesIO(contenido) if isinstance(contenido, (bytes, bytearray)) else contenido
        try:
            x = pd.ExcelFile(fuente, engine="calamine")
        except Exception:  # noqa: BLE001
            if hasattr(fuente, "seek"):
                fuente.seek(0)
            x = pd.ExcelFile(fuente)
        faltan = [h for h in HOJAS if h not in x.sheet_names]
        if faltan:
            raise ValueError("Al Excel le faltan hojas: " + ", ".join(faltan))
        self.h = {n: pd.read_excel(x, n) for n in HOJAS}
        tp = self.h["TiendaProducto"]
        g = tp["gsv_pieza"].fillna(0)
        for k in ["inventario_final", "venta_perdida", "envio"]:
            for e in ["igual", "plan"]:
                tp[f"gsv_{e}_{k}"] = tp[f"{e}_{k}_pzas"].fillna(0) * g
        tp["gsv_sig_envio_plan"] = tp["siguiente_envio_plan_pzas"].fillna(0) * g
        tp["gsv_sig_envio_igual"] = tp["siguiente_envio_igual_pzas"].fillna(0) * g
        tp["gsv_valor_tienda"] = np.where(tp["apenas_llega"] == "No", tp["gsv_inventario"], 0.0)
        self.tp = tp
        ti = self.h["Tiendas"].copy()
        ti["nombre"] = ti["nombre"].fillna(ti["tienda_id"])
        self.ti = ti.set_index("tienda_id")
        av = self.h["Aviso"].merge(tp[["tienda_id", "producto", "gsv_pieza"]], on=["tienda_id", "producto"], how="left")
        av["gsv_riesgo"] = av["piezas_en_riesgo"].fillna(0) * av["gsv_pieza"].fillna(0)
        self.aviso = av
        self.na = self.h["NoAnaquel"]
        metas = self.h["Metas"].set_index("meta")["valor"].to_dict()
        self.meta_parado = metas.get("Dinero parado: parte del valor en tienda", 0.20)
        self.meta_disp = metas.get("Producto disponible: mínimo", 0.94)
        self.cadenas = sorted(tp["cadena"].dropna().unique())
        self.regionales = [r for r in self.h["Regionales"]["regional"] if not str(r).startswith("Sin ruteo")]
        self.ejecutivos = sorted(self.h["RutasEjecutivo"]["ejecutivo"].dropna().unique(), key=lambda e: (len(e), e))

    def filtro(self, df, cadena=None, regional=None, ejecutivo=None):
        m = pd.Series(True, index=df.index)
        if cadena and "cadena" in df:
            m &= df["cadena"] == cadena
        if regional and "regional" in df:
            m &= df["regional"] == regional
        if ejecutivo and "ejecutivo" in df:
            m &= df["ejecutivo"] == ejecutivo
        return df[m]

    def nombre(self, tid):
        return self.ti["nombre"].get(tid, tid)


def kpis(B: Base, tp: pd.DataFrame, av: pd.DataFrame) -> dict:
    valor = tp["gsv_valor_tienda"].sum()
    venta = tp["gsv_venta_semana"].sum()
    return {"parado": tp["gsv_parado"].sum(), "valor_tienda": valor, "parte_parada": tp["gsv_parado"].sum() / valor if valor else np.nan,
            "meta_parado": valor * B.meta_parado, "venta": venta, "venta_perdida": tp["gsv_venta_perdida_semana"].sum(),
            "parte_perdida": tp["gsv_venta_perdida_semana"].sum() / venta if venta else np.nan,
            "disponible": tp["con_existencia"].sum() / tp["con_venta"].sum() if tp["con_venta"].sum() else np.nan,
            "excedente": tp["gsv_excedente"].sum(), "por_pararse": av["gsv_riesgo"].sum(),
            "tiendas_faltante": tp.loc[tp["gsv_venta_perdida_semana"] > 0, "tienda_id"].nunique(),
            "igual_inv": tp["gsv_igual_inventario_final"].sum(), "plan_inv": tp["gsv_plan_inventario_final"].sum(),
            "igual_vp": tp["gsv_igual_venta_perdida"].sum(), "plan_vp": tp["gsv_plan_venta_perdida"].sum(),
            "igual_env": tp["gsv_igual_envio"].sum(), "plan_env": tp["gsv_plan_envio"].sum(),
            "tiendas": tp["tienda_id"].nunique()}


def tabla_acciones(tp: pd.DataFrame) -> pd.DataFrame:
    filas = []
    for a in ACCIONES_ORDEN:
        g = tp[tp["accion"] == a]
        valor = g["gsv_venta_perdida_semana"].sum() if a.startswith("Surtir primero") else (
            g["gsv_excedente"].sum() if a in ("Frenar el siguiente envío", "Por confirmar en tienda") else np.nan)
        filas.append({"Acción": a, "Productos": len(g), "Tiendas": g["tienda_id"].nunique(), "Valor": valor})
    return pd.DataFrame(filas)


# ------------------------------------------------------------------ DIRECCIÓN
def direccion(B: Base, cadena=None) -> dict:
    tp = B.filtro(B.tp, cadena=cadena)
    av = B.filtro(B.aviso, cadena=cadena)
    K = kpis(B, tp, av)
    todo = kpis(B, B.tp, B.aviso)
    R, A, E = [], [], []

    # Riesgo 1: dinero parado arriba de la meta y dónde se concentra
    sobra = K["parado"] - K["meta_parado"]
    porc = B.tp.groupby("cadena")["gsv_parado"].sum().sort_values(ascending=False)
    top_c = porc.index[0]
    txt = (f"Hay {dinero(K['parado'])} de producto que no se mueve: {pct(K['parte_parada'])} de lo que hay en tienda "
           f"(meta {pct(B.meta_parado)}).")
    if not cadena:
        txt += f" {top_c} concentra {pct(porc.iloc[0] / porc.sum())} del total."
    R.append(item("rojo" if sobra > 0 else "verde", f"{dinero(max(sobra, 0))} parados arriba de la meta" if sobra > 0 else "Dinero parado dentro de la meta",
                  txt, sobra, "Alta: inventario y venta reportados por la cadena",
                  f"Si se sigue mandando igual, en 13 semanas el inventario llega a {dinero(K['igual_inv'])} (con el plan, {dinero(K['plan_inv'])})."))

    # Riesgo 2: venta perdida
    tA = B.ti.index[B.ti["no_puede_fallar"] == "Sí"]
    faltA = tp[tp["tienda_id"].isin(tA) & (tp["por_surtir_primero"] == 1)]
    R.append(item("rojo" if K["venta_perdida"] > 0 else "verde", f"Se pierden {dinero(K['venta_perdida'])} de venta cada semana",
                  f"Falta producto que sí se vende en {num(K['tiendas_faltante'])} tiendas ({pct(K['parte_perdida'], 1)} de la venta). "
                  f"{faltA['tienda_id'].nunique()} de ellas son tiendas que no pueden fallar (clase A).",
                  K["venta_perdida"] * 13, "Alta",
                  f"En 13 semanas: {dinero(K['igual_vp'])} si se sigue igual vs. {dinero(K['plan_vp'])} con el plan."))

    # Riesgo 3: producto por pararse (predicción)
    fuertes = av[av["es_aviso"] == 1]
    R.append(item("ambar", f"{dinero(K['por_pararse'])} de producto que hoy se vende podría pararse",
                  f"El modelo marca {len(fuertes)} avisos fuertes ({pct((fuertes['con_promotor'] == 'Sí').mean() if len(fuertes) else np.nan)} en tiendas con promotor, "
                  "donde sí se puede actuar en la visita).", K["por_pararse"],
                  "Media: de los 100 avisos más seguros se cumplen entre 33 y 49"))

    # Riesgo 4: calidad del reporte de Walmart
    if not cadena or cadena == "Walmart":
        ags = B.h["AgotadosQueSiguen"]
        w = ags[ags["cadena"] == "Walmart"]
        sigue = (w["parte_que_sigue_agotada"] * w["agotados"]).sum() / w["agotados"].sum() if len(w) else np.nan
        R.append(item("ambar", "Walmart: el reporte no muestra toda la venta",
                      f"37 % de la venta de Walmart ya no viene en el reporte de Mars (cálculo del equipo) y {pct(sigue)} de sus agotados siguen agotados a la semana siguiente. "
                      "Las decisiones sobre Walmart se toman con datos incompletos.", 0, "Alta: comparación entre semanas de la base"))

    # Decisiones del periodo: corto, pero con DÓNDE se concentra cada una (2 o 3 nombres)
    acc = []
    tp_ = tp.assign(_cambio=tp["gsv_plan_envio"] - tp["gsv_igual_envio"])
    porcad = tp_.groupby("cadena")["_cambio"].apply(lambda x: x.abs().sum()).sort_values(ascending=False)
    donde1 = []
    for cad_ in porcad[porcad > 0].head(2).index:
        g_ = tp_[tp_["cadena"] == cad_].groupby("producto")["_cambio"].sum()
        g_ = g_.reindex(g_.abs().sort_values(ascending=False).index).head(2)
        donde1.append(f"{cad_}: " + ", ".join(f"{'frenar' if v < 0 else 'surtir'} {p_}" for p_, v in g_.items() if abs(v) > 0))
    d_inv, d_vp = K["igual_inv"] - K["plan_inv"], K["igual_vp"] - K["plan_vp"]
    imp1 = (f"Inventario {'−' if d_inv >= 0 else '+'}{dinero(abs(d_inv))} · venta perdida −{dinero(d_vp)} (13 sem)")
    acc.append({"Decisión": "Mandar a cada tienda solo lo que vende (plan de envíos)", "Responsable": "Dirección comercial + CPFR",
                "Impacto": imp1, "Dónde se concentra": " · ".join(donde1) or "—", "Detalle en": "CPFR",
                "_v": abs(d_inv) + d_vp})
    fa = faltA.join(B.ti[["regional", "nombre"]].rename(columns={"regional": "_reg"}), on="tienda_id")
    porreg = fa.groupby("_reg")["gsv_venta_perdida_semana"].sum().sort_values(ascending=False)
    portienda = fa.groupby("nombre")["gsv_venta_perdida_semana"].sum().sort_values(ascending=False)
    regs_ = [r for r in porreg.index if not str(r).startswith("Sin ruteo")][:2]
    donde2 = " y ".join(regs_) or "tiendas sin ruteo"
    if len(portienda):
        donde2 += f"; la más urgente: {portienda.index[0]} ({dinero(portienda.iloc[0])}/sem)"
    acc.append({"Decisión": "Surtir primero en tiendas que no pueden fallar", "Responsable": "Gerentes regionales",
                "Impacto": f"{faltA['tienda_id'].nunique()} tiendas A · {dinero(faltA['gsv_venta_perdida_semana'].sum())}/semana",
                "Dónde se concentra": donde2 if len(fa) else "—", "Detalle en": "Regional",
                "_v": faltA["gsv_venta_perdida_semana"].sum() * 13})
    cand = B.ti[B.ti["candidata_a_promotor"] != "No"]
    if cadena:
        cand = cand[cand["cadena"] == cadena]
    de_paso = (cand["candidata_a_promotor"] == "De paso de una ruta").sum()
    porreg3 = cand.groupby("regional_cercano").size().sort_values(ascending=False)
    acc.append({"Decisión": "Dar cobertura de promotor a tiendas candidatas", "Responsable": "Dirección de ventas (Route-to-market)",
                "Impacto": f"{len(cand)} tiendas sin promotor",
                "Dónde se concentra": (f"{de_paso} quedan de paso de una ruta actual; más en {', '.join(porreg3.head(2).index)}" if len(cand) else "—"),
                "Detalle en": "Regional", "_v": cand["piezas_en_juego"].sum()})
    D = pd.DataFrame(acc).sort_values("_v", ascending=False)

    # Alertas
    nuevo = tp.loc[tp["apenas_llega"] == "Sí", "gsv_inventario"].sum()
    if nuevo > 0:
        A.append(item("ambar", f"{dinero(nuevo)} en producto nuevo sin historia de venta",
                      "No se puede saber todavía si se vende: revisar en 2 a 3 semanas antes de decidir si se sigue mandando.", nuevo, "Alta"))
    if K["disponible"] < B.meta_disp:
        A.append(item("rojo", f"Disponibilidad {pct(K['disponible'], 1)}, debajo de la meta de {pct(B.meta_disp)}", "Hay producto que se vende y no está en tienda.", K["venta_perdida"], "Alta"))
    else:
        A.append(item("verde", f"Disponibilidad {pct(K['disponible'], 1)}, arriba de la meta de {pct(B.meta_disp)}", "El problema principal no es que falte, sino que sobra.", 0, "Alta"))
    est = B.h["Estados"]
    debil = est[(est["grupo"] == "Hay tiendas, pero se vende poco")].sort_values("venta_que_falta_semana_pesos", ascending=False)
    if len(debil) and not cadena:
        r0 = debil.iloc[0]
        A.append(item("ambar", f"{r0['estado']} vende {pct(r0['venta_contra_lo_que_le_toca'])} de lo que le toca",
                      f"Hay tiendas, pero la venta es baja: faltan {dinero(r0['venta_que_falta_semana_pesos'])} por semana. "
                      f"Otros estados en la misma situación: {', '.join(debil['estado'].iloc[1:4]) or '—'}.",
                      r0["venta_que_falta_semana_pesos"] * 13, "Baja: dato débil" if r0.get("dato_debil") else "Media"))

    # Estrategias
    exc = tp.groupby("categoria")["gsv_excedente"].sum().sort_values(ascending=False)
    if len(exc) and exc.sum() > 0:
        E.append(item("ambar", f"Frenar primero {exc.index[0]}: tiene {pct(exc.iloc[0] / exc.sum())} del excedente",
                      "Es la categoría con más producto de más; si tiene caducidad, conviene frenar y negociar con la cadena antes que el resto.",
                      exc.iloc[0], "Alta"))
    E.append(item("verde", "Usar la calificación de tienda para priorizar visitas",
                  f"Calificación promedio {B.ti['calificacion'].mean():.0f}/100. Las tiendas debajo de 90 concentran la mayor parte del dinero parado; "
                  "visitar primero las de calificación más baja (punto débil más común: producto parado).", 0,
                  "Media: la calificación está probada solo en tiendas A"))
    if not cadena:
        E.append(item("verde", "Negociar con la cadena que más concentra el parado",
                      f"{top_c} tiene {pct(porc.iloc[0] / porc.sum())} del dinero parado: un acuerdo de devolución o promoción ahí mueve más que en todas las demás juntas.",
                      porc.iloc[0], "Alta"))
    return {"K": K, "todo": todo, "riesgos": ordenar(R), "alertas": ordenar(A), "decisiones": D.drop(columns="_v"),
            "estrategias": ordenar(E), "acciones": tabla_acciones(tp)}


def lista_ejecutable(B: Base, tp: pd.DataFrame) -> pd.DataFrame:
    """Tienda + producto + acción + valor, ordenada por pesos. Es la lista que se manda a quien ejecuta."""
    a = tp[tp["accion"].isin(ACCIONES_ORDEN[:4])].copy()
    a["Valor"] = np.where(a["accion"].str.startswith("Surtir"), a["gsv_venta_perdida_semana"] * 13, a["gsv_excedente"])
    a = a.join(B.ti[["nombre", "clase_de_tienda", "no_puede_fallar"]], on="tienda_id")
    out = pd.DataFrame({"Tienda": a["nombre"], "Cadena": a["cadena"], "Regional": a["regional"], "Ejecutivo": a["ejecutivo"],
                        "Clase": a["clase_de_tienda"], "Producto": a["producto"], "Acción": a["accion"],
                        "Vende/sem (pzs)": a["venta_semana_pzas"].round(1), "Tiene (pzs)": a["inventario_pzas"],
                        "Siguiente envío plan (pzs)": a["siguiente_envio_plan_pzas"], "Venta perdida/sem": a["gsv_venta_perdida_semana"],
                        "Producto de más": a["gsv_excedente"], "_valor": a["Valor"]})
    return out.sort_values("_valor", ascending=False)


# ------------------------------------------------------------------ REGIONAL
def regional(B: Base, reg=None) -> dict:
    tp = B.filtro(B.tp, regional=reg)
    av = B.filtro(B.aviso, regional=reg)
    K = kpis(B, tp, av)
    pais = kpis(B, B.tp, B.aviso)
    R, A, E = [], [], []
    rg = B.h["Regionales"].set_index("regional")
    if reg and reg in rg.index:
        r = rg.loc[reg]
        fuera = isinstance(r["se_separa"], str)
        R.append(item("rojo" if fuera else "verde",
                      f"{reg}: {'más producto detenido de lo esperado' if fuera else 'parado dentro de lo normal'}",
                      f"Tiene {r['parado_contra_lo_normal']:.2f} veces el parado que le tocaría por sus tiendas (1.00 = normal; rango {r['rango_desde']:.2f}–{r['rango_hasta']:.2f}). "
                      f"{pct(K['parte_parada'])} de su valor está parado (país {pct(pais['parte_parada'])}).", K["parado"], "Alta: comparación contra tiendas parecidas"))
    elif not reg:
        fuera = rg[rg["se_separa"].notna()]
        for n, r in fuera.iterrows():
            R.append(item("rojo", f"{n} tiene más producto detenido de lo esperado",
                          f"{r['parado_contra_lo_normal']:.2f} veces lo normal ({r['tiendas']:.0f} tiendas, {r['ejecutivos']:.0f} ejecutivos). Empezar a frenar envíos ahí.",
                          B.filtro(B.tp, regional=n)["gsv_parado"].sum(), "Alta"))
    ej = B.h["Ejecutivos"]
    ej = ej[ej["regional"] == reg] if reg else ej
    abajo = ej[ej["grupo"] == "Abajo del típico"].sort_values("parados_contra_esperados", ascending=False)
    if len(abajo):
        det = "; ".join(f"{r['ejecutivo']}: venta {pct(r['venta_contra_parecidas'])} de tiendas parecidas, parado {r['parados_contra_esperados']:.2f}× lo esperado"
                        for _, r in abajo.head(3).iterrows())
        R.append(item("ambar", f"{len(abajo)} ejecutivo{'s' if len(abajo) > 1 else ''} fuera de lo típico (abajo)",
                      f"{det}{' y otros' if len(abajo) > 3 else ''}. Acción: revisar con la siguiente carga antes de concluir.",
                      0, "Media: puede ser ruido de una sola carga"))
    tA = B.ti[(B.ti["no_puede_fallar"] == "Sí")].index
    faltA = tp[tp["tienda_id"].isin(tA) & (tp["por_surtir_primero"] == 1)]
    if len(faltA):
        R.append(item("rojo", f"{faltA['tienda_id'].nunique()} tiendas que no pueden fallar tienen producto por surtir",
                      f"Pierden {dinero(faltA['gsv_venta_perdida_semana'].sum())} por semana. Son clase A: van primero en la ruta.",
                      faltA["gsv_venta_perdida_semana"].sum() * 13, "Alta"))
    pt = tp.groupby("tienda_id")["gsv_parado"].sum().sort_values(ascending=False)
    if pt.sum() > 0:
        R.append(item("ambar", f"10 tiendas tienen {pct(pt.head(10).sum() / pt.sum())} del dinero parado",
                      "Concentración alta: atender esas 10 resuelve una parte grande del problema. "
                      + ", ".join(f"{B.nombre(t)} ({dinero(v)})" for t, v in pt.head(3).items()) + ".", pt.head(10).sum(), "Alta"))

    # Alertas
    fuertes = av[av["es_aviso"] == 1]
    if len(fuertes):
        A.append(item("ambar", f"{len(fuertes)} productos con aviso de pararse la próxima semana",
                      f"Valor en riesgo {dinero(fuertes['gsv_riesgo'].sum())}. Revisarlos en la visita antes de que se detengan.",
                      fuertes["gsv_riesgo"].sum(), "Media: se cumplen 33 a 49 de cada 100"))
    na = B.filtro(B.na, regional=reg)
    if len(na):
        A.append(item("rojo" if (na["nivel"] == "Casi seguro").any() else "ambar", f"{len(na)} casos de producto que no llega al anaquel",
                      f"El sistema dice que hay, pero no se vende ({(na['nivel'] == 'Casi seguro').sum()} casi seguros). Buscar en bodega o corregir inventario fantasma.",
                      na["gsv_venta_perdida"].sum() * 13, "Alta en los casi seguros"))
    prob = tp[tp["probabilidad_de_agotarse"] >= 0.5]
    if len(prob):
        A.append(item("ambar", f"{len(prob)} productos con 50 % o más de probabilidad de agotarse",
                      f"En {prob['tienda_id'].nunique()} tiendas. Venta en riesgo {dinero(prob['gsv_venta_semana'].sum())}/semana.",
                      prob["gsv_venta_semana"].sum(), "Media: predicción del modelo"))

    # Acciones por ejecutivo
    g = tp[tp["ejecutivo"] != "Sin ruteo"].groupby("ejecutivo").agg(
        surtir=("por_surtir_primero", "sum"), frenar=("envio_por_frenar", "sum"),
        confirmar=("accion", lambda s: (s == "Por confirmar en tienda").sum()),
        venta_perdida=("gsv_venta_perdida_semana", "sum"), parado=("gsv_parado", "sum"))
    rutas = B.h["RutasEjecutivo"].set_index("ejecutivo")
    g = g.join(rutas[["visitas", "parte_que_cubren_las_visitas"]])
    g["valor"] = g["venta_perdida"] * 13 + g["parado"]
    porej = g.sort_values("valor", ascending=False).reset_index()

    # Estrategias
    cand = B.ti[(B.ti["candidata_a_promotor"] != "No") & ((B.ti["regional_cercano"] == reg) if reg else True)]
    if len(cand):
        E.append(item("verde", f"{len(cand)} tiendas sin promotor podrían sumarse a una ruta",
                      f"{(cand['candidata_a_promotor'] == 'De paso de una ruta').sum()} quedan de paso (5 km o menos) de una ruta actual: se agregan sin contratar.",
                      cand["piezas_en_juego"].sum(), "Alta: distancia real"))
    rr = B.h["RutasEjecutivo"]
    rr = rr[rr["regional"] == reg] if reg else rr
    if len(rr):
        ahorro = 1 - rr["km_en_orden"].sum() / rr["km_por_prioridad"].sum()
        E.append(item("verde", f"Ordenar las rutas ahorra {pct(ahorro)} de kilómetros",
                      f"Visitar en orden de cercanía (no solo de prioridad) cubre en promedio {pct(rr['parte_que_cubren_las_visitas'].mean())} de lo que está en juego con 10 visitas.",
                      0, "Alta"))
    return {"K": K, "pais": pais, "riesgos": ordenar(R), "alertas": ordenar(A), "estrategias": ordenar(E),
            "acciones": tabla_acciones(tp), "por_ejecutivo": porej, "lista": lista_ejecutable(B, tp)}


# ------------------------------------------------------------------ OPERACIÓN
QUE_HACER = {"Surtir primero": "Surtir ya", "Frenar el siguiente envío": "Avisar que no manden más",
             "Por confirmar en tienda": "Buscar en bodega / confirmar inventario", "Surtir y ver si la venta sube": "Surtir y ver si sube",
             "Esperar: apenas llega": "Esperar: producto nuevo"}


def operacion(B: Base, ej: str) -> dict:
    ti = B.ti[B.ti["ejecutivo"] == ej]
    ruta = ti[ti["en_ruta_de_la_semana"] == "Sí"].sort_values("orden_ruta")
    r = B.h["RutasEjecutivo"].set_index("ejecutivo").loc[ej] if ej in set(B.h["RutasEjecutivo"]["ejecutivo"]) else None
    tp = B.tp[B.tp["tienda_id"].isin(ti.index)]
    av = B.aviso[B.aviso["tienda_id"].isin(ti.index) & (B.aviso["es_aviso"] == 1)]
    na = B.na[B.na["tienda_id"].isin(ti.index)]
    K = kpis(B, tp, B.aviso[B.aviso["tienda_id"].isin(ti.index)])
    paradas = []
    for orden, (tid, t) in enumerate(ruta.iterrows(), start=1):
        g = tp[(tp["tienda_id"] == tid) & tp["accion"].isin(list(QUE_HACER)[:4])].copy()
        g["_o"] = g["accion"].map({a: i for i, a in enumerate(ACCIONES_ORDEN)})
        g = g.sort_values(["_o", "gsv_venta_perdida_semana", "gsv_excedente"], ascending=[True, False, False])
        tareas = [{"producto": x.producto, "que": QUE_HACER[x.accion],
                   "detalle": (f"vende {x.venta_semana_pzas:.1f}/sem, tiene {x.inventario_pzas:.0f}"
                               + (f" · mandar {x.siguiente_envio_plan_pzas:.0f} pzs" if x.siguiente_envio_plan_pzas and x.siguiente_envio_plan_pzas > 0 else "")),
                   "valor": x.gsv_venta_perdida_semana if x.accion.startswith("Surtir") else x.gsv_excedente} for x in g.itertuples()]
        for x in av[av["tienda_id"] == tid].itertuples():
            tareas.append({"producto": x.producto, "que": "Revisar: puede pararse", "detalle": f"probabilidad {pct(x.probabilidad_de_detenerse)}", "valor": x.gsv_riesgo})
        for x in na[na["tienda_id"] == tid].itertuples():
            tareas.append({"producto": x.producto, "que": "Buscar en bodega (no llega al anaquel)", "detalle": f"{x.nivel.lower()} · tiene {x.inventario_pzas:.0f}", "valor": x.gsv_venta_perdida})
        paradas.append({"orden": orden, "tienda_id": tid, "tienda": t["nombre"], "cadena": t["cadena"], "clase": t["clase_de_tienda"],
                        "no_puede_fallar": t["no_puede_fallar"] == "Sí", "calificacion": t["calificacion"], "punto_debil": t["punto_debil"],
                        "tareas": tareas})
    R, A, E = [], [], []
    faltA = [p for p in paradas if p["no_puede_fallar"] and any(x["que"] == "Surtir ya" for x in p["tareas"])]
    if faltA:
        R.append(item("rojo", f"{len(faltA)} tiendas que no pueden fallar tienen producto por surtir",
                      "Hacerlas primero: " + ", ".join(p["tienda"] for p in faltA[:3]) + ".", 0, "Alta"))
    if len(av):
        A.append(item("ambar", f"{len(av)} productos con aviso de pararse en tus tiendas",
                      f"Valor {dinero(av['gsv_riesgo'].sum())}. Revisa exhibición y precio en la visita.", av["gsv_riesgo"].sum(), "Media: se cumplen 33 a 49 de cada 100"))
    if len(na):
        A.append(item("rojo", f"{len(na)} productos no llegan al anaquel", "El sistema dice que hay, pero no se vende: buscar en bodega.", na["gsv_venta_perdida"].sum(), "Alta en los casi seguros"))
    frenar = tp[tp["envio_por_frenar"] == 1]
    if len(frenar):
        A.append(item("ambar", f"{len(frenar)} envíos por frenar en tus tiendas",
                      f"{dinero(frenar['gsv_excedente'].sum())} de producto de más. Avisar a la cadena que no manden más.", frenar["gsv_excedente"].sum(), "Alta"))
    fuera = ti[(ti["en_ruta_de_la_semana"] == "No")].sort_values("piezas_en_juego", ascending=False).head(3)
    if len(fuera):
        E.append(item("verde", "Tiendas fuera de la ruta con más en juego",
                      "Si sobra tiempo o se cancela una visita: " + ", ".join(f"{t.nombre} ({t.piezas_en_juego:.0f} pzs)" for t in fuera.itertuples()) + ".", 0, "Alta"))
    cand = B.ti[(B.ti["ejecutivo_cercano"] == ej) & (B.ti["candidata_a_promotor"] != "No")]
    if len(cand):
        E.append(item("verde", f"{len(cand)} tiendas sin promotor quedan cerca de tu ruta",
                      ", ".join(f"{t.nombre} ({t.km_a_ruta:.1f} km)" for t in cand.head(3).itertuples()) + ".", 0, "Alta: distancia real"))
    return {"K": K, "ruta": r, "paradas": paradas, "riesgos": ordenar(R), "alertas": ordenar(A), "estrategias": ordenar(E),
            "tiendas": len(ti)}


# ------------------------------------------------------------------ CPFR
def cpfr(B: Base, cadena=None) -> dict:
    tp = B.filtro(B.tp, cadena=cadena)
    av = B.filtro(B.aviso, cadena=cadena)
    na = B.filtro(B.na, cadena=cadena)
    K = kpis(B, tp, av)
    R, A, E = [], [], []
    ts = B.h["TiendaSemana"].merge(B.ti[["cadena"]], left_on="tienda_id", right_index=True)
    ts = ts[ts["cadena"] == cadena] if cadena else ts
    s = ts.groupby("semana")[["sell_in_gsv", "sell_out_gsv"]].sum()
    s["ratio"] = s["sell_in_gsv"] / s["sell_out_gsv"]
    ult = s["ratio"].iloc[-1] if len(s) else np.nan
    if pd.notna(ult):
        nivel = "rojo" if ult > 1.15 or ult < 0.85 else ("ambar" if abs(ult - 1) > 0.05 else "verde")
        R.append(item(nivel, f"Vienen {ult:.2f} pesos en camino por cada peso vendido",
                      ("Se está acumulando inventario." if ult > 1.05 else "Se va a quedar corto." if ult < 0.95 else "Lo que llega está alineado con lo que se vende.")
                      + " Tendencia: " + " → ".join(f"S{int(i)} {v:.2f}" for i, v in s["ratio"].items()) + ".",
                      abs(ult - 1) * s["sell_out_gsv"].iloc[-1] * 13, "Alta: sell in vs. sell out de la base"))
    ex = tp.groupby("producto")["gsv_excedente"].sum().sort_values(ascending=False)
    if ex.sum() > 0:
        n_ex = int((ex > 0).sum())
        tit = (f"{dinero(K['excedente'])} de excedente; 5 productos tienen {pct(ex.head(5).sum() / ex.sum())}" if n_ex > 5
               else f"{dinero(K['excedente'])} de excedente en {n_ex} producto{'s' if n_ex != 1 else ''}")
        R.append(item("rojo", tit,
                      "Los que más: " + ", ".join(f"{p} ({dinero(v)})" for p, v in ex.head(3).items()) + ".", K["excedente"], "Alta",
                      f"Si se sigue mandando igual, en 13 semanas se envían {dinero(K['igual_env'])} (con el plan, {dinero(K['plan_env'])})."))
    ll = B.h["LlegadaEnCamino"]
    ll = ll[ll["cadena"] == cadena] if cadena else ll
    if len(ll):
        peor = ll.sort_values("parte_que_llego").iloc[0]
        if peor["parte_que_llego"] < 0.85:
            R.append(item("ambar", f"A {peor['cadena']} solo le llegó {pct(peor['parte_que_llego'])} de lo que venía en camino",
                          f"Semanas {peor['semanas']}: {num(peor['en_camino_pzas'])} pzs en camino, llegaron {num(peor['llego_pzas'])}. Confirmar con la cadena si hay entregas atoradas en su CEDIS.",
                          0, "Media: depende de cómo reporta la cadena"))
    ag = B.h["AgotadosQueSiguen"]
    ag = ag[ag["cadena"] == cadena] if cadena else ag
    for c, g in ag.groupby("cadena"):
        r = g.iloc[-1]
        if r["parte_que_sigue_agotada"] < 0.6:
            continue
        antes = f" (antes {pct(g.iloc[-2]['parte_que_sigue_agotada'])})" if len(g) > 1 else ""
        A.append(item("rojo", f"{c}: {pct(r['parte_que_sigue_agotada'])} de sus agotados siguen agotados una semana después",
                      f"{int(r['agotados'])} agotados en semanas {r['semanas']}{antes}. El resurtido no está reaccionando: pedir a la cadena revisar el pedido automático.",
                      r["agotados"] * 1000, "Alta"))
    if len(na):
        A.append(item("ambar", f"{dinero(na['gsv_inventario_fantasma'].sum())} de inventario fantasma ({len(na)} casos)",
                      "En sistema, no en anaquel. Pedir a la cadena conteo físico en esas tiendas: el pedido automático no resurte mientras el sistema diga que hay.",
                      na["gsv_inventario_fantasma"].sum(), "Alta en los casi seguros"))
    cad = tp[tp["cuadrante"] == "Mucha venta, poco inventario"]
    if len(cad):
        A.append(item("rojo", f"{len(cad)} casos de mucha venta y poco inventario",
                      f"{dinero(cad['gsv_venta_semana'].sum())} de venta por semana en riesgo. Surtir esta semana.", cad["gsv_venta_semana"].sum() * 4, "Alta"))

    # Agenda de negociación por cadena
    agenda = []
    for c, g in tp.groupby("cadena"):
        exc = g.groupby("producto")["gsv_excedente"].sum().sort_values(ascending=False)
        fal = g.groupby("producto")["gsv_venta_perdida_semana"].sum().sort_values(ascending=False)
        n_c = B.na[B.na["cadena"] == c]
        agenda.append({"Cadena": c, "Excedente": g["gsv_excedente"].sum(),
                       "Negociar (excedente)": ", ".join(exc[exc > 0].head(2).index) or "—",
                       "Faltante / sem": g["gsv_venta_perdida_semana"].sum(),
                       "Surtir (faltante)": ", ".join(fal[fal > 0].head(2).index) or "—",
                       "Fantasma": n_c["gsv_inventario_fantasma"].sum(),
                       "Envío: plan vs. igual (13 sem)": g["gsv_plan_envio"].sum() - g["gsv_igual_envio"].sum()})
    agenda = pd.DataFrame(agenda).sort_values("Excedente", ascending=False)

    cat = tp.groupby("categoria")["gsv_excedente"].sum().sort_values(ascending=False)
    if cat.sum() > 0:
        E.append(item("ambar", f"Negociar primero {cat.index[0]} ({pct(cat.iloc[0] / cat.sum())} del excedente)",
                      "Si tiene caducidad, frenar y acordar devolución o promoción con la cadena antes que el resto.", cat.iloc[0], "Alta"))
    dif_env = K["igual_env"] - K["plan_env"]
    E.append(item("verde", "Proponer a la cadena el plan de envíos de 13 semanas",
                  f"Mandar {dinero(abs(dif_env))} {'menos' if dif_env >= 0 else 'más'} y bajar la venta perdida de {dinero(K['igual_vp'])} a {dinero(K['plan_vp'])}. "
                  "Es un argumento de negocio para ambos: el producto va a donde sí se vende.", abs(dif_env), "Media: proyección del modelo"))
    sin_prom = B.ti[(B.ti["candidata_a_promotor"] != "No")]
    E.append(item("verde", "Faltante en tiendas sin promotor: pedir apoyo de la cadena o sumar promotor",
                  f"{len(sin_prom)} tiendas candidatas a promotor; muchas tienen faltante y un promotor a 5 km o menos.", 0, "Alta"))
    return {"K": K, "riesgos": ordenar(R), "alertas": ordenar(A), "estrategias": ordenar(E), "agenda": agenda, "sellin": s}


# ------------------------------------------------------------------ simulador del plan
def simular_plan(B: Base, frenar_pct: float, surtir_pct: float, cadena=None, regional=None) -> dict:
    """Interpola entre 'seguir igual' y 'el plan' por renglón: los que el plan manda MENOS (frenar) y los que manda
    IGUAL O MÁS (surtir) se mueven por separado."""
    tp = B.filtro(B.tp, cadena=cadena, regional=regional)
    frena = tp["gsv_plan_envio"] < tp["gsv_igual_envio"]
    f = np.where(frena, frenar_pct / 100, surtir_pct / 100)
    out = {}
    for k in ["inventario_final", "venta_perdida", "envio"]:
        ig, pl = tp[f"gsv_igual_{k}"], tp[f"gsv_plan_{k}"]
        out[k] = {"igual": ig.sum(), "plan": pl.sum(), "sim": (ig + (pl - ig) * f).sum()}
    out["renglones_frenar"] = int(frena.sum())
    out["renglones_surtir"] = int((~frena & (tp["gsv_plan_envio"] > tp["gsv_igual_envio"])).sum())
    return out
