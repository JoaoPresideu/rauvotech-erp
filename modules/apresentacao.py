"""Formatação de valores para leitura na interface."""

from datetime import datetime
from decimal import Decimal
from math import isnan


def _ausente(valor):
    return (
        valor is None or valor == "" or
        isinstance(valor, float) and isnan(valor) or
        isinstance(valor, Decimal) and valor.is_nan()
    )


def texto(valor):
    return "—" if _ausente(valor) else str(valor)


def moeda(valor):
    if _ausente(valor):
        return "—"
    return f"R$ {valor:,.2f}".translate(str.maketrans(",.", ".,"))


def data(valor, *, horario=False, segundos=False, fuso=None, exibir_fuso=False):
    if _ausente(valor):
        return "—"
    formato = "%d/%m/%Y"
    if isinstance(valor, datetime):
        if fuso is not None and valor.tzinfo is not None:
            valor = valor.astimezone(fuso)
        if horario:
            formato += " %H:%M:%S" if segundos else " %H:%M"
            if exibir_fuso and valor.tzinfo is not None:
                formato += " %z"
    return valor.strftime(formato)


def linhas_tabela(linhas, campos, *, fuso):
    valores_monetarios = {"preco_unitario", "custo_unitario", "desconto", "total", "valor", "liquidado"}
    dados = []
    for linha in linhas:
        registro = {}
        for campo, rotulo in campos.items():
            valor = linha.get(campo)
            if campo.endswith("_em"):
                valor = data(valor, horario=campo not in {"competencia_em", "vencimento_em"}, fuso=fuso)
            elif campo in valores_monetarios:
                valor = moeda(valor)
            elif campo == "estorno_de_id" or isinstance(valor, str) or _ausente(valor):
                valor = texto(valor)
            registro[rotulo] = valor
        dados.append(registro)
    return dados
