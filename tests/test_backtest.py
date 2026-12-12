"""Testes das Partes E e F. Rode da raiz do projeto:  python -m pytest -v"""
import numpy as np
import pandas as pd
import pytest

from src import backtest, metricas

CAL = pd.bdate_range("2020-01-01", periods=120)


def _precos(colunas, n=120, fim=None):
    """Preços parados em 100; `fim` é um dict ticker -> lista de (posição, novo preço)."""
    df = pd.DataFrame(100.0, index=CAL[:n], columns=colunas)
    for ticker, alteracoes in (fim or {}).items():
        for pos, valor in alteracoes:
            df.iloc[pos:, df.columns.get_loc(ticker)] = valor
    return df


def _pesos(precos, linhas):
    """linhas: dict posição_do_sinal -> dict ticker -> peso"""
    return pd.DataFrame(
        {pos: pd.Series(w) for pos, w in linhas.items()}
    ).T.reindex(columns=precos.columns).fillna(0.0).set_axis(
        [precos.index[p] for p in linhas], axis=0
    )


def test_buy_and_hold_bate_com_a_conta_manual():
    # A sobe 10% no dia 12 e mais 10% no dia 13; B fica parado. Sinal no dia 10, compra no 11.
    p = _precos(["A", "B"], fim={"A": [(12, 110.0), (13, 121.0)]})
    res = backtest.simular(p, _pesos(p, {10: {"A": 0.5, "B": 0.5}}))
    assert res.inicio == CAL[11]
    assert res.bruto.loc[CAL[12]] == pytest.approx(0.05)                 # 0,5*1,10 + 0,5*1 = 1,05
    assert res.bruto.loc[CAL[13]] == pytest.approx(1.105 / 1.05 - 1)     # pesos derivam, sem rebalancear


def test_salto_no_dia_da_compra_nao_entra_no_retorno():
    # A salta 50% exatamente no dia da execução (11) e depois fica parada.
    p = _precos(["A", "B"], fim={"A": [(11, 150.0)]})
    res = backtest.simular(p, _pesos(p, {10: {"A": 0.5, "B": 0.5}}))
    assert res.bruto.abs().max() == pytest.approx(0.0)


def test_salto_depois_da_compra_entra_no_retorno():
    p = _precos(["A", "B"], fim={"A": [(12, 150.0)]})
    res = backtest.simular(p, _pesos(p, {10: {"A": 0.5, "B": 0.5}}))
    assert res.bruto.loc[CAL[12]] == pytest.approx(0.25)


def test_execucao_e_no_pregao_seguinte_ao_sinal():
    p = _precos(["A", "B"])
    res = backtest.simular(p, _pesos(p, {10: {"A": 1.0}, 30: {"B": 1.0}}))
    assert list(res.pesos.index) == [CAL[11], CAL[31]]
    assert res.bruto.index[0] == CAL[11]


def test_sinal_no_ultimo_pregao_e_ignorado():
    p = _precos(["A", "B"])
    res = backtest.simular(p, _pesos(p, {10: {"A": 1.0}, len(CAL) - 1: {"B": 1.0}}))
    assert len(res.pesos) == 1


def test_primeira_compra_e_giro_com_custo():
    p = _precos([f"T{i}" for i in range(13)])
    primeiro = {f"T{i}": 0.1 for i in range(10)}                                  # T0..T9
    segundo = {f"T{i}": 0.1 for i in list(range(7)) + [10, 11, 12]}               # saem T7..T9, entram T10..T12
    res = backtest.simular(p, _pesos(p, {10: primeiro, 30: segundo}))
    assert res.negociado.loc[CAL[11]] == pytest.approx(1.0)                       # montagem: compra 100%
    assert res.negociado.loc[CAL[31]] == pytest.approx(0.6)                       # vende 30% e compra 30%
    assert backtest.giro_medio(res) == pytest.approx(0.3)                         # giro unilateral
    liquido = backtest.aplicar_custos(res, 0.001)
    assert liquido.loc[CAL[11]] == pytest.approx(-0.001)                          # custo da montagem
    assert liquido.loc[CAL[31]] == pytest.approx(-0.0006)                         # 0,1% x 0,6


def test_deriva_dos_pesos_gera_giro_extra_mesmo_sem_trocar_ninguem():
    # A dobra entre as duas compras; selecionamos as mesmas ações e voltamos ao peso igual.
    p = _precos(["A", "B"], fim={"A": [(15, 200.0)]})
    res = backtest.simular(p, _pesos(p, {10: {"A": 0.5, "B": 0.5}, 40: {"A": 0.5, "B": 0.5}}))
    # antes de rebalancear: A = 2/3, B = 1/3  ->  |0,5-2/3| + |0,5-1/3| = 1/3
    assert res.negociado.loc[CAL[41]] == pytest.approx(1 / 3)
    assert backtest.giro_medio(res) == pytest.approx(1 / 6)


def test_custo_maior_reduz_o_retorno():
    rng = np.random.default_rng(3)
    cols = [f"T{i}" for i in range(12)]
    p = pd.DataFrame(
        100 * np.cumprod(1 + rng.normal(0.0005, 0.01, size=(120, 12)), axis=0),
        index=CAL, columns=cols,
    )
    linhas = {10: {c: 1 / 4 for c in cols[:4]}, 40: {c: 1 / 4 for c in cols[4:8]}, 70: {c: 1 / 4 for c in cols[8:]}}
    res = backtest.simular(p, _pesos(p, linhas))
    final = lambda c: (1 + backtest.aplicar_custos(res, c)).prod()
    assert (1 + res.bruto).prod() == pytest.approx(final(0.0))
    assert final(0.0) > final(0.001) > final(0.005)


def test_sem_preco_no_dia_da_compra_renormaliza_os_pesos():
    p = _precos(["A", "B", "C"])
    p.iloc[:12, p.columns.get_loc("C")] = np.nan                                   # C ainda não tem preço no dia 11
    res = backtest.simular(p, _pesos(p, {10: {"A": 1 / 3, "B": 1 / 3, "C": 1 / 3}}))
    linha = res.pesos.iloc[0]
    assert linha["C"] == 0.0 and linha["A"] == pytest.approx(0.5) and linha.sum() == pytest.approx(1.0)


def test_linha_sem_acoes_mantem_a_carteira():
    p = _precos(["A", "B"])
    pesos = _pesos(p, {10: {"A": 1.0}, 30: {"A": 0.0}, 50: {"B": 1.0}})
    res = backtest.simular(p, pesos)
    assert list(res.pesos.index) == [CAL[11], CAL[51]]


def test_custo_de_equilibrio():
    rng = np.random.default_rng(5)
    cols = [f"T{i}" for i in range(10)]
    p = pd.DataFrame(
        100 * np.cumprod(1 + rng.normal(0.0010, 0.01, size=(120, 10)), axis=0),
        index=CAL, columns=cols,
    )
    linhas = {pos: {c: 1 / 5 for c in cols[(i % 2) * 5 : (i % 2) * 5 + 5]} for i, pos in enumerate(range(10, 110, 20))}
    res = backtest.simular(p, _pesos(p, linhas))
    alvo = metricas.retorno_anualizado(backtest.aplicar_custos(res, 0.0)) - 0.05
    c = backtest.custo_de_equilibrio(res, alvo)
    assert 0 < c < 0.05
    assert metricas.retorno_anualizado(backtest.aplicar_custos(res, c)) == pytest.approx(alvo, abs=1e-6)
    assert np.isnan(backtest.custo_de_equilibrio(res, 10.0))                      # alvo impossível


def test_pesos_iguais():
    sel = pd.DataFrame([[True, True, False, False], [False] * 4], columns=list("ABCD"), index=[0, 1])
    pesos = backtest.pesos_iguais(sel)
    assert pesos.loc[0].tolist() == [0.5, 0.5, 0.0, 0.0]
    assert pesos.loc[1].sum() == 0.0
