# resolver_sql.py
from __future__ import annotations
import pyodbc

def resolver_desde_sql(nro_servicio: int,
                       server: str,
                       database: str) -> dict:
    """
    Devuelve: {
      'sed_code': 'E######' or None,
      'sec_code': 'I######' or None,
      'alim_code': 'A####'  or None,
      'seed_id': int or None
    }
    """
    sql = r"""
DECLARE @nrs INT = ?;

DECLARE @seed INT;
SELECT @seed = nsen.IdElementoElectrico
FROM dbo.NroServicioEnergia nsen
WHERE nsen.IdNroServicio = @nrs;

;WITH c AS (
  SELECT ae.IdElementoElectrico,
         ae.IdElementoElectricoPadre,
         ae.IdTipoPuntoMedicion,
         ae.CodigoTecnico,
         ae.PuntoMedicion,
         0 AS lvl
  FROM dbo.ArbolElectrico ae WITH (NOLOCK)
  WHERE ae.IdElementoElectrico = @seed

  UNION ALL
  SELECT ae2.IdElementoElectrico,
         ae2.IdElementoElectricoPadre,
         ae2.IdTipoPuntoMedicion,
         ae2.CodigoTecnico,
         ae2.PuntoMedicion,
         c.lvl + 1
  FROM dbo.ArbolElectrico ae2 WITH (NOLOCK)
  JOIN c ON ae2.IdElementoElectrico = c.IdElementoElectricoPadre
)
SELECT
  SED = (
    SELECT TOP(1)
      CASE WHEN TRY_CONVERT(INT, PuntoMedicion) IS NOT NULL
           THEN 'E' + RIGHT('000000' + CAST(TRY_CONVERT(INT, PuntoMedicion) AS VARCHAR(10)), 6)
           ELSE CodigoTecnico END
    FROM c WHERE IdTipoPuntoMedicion = 7 ORDER BY lvl
  ),
  Seccionamiento = (
    SELECT TOP(1) CodigoTecnico
    FROM c WHERE IdTipoPuntoMedicion = 2 ORDER BY lvl
  ),
  ALIM = (
    SELECT TOP(1)
      CASE WHEN REPLACE(CodigoTecnico,' ','') <> ''
           THEN CodigoTecnico
           WHEN TRY_CONVERT(INT, PuntoMedicion) IS NOT NULL
           THEN 'A' + RIGHT('0000' + CAST(TRY_CONVERT(INT, PuntoMedicion) AS VARCHAR(10)), 4)
      END
    FROM c WHERE IdTipoPuntoMedicion = 6 ORDER BY lvl
  ),
  SeedIdElemento = @seed;
    """
    conn_str = (
        f"DRIVER={{ODBC Driver 17 for SQL Server}};"
        f"SERVER={server};DATABASE={database};Trusted_Connection=Yes;"
    )
    with pyodbc.connect(conn_str) as cn:
        row = cn.execute(sql, nro_servicio).fetchone()
    if not row:
        return {'sed_code': None, 'sec_code': None, 'alim_code': None, 'seed_id': None}
    return {
        'sed_code' : (row.SED or None),
        'sec_code' : (row.Seccionamiento or None),
        'alim_code': (row.ALIM or None),
        'seed_id'  : (row.SeedIdElemento or None),
    }
