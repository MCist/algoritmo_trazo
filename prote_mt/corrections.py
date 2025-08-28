# corrections.py
import logging
from collections import defaultdict
from typing import List, Optional, Dict

import numpy as np
import pandas as pd
from scipy.spatial import KDTree

from .constants import EPS, DEG_PER_M

def detect_inverted(df: pd.DataFrame, eps: float = EPS) -> List[int]:
    """Devuelve índices (df.index) de los vanos que deberían invertirse."""
    key = lambda x, y: (int(round(x/eps)), int(round(y/eps)))
    df = df.assign(_key2=df.apply(lambda r: key(r.VanX2, r.VanY2), axis=1))

    dup_keys = df["_key2"].value_counts()
    dup_keys = dup_keys[dup_keys > 1].index            # finales duplicados
    invert_idx: List[int] = []

    for k in dup_keys:
        g = df[df["_key2"] == k]
        # 1) único sin padre
        no_parent = g[g.VanCodigoAnt.isna()]
        if len(no_parent) == 1:
            invert_idx.append(no_parent.index[0]); continue
        # 2) longitud mínima
        g = g.assign(_len=np.hypot(g.VanX2-g.VanX1, g.VanY2-g.VanY1))
        invert_idx.append(g._len.idxmin())
    return invert_idx

def apply_inversion(df: pd.DataFrame, idxs: List[int]) -> None:
    """Intercambia in-place (X1,Y1) ↔ (X2,Y2) en las filas indicadas."""
    for i in idxs:
        row = df.loc[i, ["VanX1","VanY1","VanX2","VanY2"]].copy()
        df.loc[i, ["VanX1","VanY1","VanX2","VanY2"]] = [
            row.VanX2, row.VanY2, row.VanX1, row.VanY1
        ]

def impute_alicodigo(df: pd.DataFrame) -> None:
    """Modifica df in-place: rellena AliCodigo == 0 / NaN."""
    ali_map = df.set_index("VanCodigo")["AliCodigo"].to_dict()

    # adyacencia lógica
    padre_map  = df.set_index("VanCodigo")["VanCodigoAnt"].to_dict()
    hijos_map  = defaultdict(list)
    for vc, ant in padre_map.items():
        if not pd.isna(ant):
            hijos_map[int(ant)].append(vc)

    # helper geométrico
    kdt    = KDTree(np.c_[df.VanX2, df.VanY2])
    idx_df = {vc: i for i, vc in enumerate(df.VanCodigo)}

    cambios = 0
    for vc, ali in ali_map.items():
        if ali and ali != 0:
            continue
        padre_val = padre_map.get(vc)
        padre = int(padre_val) if pd.notna(padre_val) else 0
        hijo_val  = hijos_map.get(vc, [None])[0]
        hijo  = int(hijo_val)  if pd.notna(hijo_val)  else 0
        vecinos = [v for v in (padre, hijo) if v]

        # sin lógicos → vecino geométrico aguas abajo
        if not vecinos:
            i = idx_df[vc]
            x2, y2 = float(df.iloc[i].VanX2), float(df.iloc[i].VanY2)
            _, j = kdt.query([x2, y2], k=2)   # [0] es él mismo
            vecino_geo = int(df.iloc[j[1]].VanCodigo)
            vecinos.append(vecino_geo)

        codes = {int(ali_map.get(v, 0)) for v in vecinos if ali_map.get(v, 0)}
        if len(codes) == 1:
            df.at[idx_df[vc], "AliCodigo"] = codes.pop()
            cambios += 1

    logging.info("Imputados %s AliCodigo faltantes", cambios)

def fix_inversions_by_ali(vanos: pd.DataFrame, max_iter:int=5) -> pd.DataFrame:
    vanos = vanos.copy()
    impute_alicodigo(vanos)

    grupos = vanos.groupby("AliCodigo", dropna=False)
    corregidos = []
    for ali, g in grupos:
        g = g[g.IdEstado == 1].copy()
        for _ in range(max_iter):
            bad = detect_inverted(g)
            if not bad:
                break
            logging.info("Corrigiendo vanos invertidos: %s", list(g.loc[bad, "VanCodigo"]))
            apply_inversion(g, bad)
        corregidos.append(g)
    return pd.concat(corregidos, ignore_index=True)

def fix_procon_alicodigo(prot_df: pd.DataFrame,
                         vanos_df: pd.DataFrame,
                         ali_validos: set,
                         dist_max_m: float = 30.0) -> pd.DataFrame:
    """Devuelve una copia de prot_df con AliCodigo corregido."""
    prot = prot_df.copy()
    v2ali = vanos_df.set_index("VanCodigo")["AliCodigo"].to_dict()

    vans   = vanos_df["VanCodigo"].values
    pts    = vanos_df[["VanX2", "VanY2"]].values.astype(float)
    kdt    = KDTree(pts) if len(pts) else None
    thr    = dist_max_m * DEG_PER_M

    corregidas = 0
    for i, r in prot.iterrows():
        ali = r.AliCodigo if "AliCodigo" in r else r.get("Alicodigo")
        if pd.notna(ali):
            try:
                if int(ali) in ali_validos:
                    continue
            except Exception:
                pass

        vc = r.VanCodigo
        if pd.notna(vc) and int(vc) in v2ali:
            prot.at[i, "AliCodigo"] = v2ali[int(vc)]
            corregidas += 1
            continue

        if kdt is None or pd.isna(r.ProX) or pd.isna(r.ProY):
            continue
        d, j = kdt.query([float(r.ProX), float(r.ProY)])
        if d <= thr:
            prot.at[i, "AliCodigo"] = v2ali[int(vans[j])]
            corregidas += 1

    logging.info("Protecciones con AliCodigo corregido: %s", corregidas)
    return prot
def fix_subest_alicodigo(sub_df: pd.DataFrame,
                         vanos_df: pd.DataFrame,
                         dist_max_m: float = 60.0) -> pd.DataFrame:
    """
    Devuelve una copia de sub_df con AliCodigo imputado cuando está en 0/NaN.
    Regla:
      - Si trae 'vancodigo' y ese vano tiene AliCodigo válido → usarlo.
      - Si no, tomar el vano más cercano al punto (SubX,SubY) usando (VanX2,VanY2).
    """
    sub = sub_df.copy()

    # Mapa VanCodigo -> AliCodigo (luego de corregir vanos)
    v2ali = vanos_df.set_index("VanCodigo")["AliCodigo"].to_dict()

    # KDTree de nodos aguas abajo (X2,Y2)
    pts = vanos_df[["VanX2", "VanY2"]].values.astype(float)
    vans = vanos_df["VanCodigo"].astype(int).values
    kdt = KDTree(pts) if len(pts) else None
    thr = dist_max_m * DEG_PER_M

    fixed = 0
    for i, r in sub.iterrows():
        # Ali actual válido?
        ali = r.get("AliCodigo", None)
        try:
            if pd.notna(ali) and int(ali) != 0:
                continue
        except Exception:
            pass

        # 1) Intento por vancodigo (si la columna existe y hay valor)
        vc_col = "vancodigo" if "vancodigo" in sub.columns else ("VanCodigo" if "VanCodigo" in sub.columns else None)
        if vc_col:
            vc_val = r.get(vc_col, None)
            if pd.notna(vc_val):
                try:
                    ali_from_van = v2ali.get(int(vc_val))
                    if ali_from_van and int(ali_from_van) != 0:
                        sub.at[i, "AliCodigo"] = int(ali_from_van)
                        fixed += 1
                        continue
                except Exception:
                    pass

        # 2) Intento geométrico (vano más cercano a (SubX,SubY))
        if kdt is None or pd.isna(r.get("SubX")) or pd.isna(r.get("SubY")):
            continue
        x, y = float(r["SubX"]), float(r["SubY"])
        d_deg, j = kdt.query([x, y])
        if d_deg <= thr:
            ali_v = vanos_df.iloc[j].get("AliCodigo", None)
            try:
                if pd.notna(ali_v) and int(ali_v) != 0:
                    sub.at[i, "AliCodigo"] = int(ali_v)
                    fixed += 1
            except Exception:
                pass

    logging.info("Subestaciones con AliCodigo imputado: %s", fixed)
    return sub
