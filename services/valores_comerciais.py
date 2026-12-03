"""Valores monetários exatos para os documentos comerciais."""

import re
from decimal import Decimal


MAX_VALOR = Decimal("999999999999.99")
CENTAVO = Decimal("0.01")


def moeda(valor, campo):
    if isinstance(valor, (str, Decimal, int)) and re.fullmatch(
        r"[0-9]{1,12}(?:[,.][0-9]{1,2})?", str(valor).strip(),
    ):
        return Decimal(str(valor).strip().replace(",", "."))
    if isinstance(valor, Decimal) and valor.is_finite() and 0 <= valor <= MAX_VALOR:
        # Decimais como 0E-8 ou 1.000 podem representar valores exatos em centavos.
        normalizado = valor.quantize(CENTAVO)
        if normalizado == valor:
            return normalizado
    raise ValueError(f"Informe {campo} entre 0 e 999999999999,99, com até duas casas decimais.")
