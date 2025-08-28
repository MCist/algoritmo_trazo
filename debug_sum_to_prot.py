# debug_sum_to_prot.py
import logging
import re

from prote_mt.routing import preparar_contexto, ruta_sum_prot_ctx

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    # 1) Prepara y sanea TODO antes de pedir el input
    ctx = preparar_contexto(data_dir=".")

    # 2) Ahora pide los SumCodigo
    raw = input("Número(s) de suministro (SumCodigo), separados por coma o espacio: ").strip()
    tokens = [t for t in re.split(r"[,\s]+", raw) if t]
    sumids = []
    for t in tokens:
        try:
            sumids.append(int(t))
        except ValueError:
            print(f"⚠ Ignorando token no numérico: {t}")

    if not sumids:
        print("No se ingresaron SumCodigos válidos."); exit(1)

    for scode in sumids:
        print("\n" + "="*70)
        print(f"Procesando SumCodigo: {scode}")

        res = ruta_sum_prot_ctx(
            ctx,
            scode,
            nro_servicio=scode,                # IdNroServicio (usamos el mismo)
            sql_server="DTLCDPOPTBDCL",
            sql_database="OptimusNGC",
            prefer_sql=True
        )

        if not res:
            print("⚠ No se encontró una protección válida / ruta rota.")
            continue

        print("\n— Resumen —")
        print("Alimentador      :", res["Alimentador"])
        print("Subestación      :", res["Subestacion"])
        print("Código protección:", res["CodigoProteccion"])
        print("Descripción      :", res["NombreProteccion"])
        print("Vanos (origen→prot):", res["CaminoVanos"])
        print("Polilínea (primeros 5 pts):", res["Polilinea"][:5], "…")
        if "SeccionamientoSQL" in res or "AlimentadorSQL" in res:
            print("SEC (SQL)          :", res.get("SeccionamientoSQL"))
            print("ALIM (SQL)         :", res.get("AlimentadorSQL"))
