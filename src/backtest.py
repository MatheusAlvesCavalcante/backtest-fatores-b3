"""Partes E e F: simulação de carteiras long-only e custos de transação.

Cronologia de cada rebalanceamento (o ponto mais importante do arquivo):
- data t (último pregão do mês): os sinais usam preços até o fechamento de t;
- data e = t + 1 pregão: a compra acontece no FECHAMENTO de e;
- a carteira nova só rende a partir de e + 1. O retorno do dia e pertence à
  carteira antiga: quem compra no fechamento não captura a variação do dia.

Entre rebalanceamentos a carteira fica parada (buy and hold): os pesos "derivam"
conforme os preços, e a volta ao peso igual gera negociação extra no giro.
Os preços usados são ajustados (retorno total, com dividendos reinvestidos).
"""
from dataclasses import dataclass

import numpy as np
import pandas as pd

from src import metricas


@dataclass
class Resultado:
    bruto: pd.Series          # retorno diário sem custos, a partir da primeira compra
    negociado: pd.Series      # soma de |peso novo - peso antes| (compras + vendas) no dia de execução
    pesos: pd.DataFrame       # pesos-alvo pós-negociação, indexados pela data de execução
    inicio: pd.Timestamp      # data da primeira compra


def pesos_iguais(selecao):
    """Peso igual entre as ações selecionadas de cada data. Linhas vazias ficam zeradas."""
    n = selecao.sum(axis=1)
    pesos = selecao.astype(float).div(n.where(n > 0), axis=0)
    return pesos.fillna(0.0)


def simular(precos, pesos_alvo):
    """Simula a carteira com compra no fechamento do pregão seguinte ao sinal.

    precos: preços ajustados diários (datas x tickers), no calendário de pregões.
    pesos_alvo: pesos desejados, indexados pela data do SINAL (soma 1 por linha).
    Sinais sem pregão seguinte são ignorados; linhas sem nenhuma ação mantêm a
    carteira anterior (não há rebalanceamento naquela data).
    Quem não tem preço no dia da compra não é comprado e os pesos são renormalizados.
    Preço ausente durante a manutenção = último preço conhecido.
    """
    calendario = precos.index
    precos_arr = precos.to_numpy(dtype=float)
    n_dias, n_ativos = precos_arr.shape
    pesos = pesos_alvo.reindex(columns=precos.columns).fillna(0.0)
    pos_sinal = calendario.get_indexer(pesos.index)
    if (pos_sinal < 0).any():
        raise ValueError("Há datas de sinal fora do calendário de preços")

    execucoes = []
    for pos, linha in zip(pos_sinal, pesos.to_numpy(dtype=float)):
        e = pos + 1
        if e >= n_dias or linha.sum() <= 0:
            continue
        w = np.where(np.isnan(precos_arr[e]), 0.0, linha)
        if w.sum() <= 0:
            continue
        execucoes.append((e, w / w.sum()))
    if not execucoes:
        raise ValueError("Nenhum rebalanceamento executável")

    retornos = np.zeros(n_dias)
    negociado = np.zeros(n_dias)
    w_antes = np.zeros(n_ativos)  # começa 100% em caixa
    for k, (e, w_alvo) in enumerate(execucoes):
        negociado[e] = np.abs(w_alvo - w_antes).sum()
        fim = execucoes[k + 1][0] if k + 1 < len(execucoes) else n_dias - 1
        if fim > e:
            crescimento = precos_arr[e + 1 : fim + 1] / precos_arr[e]
            crescimento = pd.DataFrame(crescimento).ffill().fillna(1.0).to_numpy()
            valor = crescimento @ w_alvo
            anterior = np.concatenate(([1.0], valor[:-1]))
            retornos[e + 1 : fim + 1] = valor / anterior - 1.0
            w_antes = w_alvo * crescimento[-1] / valor[-1]
        else:
            w_antes = w_alvo.copy()

    inicio = calendario[execucoes[0][0]]
    return Resultado(
        bruto=pd.Series(retornos, index=calendario).loc[inicio:],
        negociado=pd.Series(negociado, index=calendario).loc[inicio:],
        pesos=pd.DataFrame(
            [w for _, w in execucoes],
            index=[calendario[e] for e, _ in execucoes],
            columns=precos.columns,
        ),
        inicio=inicio,
    )


def aplicar_custos(res, custo):
    """Retorno líquido: em cada dia de execução, desconta custo x valor negociado da carteira.

    `custo` é a taxa POR OPERAÇÃO (compra ou venda), em fração: 0,001 = 0,1%.
    O custo sai depois do retorno do dia, que pertence à carteira antiga.
    """
    return (1.0 + res.bruto) * (1.0 - custo * res.negociado) - 1.0


def giro_medio(res):
    """Giro unilateral médio por rebalanceamento (fração da carteira trocada).

    Exclui a primeira compra, que é a montagem inicial e não um giro.
    """
    negociados = res.negociado[res.negociado > 0]
    return 0.5 * negociados.iloc[1:].mean()


def custo_de_equilibrio(res, alvo_anual, periodos=252, maximo=0.05):
    """Custo por operação em que o retorno anualizado líquido cai até `alvo_anual`.

    Devolve NaN se a estratégia já não supera o alvo sem custos, e inf se ainda
    supera com custo `maximo`.
    """
    def liquido(c):
        return metricas.retorno_anualizado(aplicar_custos(res, c), periodos)

    if liquido(0.0) <= alvo_anual:
        return float("nan")
    if liquido(maximo) > alvo_anual:
        return float("inf")
    baixo, alto = 0.0, maximo
    for _ in range(50):
        meio = (baixo + alto) / 2
        if liquido(meio) > alvo_anual:
            baixo = meio
        else:
            alto = meio
    return (baixo + alto) / 2


def tabela(retornos, rf, periodos=252):
    """Métricas da Parte B para várias séries, lado a lado.

    Cada série é alinhada com o CDI pelas datas em comum. O Sharpe do próprio
    CDI não se aplica e fica vazio.
    """
    colunas = {}
    for nome, r in retornos.items():
        alinhado = pd.concat([r.rename("r"), rf.rename("rf")], axis=1, join="inner").dropna()
        resumo = metricas.resumo(r, rf, periodos)
        resumo["retorno_acumulado"] = metricas.retorno_acumulado(alinhado["r"])
        colunas[nome] = resumo
    tab = pd.DataFrame(colunas)
    return tab.loc[
        ["retorno_acumulado", "retorno_anualizado", "volatilidade_anual", "sharpe", "max_drawdown", "n_periodos"]
    ]
