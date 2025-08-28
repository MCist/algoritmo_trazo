# routing.py
import logging
import math
from collections import defaultdict
from typing import Dict, Optional, List, Tuple

import numpy as np
import pandas as pd
from scipy.spatial import KDTree

from .geometry import round_xy, dist, deg_thresh
from .corrections import fix_inversions_by_ali, fix_procon_alicodigo, fix_subest_alicodigo
from .loaders import load_datasets
from .resolver_sql import resolver_desde_sql


Camino = List[int]
Polilinea = List[Tuple[float, float]]
def preparar_contexto(data_dir: str = ".") -> Dict:
    """
    Carga y SANEa datasets UNA sola vez:
      - Vanos: IdEstado==1 + imputación Ali + corrección de invertidos
      - Protecciones: corrige AliCodigo
      - Subestaciones: imputa AliCodigo
      - Grafo: estructuras + KDTree para navegación
      - Mapa AliCodigo -> OpCodigo (desde Excel) si existe
    Devuelve un dict 'ctx' con todo listo para reusar.
    """
    comercial, subest_df, vanos_df, prot_df, ali_validos, ali_codemap = load_datasets(data_dir)

    # saneos
    vanos_fix = vanos_df[vanos_df.IdEstado == 1].copy()
    vanos_fix = fix_inversions_by_ali(vanos_fix)
    prot_fix  = fix_procon_alicodigo(prot_df, vanos_fix, ali_validos)
    sub_fix   = fix_subest_alicodigo(subest_df, vanos_fix, dist_max_m=10.0)

    # grafo
    vlist, idx, ant_map, coord2van, kdt_all, nearest_van_any, kdt_dn, nearest_van_down = _build_graph(vanos_fix)

    ctx = {
        "data_dir": data_dir,
        "comercial": comercial,
        "subest": sub_fix,
        "vanos": vanos_fix,
        "prot": prot_fix,
        "ali_validos": ali_validos,
        "ali_codemap": ali_codemap,
        "graph": {
            "vlist": vlist, "idx": idx, "ant_map": ant_map, "coord2van": coord2van,
            "kdt_all": kdt_all, "nearest_van_any": nearest_van_any,
            "kdt_dn": kdt_dn, "nearest_van_down": nearest_van_down,
        }
    }
    return ctx

def _norm_sql_sec_code(sec: Optional[str]) -> Optional[str]:
    if sec is None:
        return None
    s = str(sec).strip().replace(" ", "")
    return s  # p.ej. "I100299"

def _nearest_sed(x: float, y: float, sed_df: pd.DataFrame, max_m: float = 15.0):
    """Devuelve (sed_code, x_sed, y_sed, ali, dist_m) o None si no hay SED <= max_m."""
    if sed_df.empty:
        return None
    dx = sed_df["SubX"].astype(float) - float(x)
    dy = sed_df["SubY"].astype(float) - float(y)
    dist2 = dx*dx + dy*dy
    i = dist2.idxmin()
    d_deg = math.sqrt(dist2.loc[i])
    if d_deg <= deg_thresh(max_m):              # umbral en metros
        r = sed_df.loc[i]
        sed_code = str(r["SubSubestacion"]).strip()
        x_sed, y_sed = float(r["SubX"]), float(r["SubY"])
        ali = int(r["AliCodigo"]) if pd.notna(r["AliCodigo"]) else None
        return sed_code, x_sed, y_sed, ali, d_deg * 111_320.0
    return None

def _norm_prot_code(tipo: str, pto_val) -> str:
    """I + entero (sin .0 ni ceros a la izquierda)."""
    try:
        n = int(float(str(pto_val)))
        return f"{tipo}{n}"
    except Exception:
        return f"{tipo}{str(pto_val).strip()}"

def _build_graph(vanos_df: pd.DataFrame):
    """Prepara estructuras para navegar el grafo de vanos MT."""
    v_act = vanos_df
    vlist = [{
        "vc": int(r.VanCodigo),
        "ant": None if pd.isna(r.VanCodigoAnt) else int(r.VanCodigoAnt),
        "x1": float(r.VanX1), "y1": float(r.VanY1),
        "x2": float(r.VanX2), "y2": float(r.VanY2),
        "ali": int(r.AliCodigo) if "AliCodigo" in v_act.columns and pd.notna(r.AliCodigo) else None
    } for _, r in v_act.iterrows()]

    idx = {v["vc"]: i for i, v in enumerate(vlist)}
    ant_map = {v["vc"]: v["ant"] for v in vlist if v["ant"]}

    coord2van = defaultdict(list)
    for v in vlist:
        coord2van[round_xy(v["x1"], v["y1"])].append(v["vc"])
        coord2van[round_xy(v["x2"], v["y2"])].append(v["vc"])

    # KDTree de TODOS los extremos (para usos genéricos ocasionales)
    pts_all, vans_all = [], []
    for v in vlist:
        pts_all += [(v["x1"], v["y1"]), (v["x2"], v["y2"])]
        vans_all += [v["vc"], v["vc"]]
    kdt_all = KDTree(pts_all) if len(pts_all) else None

    def nearest_van_any(x, y):
        j = kdt_all.query((x, y))[1]
        return vans_all[j]

    # KDTree específico de extremos aguas abajo (X2,Y2) → ideal para SED y fallbacks “hacia arriba”
    pts_dn = [(v["x2"], v["y2"]) for v in vlist]
    vans_dn = [v["vc"] for v in vlist]
    kdt_dn = KDTree(pts_dn) if len(pts_dn) else None

    def nearest_van_down(x, y):
        j = kdt_dn.query((x, y))[1]
        return vans_dn[j]

    return vlist, idx, ant_map, coord2van, kdt_all, nearest_van_any, kdt_dn, nearest_van_down


def _prote_por_vano(prot_rows: pd.DataFrame,
                    idx: Dict[int,int],
                    vlist: List[Dict],
                    nearest_van) -> Dict[int, Tuple[str, str, float, Optional[int]]]:
    """
    Mapea cada VAN a su protección más cercana:
      vano -> (codprot, desc, dist, pto_num)
    """
    dest_map: Dict[int, Tuple[str, str, float, Optional[int]]] = {}

    for _, r in prot_rows.iterrows():
        if (not pd.isna(r.VanCodigo)) and (int(r.VanCodigo) in idx):
            vc = int(r.VanCodigo)
        else:
            vc = nearest_van(float(r.ProX), float(r.ProY))

        d = dist((float(r.ProX), float(r.ProY)),
                 (vlist[idx[vc]]["x1"], vlist[idx[vc]]["y1"]))
        tipo = str(r.TipoPunto).strip()
        codprot = _norm_prot_code(tipo, r.PuntoMedicion)
        try:
            pto_num = int(float(str(r.PuntoMedicion)))
        except Exception:
            pto_num = None
        desc = str(r.DescripcionOptimus)

        if vc not in dest_map or d < dest_map[vc][2]:
            dest_map[vc] = (codprot, desc, d, pto_num)

    return dest_map

def ruta_sum_prot_ctx(
    ctx: Dict,
    sumcodigo: int,
    *,
    nro_servicio: Optional[int] = None,
    sql_server: Optional[str] = None,
    sql_database: Optional[str] = None,
    prefer_sql: bool = True,
) -> Optional[Dict]:
    comercial = ctx["comercial"]
    subest_df = ctx["subest"]
    prot_df   = ctx["prot"]
    ali_codemap = ctx.get("ali_codemap", {})

    g = ctx["graph"]
    vlist, idx = g["vlist"], g["idx"]
    ant_map, coord2van = g["ant_map"], g["coord2van"]
    kdt_dn = g["kdt_dn"]
    nearest_van_any = g["nearest_van_any"]
    nearest_van_down = g["nearest_van_down"]

    # datos del suministro
    s = comercial.loc[comercial["SumCodigo"] == sumcodigo]
    if s.empty:
        logging.error("SumCodigo %s inexistente", sumcodigo)
        return None
    xs, ys = map(float, (s.CoordenadaX.iloc[0], s.CoordenadaY.iloc[0]))
    sub_codigo_legacy = str(s.SubOpCodigo.iloc[0]).strip()

    # Resolver SED (SQL vinculante; SEC/ALIM SQL solo comparativo)
    used_sql = False
    sec_code_sql = None
    alim_code_sql = None

    x_iny = y_iny = None
    sub_codigo = None
    nrs = nro_servicio if nro_servicio is not None else sumcodigo

    if prefer_sql and sql_server and sql_database:
        try:
            logging.info("Intentando resolver vía SQL para IdNroServicio=%s", nrs)
            res = resolver_desde_sql(nrs, sql_server, sql_database)
            sed_code = res.get("sed_code")
            sec_code_sql = _norm_sql_sec_code(res.get("sec_code"))
            alim_code_sql = res.get("alim_code")

            if sed_code:
                sub_codigo = sed_code
                se = subest_df.loc[subest_df["SubSubestacion"].astype(str).str.strip() == sub_codigo]
                if not se.empty:
                    se_row = se.iloc[0]
                    x_iny, y_iny = float(se_row.SubX), float(se_row.SubY)
                    used_sql = True
                    logging.info("SQL OK: SED=%s (SEC=%s, ALIM=%s solo comparativo)",
                                 sub_codigo, sec_code_sql or "-", alim_code_sql or "-")
                else:
                    logging.warning("SED %s no encontrada en RDS_Subestacion.csv; caerá a legacy.", sub_codigo)
        except Exception as e:
            logging.warning("Resolver vía SQL falló: %s; caerá a legacy.", e)

    if not used_sql:
        logging.info("Usando ruta legacy (sin SQL) para SumCodigo=%s", sumcodigo)
        cand = _nearest_sed(xs, ys, subest_df, max_m=20.0)
        if cand is not None:
            sub_codigo, x_iny, y_iny, _ali_ignore, d_m = cand
            logging.info("SED por cercanía al suministro: %s (≈%.1f m)", sub_codigo, d_m)
        else:
            se = subest_df.loc[subest_df["SubSubestacion"].astype(str).str.strip() == sub_codigo_legacy]
            if se.empty:
                logging.error("Sin SED por cercanía ni vecino ≤10 m.")
                return None
            se_row = se.iloc[0]
            sub_codigo = sub_codigo_legacy
            x_iny, y_iny = float(se_row.SubX), float(se_row.SubY)

    # Alimentador de origen: desde el vano (X2) más cercano a la SED
    ali_origen = None
    if kdt_dn is not None:
        j = kdt_dn.query((x_iny, y_iny))[1]
        vc_near = [v["vc"] for v in vlist][j]
        ali_tmp = vlist[idx[vc_near]]["ali"]
        if ali_tmp not in (None, 0):
            ali_origen = ali_tmp
            logging.info("AliCodigo desde grafo cerca de la SED: %s (vano %s)", ali_origen, vc_near)

    # Protecciones: filtrado blando por AliCodigo
    prot_rows_all = prot_df[prot_df.IdEstado == 1].copy()
    prot_rows = prot_rows_all
    if ali_origen not in (None, 0):
        if "AliCodigo" in prot_rows.columns:
            prot_rows = prot_rows[prot_rows["AliCodigo"].astype("Int64") == ali_origen]
        elif "Alicodigo" in prot_rows.columns:
            prot_rows = prot_rows[prot_rows["Alicodigo"].astype("Int64") == ali_origen]

    dest_map = _prote_por_vano(prot_rows, idx, vlist, nearest_van_any)
    if not dest_map and prot_rows is not prot_rows_all:
        logging.warning("Sin protecciones tras filtrar por AliCodigo=%s; usando todas.", ali_origen)
        prot_rows = prot_rows_all
        dest_map = _prote_por_vano(prot_rows, idx, vlist, nearest_van_any)

    if not dest_map:
        logging.error("No hay protecciones visibles (ni filtradas ni globales).")
        return None

    # Arranque: SIEMPRE desde la SED
    start_vc = nearest_van_down(x_iny, y_iny)

    # Recorrido aguas arriba
    visitados = set([start_vc])
    camino: Camino = [start_vc]
    actual = start_vc

    while True:
        if actual in dest_map:
            codprot, desc, _, pto_num = dest_map[actual]

            poly: Polilinea = []
            first = True
            for vc in camino:
                v = vlist[idx[vc]]
                if first:
                    poly.append((v["y1"], v["x1"])); first = False
                poly.append((v["y2"], v["x2"]))

            alim_mostrar = (ali_codemap.get(ali_origen)
                            or (str(alim_code_sql).strip() if alim_code_sql else None)
                            or ali_origen)

            return {
                "Alimentador": alim_mostrar,
                "Subestacion": sub_codigo,
                "CodigoProteccion": codprot,
                "NombreProteccion": desc,
                "PuntoMedicionNum": pto_num,
                "CaminoVanos": camino,
                "Polilinea": poly,
                "SeccionamientoSQL": sec_code_sql,
                "AlimentadorSQL": alim_code_sql,
            }

        padre = ant_map.get(actual)
        if padre is not None and padre not in visitados:
            camino.append(padre); actual = padre; visitados.add(padre); continue

        # Fallback geométrico “aguas arriba”
        v = vlist[idx[actual]]
        key = round_xy(v["x1"], v["y1"])
        cands = [
            vc for vc in coord2van[key]
            if vc != actual and vc not in visitados
            and round_xy(vlist[idx[vc]]["x2"], vlist[idx[vc]]["y2"]) == key
        ]
        if cands:
            nxt = cands[0]
        else:
            MAX_SNAP_M = 60.0
            if kdt_dn is None:
                logging.warning("Sin KDTree (down) para fallback desde vano %s", actual)
                return None
            j = kdt_dn.query([v["x1"], v["y1"]])[1]
            cand_vc = [vv["vc"] for vv in vlist][j]
            d_m = dist((v["x1"], v["y1"]),
                       (vlist[idx[cand_vc]]["x2"], vlist[idx[cand_vc]]["y2"])) * 111_320.0
            same_ali = (ali_origen in (None, 0) or vlist[idx[cand_vc]]["ali"] in (None, ali_origen))
            if (cand_vc != actual) and (cand_vc not in visitados) and same_ali and (d_m <= MAX_SNAP_M):
                nxt = cand_vc
                logging.info("Snap aguas arriba: %s → %s (≈%.1f m)", actual, nxt, d_m)
            else:
                logging.warning("Sin camino aguas arriba desde vano %s", actual)
                return None

        camino.append(nxt)
        actual = nxt
        visitados.add(nxt)