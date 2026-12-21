"""Lê uma tabela de entidades do Databricks e a transforma no cadastro de estabelecimentos.

Tipo e “vende” são sugestões tiradas do texto da tabela; o enquadramento de imunidade nunca é
sugerido, porque é decisão do usuário com o jurídico.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from apuracao_cbs.databricks.cliente import ClienteDatabricks, ErroDatabricks, entre_crases
from apuracao_cbs.importacao.esquemas import MAX_TEXTO, cnpj_valido, normalizar_nome_coluna


@dataclass(frozen=True)
class Campo:
    nome: str
    rotulo: str
    ajuda: str
    obrigatorio: bool
    sugestoes: tuple[str, ...]  # nomes de coluna usuais, já normalizados


CAMPOS = (
    Campo("cnpj", "CNPJ", "", True, ("cnpj", "documento_legal", "nrdocumento", "nr_documento", "nr_cnpj", "num_cnpj", "documento")),
    Campo("nome", "Nome", "", True, ("nome", "nome_entidade", "nm_entidade", "razao_social", "nome_fantasia", "descricao")),
    Campo("tipo", "Tipo", "ajuda a separar loja, SELS, igreja e escola", False, ("tipo", "tipo_entidade", "categoria")),
    Campo("situacao", "Situação", "1/0, S/N ou ativo/inativo", False, ("status", "situacao", "ativo", "ativa")),
    Campo("principal", "Linha principal", "se o CNPJ se repete, vale a linha em que esta coluna é 1", False,
          ("matriz_venda", "principal")),
    Campo("codigo", "Código da entidade", "confere se a matriz escolhida é a certa", False,
          ("codigo", "cod_entidade", "codigo_entidade")),
)
_INATIVO = {"0", "n", "nao", "false", "inativo", "inativa", "i", "0.0",
            "baixado", "baixada", "encerrado", "encerrada", "suspenso", "suspensa"}
_SIM = {"1", "s", "sim", "true"}
_REGRAS = (
    ("sels", r"\bsels\b|\bsehs\b"),
    ("loja", r"\blojas?\b|\bstores?\b|\blivraria"),
    ("igreja", r"\bigrejas?\b"),
    ("escola", r"\bescolas?\b|\bcolegios?\b|educac|\bfaculdades?\b|\binternatos?\b"),
    ("assistencia", r"\bassistencia(l|is)?\b|\badra\b|\bcreches?\b|\basilos?\b"),
    ("outro", r"\bassociacao\b|\bmissao\b|\buniao\b"),
)


@dataclass(frozen=True)
class LeituraEntidades:
    entidades: list[dict[str, str]]  # uma por CNPJ: colunas de “estabelecimentos” e o que a tabela informou
    linhas: int
    cnpjs_invalidos: list[str]


def sugerir_colunas(colunas: list[str]) -> dict[str, str]:
    por_nome = {normalizar_nome_coluna(c): c for c in colunas}
    return {campo.nome: next((por_nome[s] for s in campo.sugestoes if s in por_nome), "") for campo in CAMPOS}


def _texto(valor: str | None) -> str:
    limpo = " ".join((valor or "").split())
    return "" if limpo.upper() == "N/A" else limpo


def sugerir_tipo(*textos: str) -> str | None:
    """O primeiro texto que disser algo decide: o tipo cadastrado vale mais que o nome."""
    for texto in textos:
        limpo = normalizar_nome_coluna(texto).replace("_", " ")
        for tipo, padrao in _REGRAS:
            if re.search(padrao, limpo):
                return tipo
    return None


def montar(linhas: Iterable[list[str | None]]) -> LeituraEntidades:
    """Junta as linhas repetidas do mesmo CNPJ. Cada linha vem na ordem de CAMPOS."""
    grupos: dict[str, list[dict[str, str]]] = {}
    invalidos: set[str] = set()
    total = 0
    for bruta in linhas:
        total += 1
        linha = {campo.nome: _texto(v) for campo, v in zip(CAMPOS, bruta)}
        if cnpj_valido(linha["cnpj"]):
            grupos.setdefault(linha["cnpj"], []).append(linha)
        else:
            invalidos.add(linha["cnpj"])
    entidades = []
    for cnpj, repetidas in sorted(grupos.items()):
        # a linha principal primeiro; no empate, ordem fixa (o Databricks não garante a ordem)
        repetidas.sort(key=lambda l: (normalizar_nome_coluna(l["principal"]) not in _SIM, not l["nome"], l["nome"]))
        tipo = (sugerir_tipo(*(l["tipo"] for l in repetidas)) or sugerir_tipo(*(l["nome"] for l in repetidas)) or "outro")
        # vale a primeira linha que traz o dado; "" = a tabela não informou
        nome = next((l["nome"] for l in repetidas if l["nome"]), "")[:MAX_TEXTO]
        situacao = next((l["situacao"] for l in repetidas if l["situacao"]), "")
        ativo = "" if not situacao else "N" if normalizar_nome_coluna(situacao) in _INATIVO else "S"
        entidades.append({
            "cnpj": cnpj, "nome": nome or cnpj, "tipo": tipo, "vende": "S" if tipo in ("loja", "sels") else "N",
            "enquadramento_imunidade": "", "ativo": ativo or "S",
            "nome_informado": nome, "ativo_informado": ativo})
    return LeituraEntidades(entidades, total, sorted(invalidos))


def _sql_cnpj(coluna: str) -> str:
    limpo = f"regexp_replace(upper(CAST({entre_crases(coluna)} AS STRING)), '[^0-9A-Z]', '')"
    # coluna numérica perde o zero à esquerda (12 ou 13 dígitos); CPF, com 11, fica como está
    return f"CASE WHEN {limpo} RLIKE '^[0-9]{{12,13}}$' THEN lpad({limpo}, 14, '0') ELSE {limpo} END"


def conferir_matriz(cliente: ClienteDatabricks, catalogo: str, tabela: str, colunas: dict[str, str],
                    cod_entidade: str, raiz: str) -> str | None:
    """Aviso se o código da matriz, na tabela, não tem CNPJ da raiz cadastrada (código ou raiz digitados errado)."""
    if not colunas.get("codigo") or not colunas.get("cnpj"):
        return None
    esquema, _, nome = tabela.partition(".")
    try:
        linhas = cliente.consultar(
            f"SELECT {_sql_cnpj(colunas['cnpj'])} FROM {entre_crases(catalogo)}.{entre_crases(esquema)}.{entre_crases(nome)} "
            # coluna numérica decimal devolve “1234.0”: tira o “.0” para comparar
            f"WHERE regexp_replace(CAST({entre_crases(colunas['codigo'])} AS STRING), '[.]0+$', '') = :cod LIMIT 5",
            {"cod": cod_entidade})
    except ErroDatabricks as erro:  # a conferência é um extra: não impede a importação
        return f"Não consegui conferir o código da matriz ({erro}). Confira a coluna do código."
    documentos = [(l[0] or "") for l in linhas]
    if not documentos:
        return f"O código {cod_entidade} não existe nessa tabela. Confira o código da matriz na Configuração."
    if not any(d.startswith(raiz) for d in documentos):
        achada = next((d[:8] for d in documentos if d), "sem CNPJ")
        return (f"Na tabela, o código {cod_entidade} tem a raiz {achada}, e não a {raiz} cadastrada. "
                "Confira a matriz na Configuração antes de importar.")
    return None


def ler_entidades(cliente: ClienteDatabricks, catalogo: str, tabela: str, colunas: dict[str, str], raiz: str) -> LeituraEntidades:
    """Busca só os CNPJs da raiz configurada."""
    for campo in CAMPOS:
        if campo.obrigatorio and not colunas.get(campo.nome):
            raise ErroDatabricks(f"Escolha a coluna de {campo.rotulo}.")
    esquema, ponto, nome = tabela.partition(".")
    if not ponto:
        raise ErroDatabricks("Informe a tabela no formato esquema.tabela.")

    def coluna(campo: str) -> str:
        return f"CAST({entre_crases(colunas[campo])} AS STRING)" if colunas.get(campo) else "CAST(NULL AS STRING)"

    cnpj = _sql_cnpj(colunas["cnpj"])
    selecao = ", ".join([f"{cnpj} AS cnpj", *(f"{coluna(c.nome)} AS {c.nome}" for c in CAMPOS[1:])])
    return montar(cliente.consultar(
        f"SELECT {selecao} FROM {entre_crases(catalogo)}.{entre_crases(esquema)}.{entre_crases(nome)} "
        f"WHERE startswith({cnpj}, :raiz)", {"raiz": raiz}))


def separar(entidades: list[dict[str, str]], cadastro: list[dict], atualizar: bool) -> tuple[list[dict], list[dict]]:
    """(novas, atualizadas). Nos CNPJs já cadastrados só mudam nome e situação, e só se o usuário pedir:
    tipo, vende e enquadramento podem ter sido corrigidos à mão. O que a tabela não informa fica como está."""
    atual = {e["cnpj"]: e for e in cadastro}
    novas = [e for e in entidades if e["cnpj"] not in atual]
    mudadas = []
    for e in entidades if atualizar else []:
        velho = atual.get(e["cnpj"])
        if velho is None:
            continue
        nome, ativo = e["nome_informado"] or velho["nome"], e["ativo_informado"] or velho["ativo"]
        if (velho["nome"], velho["ativo"]) != (nome, ativo):
            mudadas.append({**velho, "nome": nome, "ativo": ativo, "antes": f"{velho['nome']} (ativo: {velho['ativo']})"})
    return novas, mudadas
