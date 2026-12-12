"""Roda as Partes E e F: backtest das carteiras, sem custos e com custos.

Pré-requisitos: rodar_parte_ab.py e rodar_parte_cd.py (geram os arquivos em data/).
Execute da raiz do projeto:  python rodar_parte_ef.py
"""
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

from src import backtest, config, fatores, metricas

RAIZ = Path(__file__).resolve().parent
DATA = RAIZ / "data"
DOCS = RAIZ / "docs"
DOCS.mkdir(exist_ok=True)

arquivos = {
    "adj_close": "adj_close.parquet",
    "elig": "universo_representantes.parquet",
    "momento": "sinal_momento.parquet",
    "vol": "sinal_vol.parquet",
    "ibov": "ibov.parquet",
    "cdi": "cdi.parquet",
}
faltando = [a for a in arquivos.values() if not (DATA / a).exists()]
if faltando:
    raise SystemExit(f"Faltam arquivos em data/: {faltando}. Rode antes rodar_parte_ab.py e rodar_parte_cd.py.")

adj = pd.read_parquet(DATA / arquivos["adj_close"]).ffill()
elig = pd.read_parquet(DATA / arquivos["elig"])
mom = pd.read_parquet(DATA / arquivos["momento"])
vol = pd.read_parquet(DATA / arquivos["vol"])
ibov = pd.read_parquet(DATA / arquivos["ibov"])["ibov"]
rf = pd.read_parquet(DATA / arquivos["cdi"])["cdi"]

# ------------------------------------------------------------ seleções
# Todas as carteiras usam a MESMA base: empresas elegíveis com os dois sinais válidos
# e pelo menos MIN_ACOES por data. Assim as comparações são justas.
base = elig & mom.notna() & vol.notna()
base.loc[base.sum(axis=1) < config.MIN_ACOES] = False

q_mom = fatores.quintis(mom, base, True, config.N_QUANTIS, config.MIN_ACOES)
q_vol = fatores.quintis(vol, base, False, config.N_QUANTIS, config.MIN_ACOES)
q_comb = fatores.quintis(
    fatores.score_combinado(mom, vol, base), base, True, config.N_QUANTIS, config.MIN_ACOES
)
selecoes = {
    "Momento": q_mom == 1,
    "Baixa volatilidade": q_vol == 1,
    "Combinada": q_comb == 1,
    "Média das elegíveis": base,
}
primeira = max(s.any(axis=1).idxmax() for s in selecoes.values())
selecoes = {nome: s.loc[primeira:] for nome, s in selecoes.items()}
print(f"Primeiro sinal válido (as quatro carteiras): {primeira:%d/%m/%Y}")

resultados = {nome: backtest.simular(adj, backtest.pesos_iguais(s)) for nome, s in selecoes.items()}
inicio = max(r.inicio for r in resultados.values())
print(f"Primeira compra: {inicio:%d/%m/%Y}; rebalanceamentos: "
      f"{ {n: len(r.pesos) for n, r in resultados.items()} }")
print("Ações por carteira (média): " + ", ".join(
    f"{n}: {(r.pesos > 0).sum(axis=1).mean():.0f}" for n, r in resultados.items()))

r_ibov = ibov.pct_change(fill_method=None).loc[inicio:]
rf_per = rf.loc[inicio:]


def com_benchmarks(series):
    saida = dict(series)
    saida["Ibovespa (preço)"] = r_ibov
    saida["CDI"] = rf_per
    return saida


def mostrar(titulo, tab):
    print(f"\n=== {titulo} (frações: 0,10 = 10%) ===")
    tab = tab.copy()
    if "CDI" in tab.columns:
        tab.loc["sharpe", "CDI"] = float("nan")
    print(tab.round(4).to_string())


# =============================== PARTE E: sem custos ===============================
brutos = {n: r.bruto.loc[inicio:] for n, r in resultados.items()}
tab_e = backtest.tabela(com_benchmarks(brutos), rf_per)
mostrar("PARTE E: sem custos", tab_e)

suspeitas = [n for n in brutos if tab_e.loc["sharpe", n] > config.SHARPE_SUSPEITO]
if suspeitas:
    print(f"\n!!! ATENÇÃO: Sharpe acima de {config.SHARPE_SUSPEITO} em {suspeitas}. "
          "Isso é raro em estratégias simples de ações: confira dados, vazamento e testes antes de acreditar.")

print("\n=== Quintis (sem custos): o fator separa bons de maus? ===")
for nome_fator, q in (("MOMENTO", q_mom), ("BAIXA VOLATILIDADE", q_vol)):
    linhas = {}
    for g in range(1, config.N_QUANTIS + 1):
        r = backtest.simular(adj, backtest.pesos_iguais(q.loc[primeira:] == g)).bruto.loc[inicio:]
        linhas[f"quintil {g}"] = backtest.tabela({"x": r}, rf_per)["x"]
    print(f"\n{nome_fator} (quintil 1 = melhor no fator)")
    print(pd.DataFrame(linhas).T[["retorno_anualizado", "volatilidade_anual", "sharpe", "max_drawdown"]]
          .round(4).to_string())

print("\n=== Quanto as carteiras se repetem (fração média das ações em comum) ===")
print(f"Momento vs baixa volatilidade: {fatores.sobreposicao(selecoes['Momento'], selecoes['Baixa volatilidade']):.2f}")
print(f"Combinada vs momento:          {fatores.sobreposicao(selecoes['Combinada'], selecoes['Momento']):.2f}")
print(f"Combinada vs baixa volatilidade: {fatores.sobreposicao(selecoes['Combinada'], selecoes['Baixa volatilidade']):.2f}")

# =============================== PARTE F: custos ===============================
liquidos = {n: backtest.aplicar_custos(r, config.CUSTO_PADRAO).loc[inicio:] for n, r in resultados.items()}
tab_f = backtest.tabela(com_benchmarks(liquidos), rf_per)
mostrar(f"PARTE F: com custo de {config.CUSTO_PADRAO:.2%} por operação", tab_f)

cdi_anual = metricas.retorno_anualizado(rf_per)
linhas = {}
for nome, r in resultados.items():
    linhas[nome] = {
        "giro_unilateral_mensal": backtest.giro_medio(r),
        "retorno_anual_sem_custo": tab_e.loc["retorno_anualizado", nome],
        "retorno_anual_com_custo": tab_f.loc["retorno_anualizado", nome],
        "queda_por_custos_ao_ano": tab_e.loc["retorno_anualizado", nome] - tab_f.loc["retorno_anualizado", nome],
        "custo_que_iguala_ao_CDI": backtest.custo_de_equilibrio(r, cdi_anual),
    }
print("\n=== Giro e efeito dos custos ===")
print(pd.DataFrame(linhas).T.round(4).to_string())
print("(custo_que_iguala_ao_CDI: custo por operação em que o retorno líquido cai ao do CDI; "
      "nan = já não supera o CDI sem custos)")

grade = config.GRADE_CUSTOS
ret_custo = pd.DataFrame(
    {nome: [metricas.retorno_anualizado(backtest.aplicar_custos(r, c).loc[inicio:]) for c in grade]
     for nome, r in resultados.items()}, index=[f"{c:.2%}" for c in grade])
sharpe_custo = pd.DataFrame(
    {nome: [metricas.sharpe(backtest.aplicar_custos(r, c).loc[inicio:], rf_per.reindex(r.bruto.loc[inicio:].index)) for c in grade]
     for nome, r in resultados.items()}, index=[f"{c:.2%}" for c in grade])
print("\n=== Retorno anualizado por nível de custo (por operação) ===")
print(ret_custo.round(4).to_string())
print("\n=== Sharpe por nível de custo ===")
print(sharpe_custo.round(3).to_string())
print(f"\nPara referência: CDI = {cdi_anual:.4f} ao ano; Ibovespa (preço) = {tab_e.loc['retorno_anualizado', 'Ibovespa (preço)']:.4f}")


# =============================== gráficos ===============================
def plotar(series, titulo, caminho):
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(10, 8), sharex=True)
    for nome, r in series.items():
        capital = (1 + r.dropna()).cumprod()
        ax1.plot(capital.index, capital.values, label=nome)
        dd = metricas.serie_drawdown(r)
        ax2.plot(dd.index, dd.values, label=nome)
    ax1.set_yscale("log")
    ax1.set_title(titulo)
    ax1.set_ylabel("R$ 1 investido (escala log)")
    ax2.set_ylabel("Queda desde o pico")
    ax1.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(caminho, dpi=130)
    plt.close(fig)


plotar(com_benchmarks(brutos), "Parte E: sem custos", DOCS / "curva_capital_sem_custos.png")
plotar(com_benchmarks(liquidos), f"Parte F: custo de {config.CUSTO_PADRAO:.2%} por operação",
       DOCS / "curva_capital_com_custos.png")
print("\nGráficos salvos em docs/curva_capital_sem_custos.png e docs/curva_capital_com_custos.png")

tab_e.to_csv(DATA / "resultados_sem_custos.csv")
tab_f.to_csv(DATA / "resultados_com_custos.csv")
pd.DataFrame(linhas).T.to_csv(DATA / "giro_e_custos.csv")
ret_custo.to_csv(DATA / "retorno_por_custo.csv")
sharpe_custo.to_csv(DATA / "sharpe_por_custo.csv")
print("Partes E e F concluídas. Rode também:  python -m pytest -v")
