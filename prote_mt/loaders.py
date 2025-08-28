# loaders.py
import logging
import os
from typing import Tuple, Set, Dict

import pandas as pd

def load_datasets(data_dir: str = ".") -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame, Set[int], Dict[int, str]]:
    """Carga comercial, subestaciones, vanos, protecciones, Ali válidos y mapa Ali→OpCodigo."""
    def p(name: str) -> str:
        return os.path.join(data_dir, name)

    comercial = pd.read_csv(p("comercial.csv"), sep=";")
    subest_df = pd.read_csv(p("RDS_Subestacion.csv"), sep=";")
    vanos_df  = pd.read_csv(p("RDP_Vano.csv"),    sep=";")
    prot_df   = (pd.read_csv(p("RDP_ProCon.csv"), sep=";")
               .rename(columns={"Alicodigo": "AliCodigo"}))

    ali_validos: Set[int] = set()
    ali_codemap: Dict[int, str] = {}

    xlsx_path = p("RDP_Alimentador.xlsx")
    if os.path.exists(xlsx_path):
        try:
            df_ali = pd.read_excel(xlsx_path)

            # localizar columnas (robusto ante nombres distintos)
            ali_col = next((c for c in df_ali.columns if c.lower() == "alicodigo"), None)
            # intentos para la columna tipo "A1123"
            candidates = ["opcodigo", "aliopcodigo", "codigotecnico", "codigo"]
            op_col = next((c for c in df_ali.columns if c.lower() in candidates), None)

            if ali_col:
                # set de válidos
                try:
                    ali_validos = {
                        int(x) for x in pd.to_numeric(df_ali[ali_col], errors="coerce").dropna().astype(int)
                    }
                except Exception:
                    ali_validos = set()

            if ali_col and op_col:
                # mapa AliCodigo -> OpCodigo (p.ej. 8220670 -> "A1123")
                sub = df_ali[[ali_col, op_col]].copy()
                sub[ali_col] = pd.to_numeric(sub[ali_col], errors="coerce")
                sub = sub.dropna(subset=[ali_col])
                for _, r in sub.iterrows():
                    try:
                        ali = int(r[ali_col])
                        oc  = str(r[op_col]).strip()
                        if ali and oc:
                            ali_codemap[ali] = oc
                    except Exception:
                        pass
            else:
                if not ali_col:
                    logging.warning("RDP_Alimentador.xlsx: no se halló columna AliCodigo.")
                if not op_col:
                    logging.warning("RDP_Alimentador.xlsx: no se halló columna OpCodigo/AliOpCodigo/CodigoTecnico/Codigo. Solo se cargarán Ali válidos.")

        except Exception as e:
            logging.warning("No se pudo leer RDP_Alimentador.xlsx (%s). Continúo sin mapa Ali→OpCodigo.", e)
    else:
        logging.warning("RDP_Alimentador.xlsx no encontrado; continúo sin mapa Ali→OpCodigo.")

    return comercial, subest_df, vanos_df, prot_df, ali_validos, ali_codemap
