# prote_mt/__init__.py
from .routing import (
    preparar_contexto,     # crea el contexto y sanea datasets una sola vez
    ruta_sum_prot_ctx,     # nueva API (rápida) que usa el contexto
)

__all__ = [
    "preparar_contexto",
    "ruta_sum_prot_ctx",

]
