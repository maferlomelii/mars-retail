"""Mars · Retail Intelligence — del dato a la decisión.

Lee la MISMA base que el Power BI del equipo (Mars_PowerBI_modelo.xlsx, desde Google Drive) y la convierte en
riesgos, alertas, acciones y estrategias por área: Dirección, Regional, Operación y CPFR.
El Power BI muestra qué pasa; esta plataforma dice qué hacer.

Secretos: GOOGLE_SERVICE_ACCOUNT_JSON + DRIVE_FILE_ID (Excel en Drive), ANTHROPIC_API_KEY (chat y briefing).
"""
import io
import json
import os
import re
from datetime import datetime

import altair as alt
import pandas as pd
import streamlit as st
import streamlit_authenticator as stauth
import yaml
from yaml.loader import SafeLoader

import agente
import motor

HERE = os.path.dirname(os.path.abspath(__file__))
REVISAR_CADA = 60
with open(os.path.join(HERE, "marca.yaml"), encoding="utf-8") as _f:
    MARCA = yaml.load(_f, Loader=SafeLoader)
C = MARCA["colores"]
st.set_page_config(page_title=MARCA["titulo_app"], page_icon=MARCA.get("icono", "📊"), layout="wide")

st.markdown(f"""
<style>
[data-testid="stMain"] h1, [data-testid="stMain"] h2, [data-testid="stMain"] h3 {{ color: {C['oscuro']}; letter-spacing: -.01em; }}
[data-testid="stMain"] .block-container {{ padding-top: 2rem; max-width: 1380px; }}
.brand {{ font-family: 'Outfit', sans-serif; font-weight: 800; font-size: 2.1rem; color: #fff; line-height: 1; }}
.brand span {{ color: {C['amarillo']}; }}
.brand small {{ display:block; font-family: 'DM Sans', sans-serif; font-weight: 600; font-size: .72rem; letter-spacing: .14em;
text-transform: uppercase; color: {C['lila']}; margin-top: .45rem; }}
.kpi {{ background: {C['tarjeta']}; border: 1px solid {C['linea']}; border-radius: 18px; padding: 14px 18px; height: 100%; }}
.kpi .n {{ font-size: .74rem; font-weight: 700; letter-spacing: .1em; text-transform: uppercase; color: {C['gris']}; }}
.kpi .v {{ font-family: 'Outfit', sans-serif; font-size: 2rem; font-weight: 800; color: {C['oscuro']}; line-height: 1.15; }}
.kpi .m {{ font-size: .84rem; color: {C['gris']}; }}
.panel {{ background: {C['azul']}; color: #fff; border-radius: 22px; padding: 20px 24px; }}
.panel .t {{ font-size: .74rem; font-weight: 700; letter-spacing: .14em; text-transform: uppercase; color: {C['lila']}; }}
.panel .h {{ font-family: 'Outfit', sans-serif; font-size: 1.9rem; font-weight: 800; line-height: 1.12; margin: .3rem 0 .2rem; }}
.panel .h b {{ color: {C['amarillo']}; }}
.panel .x {{ color: {C['lila']}; font-size: .95rem; line-height: 1.5; }}
.panel .x b {{ color: #fff; }}
.brief {{ background: {C['oscuro']}; color: #fff; border-radius: 18px; padding: 16px 20px; font-size: 1rem; line-height: 1.6; }}
.brief b, .brief strong {{ color: {C['amarillo']}; }}
.brief .tag {{ display:inline-block; background: {C['amarillo']}; color: {C['oscuro']}; font-size: .7rem; font-weight: 800; letter-spacing: .08em;
padding: 2px 9px; border-radius: 99px; margin-bottom: 8px; }}
.card {{ background: {C['tarjeta']}; border: 1px solid {C['linea']}; border-left: 7px solid {C['gris']}; border-radius: 16px;
padding: 12px 16px; margin-bottom: 10px; }}
.card.rojo {{ border-left-color: {C['rojo']}; }} .card.ambar {{ border-left-color: {C['ambar']}; }} .card.verde {{ border-left-color: {C['verde']}; }}
.card .t {{ font-weight: 800; color: {C['oscuro']}; font-size: 1.02rem; }}
.card .x {{ color: #33365C; font-size: .93rem; margin-top: 2px; line-height: 1.45; }}
.card .s {{ color: {C['oscuro']}; font-size: .88rem; margin-top: 6px; background: #FFF8CC; border-radius: 8px; padding: 4px 8px; }}
.card .c {{ color: {C['gris']}; font-size: .78rem; margin-top: 6px; }}
.vivo {{ display:inline-block; background: {C['verde']}; color:#fff; font-size:.72rem; font-weight:700; padding: 2px 9px; border-radius: 99px;
margin-left: 8px; vertical-align: middle; }}
.chip {{ display:inline-block; background:{C['tarjeta']}; border:1px solid {C['linea']}; border-radius: 99px; padding: 4px 12px;
margin: 0 6px 6px 0; font-size:.88rem; color:{C['oscuro']}; }}
.sec {{ font-family: 'Outfit', sans-serif; font-size: 1.35rem; font-weight: 800; color: {C['oscuro']}; margin: 1.2rem 0 .5rem; }}
[data-testid="stSidebar"] [data-testid="stRadioOption"] {{ padding: .45rem .8rem; border-radius: 10px; margin-bottom: .2rem; }}
[data-testid="stSidebar"] [data-testid="stRadioOption"][data-selected="true"] {{ background: {C['amarillo']}; }}
[data-testid="stSidebar"] [data-testid="stRadioOption"][data-selected="true"] p {{ color: {C['oscuro']}; font-weight: 800; }}
[data-testid="stSidebar"] [data-testid="stRadioOption"] > div > div:first-child {{ display: none; }}
</style>
""", unsafe_allow_html=True)


# ---------------------------------------------------------------- Google Drive
def secreto(nombre, defecto=None):
    try:
        if nombre in st.secrets:
            return st.secrets[nombre]
    except Exception:  # noqa: BLE001
        pass
    return os.environ.get(nombre, defecto)


def creds_google():
    raw = secreto("GOOGLE_SERVICE_ACCOUNT_JSON")
    if raw:
        return json.loads(raw) if isinstance(raw, str) else dict(raw)
    return None


def id_de_drive(valor):
    if not valor:
        return None
    m = re.search(r"/d/([A-Za-z0-9_-]{20,})", str(valor)) or re.search(r"id=([A-Za-z0-9_-]{20,})", str(valor))
    return m.group(1) if m else str(valor).strip()


FILE_ID = id_de_drive(secreto("DRIVE_FILE_ID"))
EXCEL_LOCAL = secreto("EXCEL_LOCAL")
MODO = "drive" if (creds_google() and FILE_ID) else ("local" if EXCEL_LOCAL and os.path.exists(EXCEL_LOCAL) else "sin_datos")
API = "https://www.googleapis.com/drive/v3/files/"


@st.cache_resource(show_spinner=False)
def sesion_drive():
    from google.auth.transport.requests import AuthorizedSession
    from google.oauth2.service_account import Credentials
    return AuthorizedSession(Credentials.from_service_account_info(creds_google(), scopes=["https://www.googleapis.com/auth/drive.readonly"]))


@st.cache_data(ttl=REVISAR_CADA, show_spinner=False)
def info_drive(file_id):
    r = sesion_drive().get(API + file_id, params={"fields": "name,modifiedTime", "supportsAllDrives": "true"}, timeout=30)
    if r.status_code == 404:
        raise RuntimeError("Drive no encuentra el archivo: revisa DRIVE_FILE_ID y que esté compartido con la cuenta de servicio.")
    r.raise_for_status()
    return r.json()


@st.cache_resource(max_entries=2, show_spinner="Leyendo la base del Power BI desde Google Drive…")
def base_drive(file_id, modificado):
    r = sesion_drive().get(API + file_id, params={"alt": "media", "supportsAllDrives": "true"}, timeout=300)
    r.raise_for_status()
    if r.content[:2] != b"PK":
        raise RuntimeError("El archivo de Drive no es un Excel (.xlsx). Súbelo sin convertirlo a Hojas de cálculo de Google.")
    B = motor.Base(r.content)
    return B, agente.Datos(B)


@st.cache_resource(max_entries=1, show_spinner="Leyendo el Excel…")
def base_bytes(_contenido, clave):
    B = motor.Base(_contenido)
    return B, agente.Datos(B)


# ---------------------------------------------------------------- login
def to_plain(o):
    if hasattr(o, "items"):
        return {k: to_plain(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [to_plain(v) for v in o]
    return o


def config_login():
    try:
        if "credentials" in st.secrets and "auth_cookie" in st.secrets:
            return {"credentials": to_plain(st.secrets["credentials"]), "cookie": to_plain(st.secrets["auth_cookie"])}, False
    except Exception:  # noqa: BLE001
        pass
    p = os.path.join(HERE, "config.yaml")
    if not os.path.exists(p):
        p = os.path.join(HERE, "config.example.yaml")
    with open(p, encoding="utf-8") as f:
        return yaml.load(f, Loader=SafeLoader), True


cfg_login, es_demo = config_login()
auth = stauth.Authenticate(cfg_login["credentials"], cfg_login["cookie"]["name"], cfg_login["cookie"]["key"], cfg_login["cookie"]["expiry_days"])
if st.session_state.get("authentication_status") is not True:
    st.markdown(f"<style>.stApp {{ background: {C['azul']}; }} [data-testid='stHeader'] {{ background: transparent; }}"
                f"[data-testid='stForm'] {{ background: #fff !important; border-radius: 18px !important; border: none !important;"
                f" padding: 1.4rem 1.6rem !important; box-shadow: 0 12px 40px rgba(0,0,40,.35); }}</style>", unsafe_allow_html=True)
_, col_login, _ = st.columns([1, 1.4, 1])
with col_login:
    slot = st.empty()
    if st.session_state.get("authentication_status") is not True:
        slot.markdown("<div style='text-align:center;margin:3rem 0 1.5rem'><div class='brand' style='font-size:3.4rem'>MARS<span>.</span>"
                      "<small>Retail Intelligence · del dato a la decisión</small></div></div>", unsafe_allow_html=True)
    auth.login(location="main", fields={"Form name": "Iniciar sesión", "Username": "Usuario", "Password": "Contraseña", "Login": "Entrar"})
if st.session_state.get("authentication_status") is False:
    with col_login:
        st.error("Usuario o contraseña incorrectos.")
    st.stop()
if st.session_state.get("authentication_status") is None:
    if es_demo:
        with col_login:
            st.markdown("<p style='color:#fff;text-align:center'>Demo: usuario <b>demo</b> · contraseña <b>demo1234</b></p>", unsafe_allow_html=True)
    st.stop()
slot.empty()

# ---------------------------------------------------------------- barra lateral
PAGINAS = ["🏢 Dirección", "🗺️ Regional", "🚚 Operación", "🤝 CPFR", "🎛️ Simulador del plan", "🤖 Pregúntale a la base"]
QUIEN = {"🏢 Dirección": "Management", "🗺️ Regional": "Middle management", "🚚 Operación": "Operations", "🤝 CPFR": "Cadenas",
         "🎛️ Simulador del plan": "Todos", "🤖 Pregúntale a la base": "Todos"}
with st.sidebar:
    st.markdown("<div class='brand'>MARS<span>.</span><small>Retail Intelligence</small></div>", unsafe_allow_html=True)
    st.write("")
    pagina = st.radio("Sección", PAGINAS, key="pagina", label_visibility="collapsed", format_func=lambda p: f"{p}  ·  {QUIEN[p]}")
    st.divider()
    st.caption("El Power BI muestra **qué pasa**. Aquí: **qué hacer**, con la misma base.")
    if st.button("🔄 Actualizar ahora", width="stretch"):
        info_drive.clear()
        st.rerun()
    with st.expander("Probar con otro Excel"):
        subido = st.file_uploader("Excel con el formato del Power BI", type=["xlsx"], label_visibility="collapsed")
        st.caption("Solo para esta sesión.")
    st.caption(f"👤 {st.session_state.get('name', '')}")
    auth.logout("Cerrar sesión", "sidebar")

# ---------------------------------------------------------------- datos
try:
    if subido is not None:
        B, D = base_bytes(subido.getvalue(), f"{subido.name}-{subido.size}")
        origen, actualizado, version = f"Excel subido «{subido.name}»", None, f"{subido.name}-{subido.size}"
    elif MODO == "drive":
        meta = info_drive(FILE_ID)
        B, D = base_drive(FILE_ID, meta["modifiedTime"])
        origen = f"Google Drive «{meta['name']}»"
        actualizado = pd.Timestamp(meta["modifiedTime"]).tz_convert("America/Mexico_City")
        version = meta["modifiedTime"]
        st.session_state["modificado"] = version
    elif MODO == "local":
        B, D = base_bytes(open(EXCEL_LOCAL, "rb").read(), EXCEL_LOCAL)
        origen, actualizado, version = f"archivo local «{os.path.basename(EXCEL_LOCAL)}»", None, EXCEL_LOCAL
    else:
        st.warning("No hay base conectada. Agrega DRIVE_FILE_ID y GOOGLE_SERVICE_ACCOUNT_JSON en los Secrets, "
                   "o sube el Excel del Power BI en la barra lateral (Probar con otro Excel).")
        st.stop()
except Exception as e:  # noqa: BLE001
    st.error(f"No pude leer la base. {type(e).__name__}: {str(e)[:300]}")
    st.stop()


# ---------------------------------------------------------------- piezas visuales
def negritas(t):
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)


def kpis(lista):
    cols = st.columns(len(lista))
    for (n, v, m), col in zip(lista, cols):
        col.markdown(f"<div class='kpi'><div class='n'>{n}</div><div class='v'>{v}</div><div class='m'>{m}</div></div>", unsafe_allow_html=True)


def tarjetas(items, vacio="Nada que reportar."):
    if not items:
        st.caption(vacio)
    icono = {"rojo": "🔴", "ambar": "🟠", "verde": "🟢"}
    for x in items:
        si = f"<div class='s'>⏭️ <b>Si no se actúa:</b> {x['si_no']}</div>" if x.get("si_no") else ""
        cf = f"<div class='c'>Confianza: {x['confianza']}</div>" if x.get("confianza") else ""
        st.markdown(f"<div class='card {x['nivel']}'><div class='t'>{icono[x['nivel']]} {x['titulo']}</div>"
                    f"<div class='x'>{x['texto']}</div>{si}{cf}</div>", unsafe_allow_html=True)


def seccion(t):
    st.markdown(f"<div class='sec'>{t}</div>", unsafe_allow_html=True)


def a_excel(hojas: dict) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        for n, df in hojas.items():
            df.to_excel(w, sheet_name=n[:31], index=False)
    return buf.getvalue()


@st.cache_resource(show_spinner=False)
def cliente_claude(llave):
    import anthropic
    return anthropic.Anthropic(api_key=llave)


def llave_claude():
    k = secreto("ANTHROPIC_API_KEY")
    return re.sub(r"\s+", "", str(k)) if k else None


def bloque_briefing(area, d, filtro_txt):
    """Botón que genera el briefing con IA. Se guarda por área + filtro + versión del Excel: no se paga dos veces."""
    clave = f"brief|{area}|{filtro_txt}|{version}"
    guardado = st.session_state.get(clave)
    c1, c2 = st.columns([1, 4])
    if c1.button("📝 Generar briefing", key=f"btn_{clave}", type="primary", disabled=guardado is not None):
        llave = llave_claude()
        if not llave:
            st.info("Para el briefing falta ANTHROPIC_API_KEY en los Secrets.")
            return
        with st.spinner("Redactando con los datos de esta área…"):
            try:
                hechos = agente.hechos_briefing(area, d, filtro_txt)
                st.session_state[clave] = (agente.briefing(cliente_claude(llave), area, hechos), hechos)
                guardado = st.session_state[clave]
            except Exception as e:  # noqa: BLE001
                c2.error(f"No pude generar el briefing ({type(e).__name__}).")
                return
    if guardado:
        texto, hechos = guardado
        st.markdown(f"<div class='brief'><span class='tag'>REDACTADO CON IA A PARTIR DE ESTOS DATOS</span><br>{negritas(texto)}</div>",
                    unsafe_allow_html=True)
        with st.expander("Ver los datos que se usaron"):
            st.json(hechos)
    else:
        c2.caption("Resumen de 5 líneas para esta área, escrito por IA solo con los datos de abajo.")


def riesgos_alertas(d):
    c1, c2 = st.columns(2)
    with c1:
        seccion("🚨 Riesgos clave")
        tarjetas(d["riesgos"][:5])
    with c2:
        seccion("🔔 Alertas")
        tarjetas(d["alertas"][:5])


def estrategias(d):
    seccion("🎯 Estrategias")
    cols = st.columns(min(3, max(1, len(d["estrategias"]))))
    for i, x in enumerate(d["estrategias"][:3]):
        with cols[i % len(cols)]:
            tarjetas([x])


def tabla_acciones(df):
    v = df.copy()
    v["Valor"] = v.apply(lambda r: (motor.dinero(r["Valor"]) + ("/sem" if r["Acción"] == "Surtir primero" else "")) if pd.notna(r["Valor"]) else "—", axis=1)
    st.dataframe(v, hide_index=True, width="stretch")
    st.caption("Valor: venta perdida por semana (surtir) o producto de más (frenar, confirmar). Todo en GSV.")


# ---------------------------------------------------------------- páginas
def pagina_direccion():
    cad = st.selectbox("Cadena", ["Todas"] + B.cadenas, key="cad_dir")
    c = None if cad == "Todas" else cad
    d = motor.direccion(B, c)
    K = d["K"]
    dec = d["decisiones"].iloc[0]
    st.markdown(f"<div class='panel'><div class='t'>La decisión de este periodo · {cad}</div>"
                f"<div class='h'>{dec['Decisión'].split('(')[0].strip()}</div>"
                f"<div class='x'>{dec['Impacto']} contra seguir mandando igual. Responsable: <b>{dec['Responsable']}</b>.</div></div>",
                unsafe_allow_html=True)
    st.write("")
    kpis([("Parado hoy", motor.dinero(K["parado"]), f"{motor.pct(K['parte_parada'])} del valor · meta {motor.pct(B.meta_parado)}"),
          ("Se pierde cada semana", motor.dinero(K["venta_perdida"]), f"{motor.pct(K['parte_perdida'], 1)} de la venta · {motor.num(K['tiendas_faltante'])} tiendas"),
          ("Por pararse", motor.dinero(K["por_pararse"]), "producto que hoy se vende"),
          ("Disponibilidad", motor.pct(K["disponible"], 1), f"meta {motor.pct(B.meta_disp)}")])
    st.write("")
    bloque_briefing("Dirección", d, cad)
    riesgos_alertas(d)
    seccion("✅ Decisiones del periodo")
    cols = st.columns(len(d["decisiones"]))
    for i, (r, col) in enumerate(zip(d["decisiones"].to_dict("records"), cols), start=1):
        col.markdown(f"<div class='kpi' style='border-top:6px solid {C['amarillo']}'><div class='n'>Decisión {i}</div>"
                     f"<div style='font-weight:800;font-size:1.12rem;color:{C['oscuro']};margin:4px 0 8px'>{r['Decisión']}</div>"
                     f"<div style='font-weight:700;color:{C['azul']};margin-bottom:8px'>{r['Impacto']}</div>"
                     f"<div class='m'><b>Dónde:</b> {r['Dónde se concentra']}</div>"
                     f"<div class='m' style='margin-top:6px'><b>Quién:</b> {r['Responsable']}</div>"
                     f"<div class='m' style='margin-top:6px'>➜ Lista completa en <b>{r['Detalle en']}</b></div></div>", unsafe_allow_html=True)
    st.write("")
    estrategias(d)
    st.download_button("⬇️ Descargar decisiones (Excel)", a_excel({"Decisiones": d["decisiones"]}), f"Mars_Direccion_{cad}.xlsx")


def pagina_regional():
    reg = st.selectbox("Regional", ["Todas"] + B.regionales, key="reg_reg")
    r = None if reg == "Todas" else reg
    d = motor.regional(B, r)
    K = d["K"]
    acc = d["acciones"].set_index("Acción")
    st.markdown(f"<div class='panel'><div class='t'>Regional {reg} · {K['tiendas']:,} tiendas</div>"
                f"<div class='h'>Surtir <b>{acc.loc['Surtir primero', 'Productos']:,} productos</b> y frenar <b>{acc.loc['Frenar el siguiente envío', 'Productos']:,} envíos</b></div>"
                f"<div class='x'>{motor.dinero(K['parado'])} parados ({motor.pct(K['parte_parada'])} de su valor; país {motor.pct(d['pais']['parte_parada'])}) · "
                f"{motor.dinero(K['venta_perdida'])} se pierden cada semana.</div></div>", unsafe_allow_html=True)
    st.write("")
    bloque_briefing("Regional", d, reg)
    riesgos_alertas(d)
    seccion("✅ Qué hacer esta semana")
    tabla_acciones(d["acciones"])
    st.markdown("**Por ejecutivo** (de más a menos trabajo en pesos)")
    pe = d["por_ejecutivo"].rename(columns={"ejecutivo": "Ejecutivo", "surtir": "Surtir primero", "frenar": "Frenar envío",
                                            "confirmar": "Confirmar en tienda", "venta_perdida": "Venta perdida/sem", "parado": "Dinero parado",
                                            "visitas": "Visitas", "parte_que_cubren_las_visitas": "Cubren sus visitas"})
    st.dataframe(pe.drop(columns="valor"), hide_index=True, width="stretch", column_config={
        "Venta perdida/sem": st.column_config.NumberColumn(format="$%,.0f"), "Dinero parado": st.column_config.NumberColumn(format="$%,.0f"),
        "Cubren sus visitas": st.column_config.ProgressColumn(min_value=0, max_value=1, format="percent")})
    seccion("📋 Lista para ejecutar: tienda por tienda")
    L = d["lista"]
    a, b, c = st.columns([1.6, 1.2, 1])
    acciones_sel = a.multiselect("Acción", motor.ACCIONES_ORDEN[:4], default=["Surtir primero", "Frenar el siguiente envío"], key="lst_acc")
    cad_sel = b.selectbox("Cadena", ["Todas"] + B.cadenas, key="lst_cad")
    solo_a = c.toggle("Solo tiendas que no pueden fallar (A)", key="lst_a")
    if acciones_sel:
        L = L[L["Acción"].isin(acciones_sel)]
    if cad_sel != "Todas":
        L = L[L["Cadena"] == cad_sel]
    if solo_a:
        L = L[L["Clase"] == "A"]
    st.write(f"**{len(L):,} renglones** en {L['Tienda'].nunique():,} tiendas · de lo que más vale a lo que menos")
    st.dataframe(L.drop(columns="_valor").head(500), hide_index=True, width="stretch", height=420, column_config={
        "Venta perdida/sem": st.column_config.NumberColumn(format="$%,.0f"), "Producto de más": st.column_config.NumberColumn(format="$%,.0f")})
    estrategias(d)
    st.download_button("⬇️ Descargar plan regional (Excel)",
                       a_excel({"Lista para ejecutar": L.drop(columns="_valor"), "Por ejecutivo": pe, "Resumen": d["acciones"]}), f"Mars_Regional_{reg}.xlsx")


def pagina_operacion():
    ej = st.selectbox("Ejecutivo", B.ejecutivos, key="ej_op", index=B.ejecutivos.index("Ejecutivo 14") if "Ejecutivo 14" in B.ejecutivos else 0)
    d = motor.operacion(B, ej)
    r = d["ruta"]
    tareas = sum(len(p["tareas"]) for p in d["paradas"])
    ruta_txt = (f"<b>{int(r['visitas'])} visitas</b> en <b>{r['km_en_orden']:.0f} km</b> · cubren {motor.pct(r['parte_que_cubren_las_visitas'])} de lo que está en juego"
                if r is not None else "Sin ruta esta semana")
    st.markdown(f"<div class='panel'><div class='t'>Plan de la semana · {ej} · {d['tiendas']} tiendas a cargo</div>"
                f"<div class='h'>{tareas} tareas en {len(d['paradas'])} paradas</div><div class='x'>{ruta_txt}</div></div>", unsafe_allow_html=True)
    st.write("")
    bloque_briefing("Operación", d, ej)
    riesgos_alertas(d)
    seccion("✅ Ruta: qué hacer en cada parada")
    filas = []
    for p in d["paradas"]:
        marca = " · ⭐ no puede fallar" if p["no_puede_fallar"] else ""
        with st.expander(f"{p['orden']:02d} · {p['tienda']} ({p['cadena']}){marca} — {len(p['tareas'])} tareas", expanded=p["orden"] <= 2):
            if p["tareas"]:
                t = pd.DataFrame(p["tareas"]).rename(columns={"producto": "Producto", "que": "Qué hacer", "detalle": "Detalle", "valor": "Valor (GSV)"})
                t["Valor (GSV)"] = t["Valor (GSV)"].map(lambda v: motor.dinero(v) if v and v >= 1 else "—")
                st.dataframe(t, hide_index=True, width="stretch")
            else:
                st.caption("Nada urgente: lo que se vende tiene pieza.")
            st.caption(f"Calificación {p['calificacion']:.0f}/100 · punto débil: {p['punto_debil']}" if pd.notna(p["calificacion"]) else "Sin calificación")
        for x in p["tareas"]:
            filas.append({"Parada": p["orden"], "Tienda": p["tienda"], "Cadena": p["cadena"], "Producto": x["producto"], "Qué hacer": x["que"],
                          "Detalle": x["detalle"], "Valor GSV": round(x["valor"] or 0)})
    estrategias(d)
    st.download_button("⬇️ Descargar plan de ruta (Excel)", a_excel({"Ruta": pd.DataFrame(filas)}), f"Mars_Ruta_{ej}.xlsx")


def pagina_cpfr():
    cad = st.selectbox("Cadena", ["Todas"] + B.cadenas, key="cad_cpfr")
    c = None if cad == "Todas" else cad
    d = motor.cpfr(B, c)
    K = d["K"]
    st.markdown(f"<div class='panel'><div class='t'>CPFR · {cad}</div>"
                f"<div class='h'><b>{motor.dinero(K['excedente'])}</b> de excedente y <b>{motor.dinero(K['venta_perdida'])}</b> de faltante por semana</div>"
                f"<div class='x'>Excedente: se negocia con la cadena. Faltante: se surte esta semana. Fantasma: se pide conteo físico.</div></div>",
                unsafe_allow_html=True)
    st.write("")
    bloque_briefing("CPFR", d, cad)
    riesgos_alertas(d)
    seccion("✅ Agenda de negociación por cadena")
    ag = d["agenda"].copy()
    for col in ["Excedente", "Faltante / sem", "Fantasma"]:
        ag[col] = ag[col].map(lambda v: motor.dinero(v) if v and v >= 1 else "—")
    ag["Envío: plan vs. igual (13 sem)"] = d["agenda"]["Envío: plan vs. igual (13 sem)"].map(
        lambda v: ("mandar " + motor.dinero(abs(v)) + (" menos" if v < 0 else " más")) if abs(v) >= 1 else "igual")
    st.dataframe(ag, hide_index=True, width="stretch")
    st.caption("Negociar: los 2 productos con más excedente. Surtir: los 2 con más venta perdida. Todo en GSV.")
    estrategias(d)
    st.download_button("⬇️ Descargar agenda CPFR (Excel)", a_excel({"Agenda": d["agenda"]}), f"Mars_CPFR_{cad}.xlsx")


ESCENARIOS = {"Seguir igual": (0, 0), "Solo frenar envíos": (100, 0), "Solo surtir": (0, 100), "Plan a medias": (50, 50), "Plan completo": (100, 100)}


def pagina_simulador():
    st.caption("El modelo del equipo proyecta 13 semanas de dos formas: seguir mandando igual o el plan (mandar a cada tienda solo lo "
               "que vende). Aquí puedes ver qué pasa si el plan solo se cumple en parte.")

    def poner():
        f, s = ESCENARIOS[st.session_state["sim_esc"]]
        st.session_state["sim_f"], st.session_state["sim_s"] = f, s
    st.session_state.setdefault("sim_f", 100)
    st.session_state.setdefault("sim_s", 100)
    a, b, c = st.columns([1.2, 1, 1])
    a.radio("Escenario rápido", list(ESCENARIOS), index=4, key="sim_esc", on_change=poner, horizontal=False)
    b.slider("Se cumplen los frenos de envío (%)", 0, 100, step=10, key="sim_f",
             help="Tiendas donde el plan manda MENOS de lo de siempre (producto de más).")
    b.slider("Se cumplen los surtidos (%)", 0, 100, step=10, key="sim_s",
             help="Tiendas donde el plan manda IGUAL O MÁS (les falta producto).")
    cad = c.selectbox("Cadena", ["Todas"] + B.cadenas, key="sim_cad")
    reg = c.selectbox("Regional", ["Todas"] + B.regionales, key="sim_reg")
    s = motor.simular_plan(B, st.session_state["sim_f"], st.session_state["sim_s"], None if cad == "Todas" else cad, None if reg == "Todas" else reg)
    nombres = {"inventario_final": "Inventario al cierre", "venta_perdida": "Venta perdida", "envio": "Producto enviado"}
    cols = st.columns(3)
    for (k, n), col in zip(nombres.items(), cols):
        v = s[k]
        ahorro = v["igual"] - v["sim"]
        col.markdown(f"<div class='kpi'><div class='n'>{n} · 13 semanas</div><div class='v'>{motor.dinero(v['sim'])}</div>"
                     f"<div class='m'>Seguir igual {motor.dinero(v['igual'])} · plan completo {motor.dinero(v['plan'])}<br>"
                     f"<b style='color:{C['verde'] if ahorro >= 0 else C['rojo']}'>{'−' if ahorro >= 0 else '+'}{motor.dinero(abs(ahorro))} vs. seguir igual</b></div></div>",
                     unsafe_allow_html=True)
    filas = [{"Indicador": nombres[k], "Escenario": e, "Millones": s[k][x] / 1e6}
             for k in nombres for e, x in [("Seguir igual", "igual"), ("Este escenario", "sim"), ("Plan completo", "plan")]]
    g = alt.Chart(pd.DataFrame(filas)).mark_bar(cornerRadiusTopLeft=6, cornerRadiusTopRight=6).encode(
        x=alt.X("Indicador:N", title=None, axis=alt.Axis(labelAngle=0)),
        xOffset=alt.XOffset("Escenario:N", sort=["Seguir igual", "Este escenario", "Plan completo"]),
        y=alt.Y("Millones:Q", title="Millones de pesos (GSV)"),
        color=alt.Color("Escenario:N", scale=alt.Scale(domain=["Seguir igual", "Este escenario", "Plan completo"],
                                                       range=[C["lila"], C["amarillo"], C["azul"]]), legend=alt.Legend(orient="top", title=None)),
        tooltip=["Indicador", "Escenario", alt.Tooltip("Millones:Q", format=",.1f")])
    st.altair_chart(g.properties(height=320), width="stretch")
    st.caption(f"Supuesto: en cada tienda-producto, el resultado se mueve de 'seguir igual' hacia 'el plan' en la proporción elegida "
               f"({s['renglones_frenar']:,} renglones con freno y {s['renglones_surtir']:,} con surtido). Es una estimación con la proyección del equipo.")


SUGERENCIAS = ["¿Qué tiene que hacer el Ejecutivo 14 esta semana?", "¿Cuáles son los riesgos de Walmart?",
               "¿Qué regional tiene más dinero parado?", "¿Cómo va el 3PK Piccolo?",
               "¿Qué pasa si solo se cumple la mitad del plan?", "Resume la situación de Bodega Aurrerá Bolivar"]


def pagina_chat():
    llave = llave_claude()
    if not llave:
        st.info("Para el chat falta ANTHROPIC_API_KEY en los Secrets.")
        return
    st.caption("Pregunta en español. Los números salen de la misma base del Power BI (no los inventa la IA).")
    chat = st.session_state.setdefault("chat", [])
    elegida = None
    if not chat:
        st.write("**Prueba con:**")
        cols = st.columns(3)
        for i, q in enumerate(SUGERENCIAS):
            if cols[i % 3].button(q, key=f"sug_{i}", width="stretch"):
                elegida = q
    for m in chat:
        with st.chat_message(m["role"], avatar="🧑" if m["role"] == "user" else "🍫"):
            st.markdown(m["content"])
            if m.get("herr"):
                st.caption("🔎 Consulté: " + " · ".join(m["herr"]))
    pregunta = st.chat_input("Ej. ¿qué tiendas de Soriana tienen más producto parado?") or elegida
    if pregunta:
        with st.chat_message("user", avatar="🧑"):
            st.markdown(pregunta)
        with st.chat_message("assistant", avatar="🍫"):
            with st.spinner("Consultando la base…"):
                try:
                    texto, herr = agente.responder(cliente_claude(llave), D, [{"role": m["role"], "content": m["content"]} for m in chat], pregunta)
                except Exception as e:  # noqa: BLE001
                    msg = str(e).lower()
                    texto = ("Se acabaron los créditos de la API de Claude." if "credit" in msg or "billing" in msg else
                             "La llave ANTHROPIC_API_KEY no es válida." if "auth" in msg or "401" in msg else
                             "Muchas preguntas a la vez; intenta en unos segundos." if "rate" in msg or "429" in msg or "overloaded" in msg else
                             f"No pude responder ({type(e).__name__}).")
                    herr = []
            st.markdown(texto)
            if herr:
                st.caption("🔎 Consulté: " + " · ".join(herr))
        chat += [{"role": "user", "content": pregunta}, {"role": "assistant", "content": texto, "herr": herr}]
    if chat and st.button("🗑️ Borrar conversación"):
        st.session_state["chat"] = []
        st.rerun()


# ---------------------------------------------------------------- cuerpo
vivo = "<span class='vivo'>● EN VIVO</span>" if MODO == "drive" and subido is None else ""
st.markdown(f"<h1 style='margin-bottom:0'>{pagina.split(' ', 1)[1]}{vivo}</h1>", unsafe_allow_html=True)
cuando = f" · actualizada el {actualizado:%d/%m/%Y a las %H:%M}" if actualizado is not None else ""
st.caption(f"Misma base que el Power BI · {origen}{cuando} · Todo en GSV (lo que cobra Mars a la cadena)")
{"🏢 Dirección": pagina_direccion, "🗺️ Regional": pagina_regional, "🚚 Operación": pagina_operacion, "🤝 CPFR": pagina_cpfr,
 "🎛️ Simulador del plan": pagina_simulador, "🤖 Pregúntale a la base": pagina_chat}[pagina]()

if MODO == "drive" and subido is None:
    @st.fragment(run_every=REVISAR_CADA)
    def vigilar():
        try:
            info_drive.clear()
            nuevo = info_drive(FILE_ID)["modifiedTime"]
        except Exception:  # noqa: BLE001
            return
        if nuevo != st.session_state.get("modificado"):
            st.rerun(scope="app")
    vigilar()
