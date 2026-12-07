#!/usr/bin/env python3
"""Validação manual do classificador de lei simbólica.

Dois passos:

  python scripts/validacao_simbolica.py amostra
      Sorteia N_POR_ESTRATO PLOs de cada classe prevista (simbólica e
      substantiva), embaralha e grava uma planilha CEGA (sem a previsão) para
      dois codificadores, mais um gabarito separado.

  python scripts/validacao_simbolica.py avaliar
      Lê a planilha preenchida e calcula a concordância entre codificadores
      (kappa de Cohen), a precisão por classe e a sensibilidade (recall)
      ponderada pelo tamanho de cada estrato.

Regras de codificação: docs/codebook-lei-simbolica.md
"""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import cohen_kappa_score

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "dados" / "18-legislatura"
PASTA = ROOT / "resultados" / "validacao"
AMOSTRA = PASTA / "amostra_lei_simbolica.csv"
GABARITO = PASTA / "gabarito_lei_simbolica.csv"

N_POR_ESTRATO = 100
SEED = 42
CODIGOS = {"S": 1, "N": 0}


def sortear():
    base = pd.read_csv(ROOT / "resultados" / "base_sucesso.csv", dtype={"materia": str})
    materias = {str(m["id"]): m for m in
                json.loads((DATA / "materias" / "_index.json").read_text(encoding="utf-8"))["items"]}

    estratos = [g.sample(min(N_POR_ESTRATO, len(g)), random_state=SEED)
                for _, g in base.groupby("simbolica")]
    amostra = pd.concat(estratos).sample(frac=1, random_state=SEED).reset_index(drop=True)

    PASTA.mkdir(parents=True, exist_ok=True)
    pd.DataFrame({
        "ordem": range(1, len(amostra) + 1),
        "materia": amostra.materia,
        "projeto": amostra.materia.map(lambda i: materias[i]["title"]),
        "ementa": amostra.materia.map(lambda i: " ".join((materias[i].get("description") or "").split())),
        "cod1_simbolica": "",
        "cod2_simbolica": "",
        "consenso": "",
        "duvida": "",
        "obs": "",
    }).to_csv(AMOSTRA, index=False)
    amostra[["materia", "simbolica", "virou_lei", "ano"]].to_csv(GABARITO, index=False)

    tamanhos = base.simbolica.value_counts().to_dict()
    print(f"Amostra: {len(amostra)} PLOs ({N_POR_ESTRATO} por classe prevista; "
          f"universo: {tamanhos.get(1, 0)} simbólicas, {tamanhos.get(0, 0)} substantivas)")
    print(f"Planilha cega: {AMOSTRA}\nGabarito (não abrir antes de codificar): {GABARITO}")


def avaliar():
    cod = pd.read_csv(AMOSTRA, dtype={"materia": str})
    gab = pd.read_csv(GABARITO, dtype={"materia": str})
    base = pd.read_csv(ROOT / "resultados" / "base_sucesso.csv")
    df = cod.merge(gab, on="materia")

    for c in ("cod1_simbolica", "cod2_simbolica", "consenso"):
        df[c] = df[c].astype(str).str.strip().str.upper().map(CODIGOS)

    duplos = df.dropna(subset=["cod1_simbolica", "cod2_simbolica"])
    if len(duplos):
        kappa = cohen_kappa_score(duplos.cod1_simbolica, duplos.cod2_simbolica)
        discord = (duplos.cod1_simbolica != duplos.cod2_simbolica).sum()
        print(f"Codificação dupla: {len(duplos)} | discordâncias: {discord} | kappa de Cohen: {kappa:.3f}")

    # Verdade = consenso; na falta dele, a codificação quando os dois concordam
    concordam = df.cod1_simbolica == df.cod2_simbolica
    df["verdade"] = df.consenso.fillna(df.cod1_simbolica.where(concordam))
    falta = df.verdade.isna().sum()
    if falta:
        print(f"Atenção: {falta} itens sem consenso ficaram de fora")
    df = df.dropna(subset=["verdade"])

    # Precisão por classe prevista: estimada direto em cada estrato
    print("\nPrecisão por classe prevista:")
    prec = {}
    for classe, nome in ((1, "simbólica"), (0, "substantiva")):
        g = df[df.simbolica == classe]
        prec[classe] = (g.verdade == classe).mean()
        print(f"  {nome:12s} {prec[classe]:.1%}  (n={len(g)})")

    # Sensibilidade: pondera cada estrato pelo seu tamanho no universo
    n_prev = base.simbolica.value_counts()
    verdadeiras_simb = {c: n_prev[c] * (df[df.simbolica == c].verdade == 1).mean() for c in (0, 1)}
    recall = verdadeiras_simb[1] / sum(verdadeiras_simb.values())
    print(f"\nSensibilidade estimada para simbólica: {recall:.1%}")
    print(f"Simbólicas reais estimadas no universo: {sum(verdadeiras_simb.values()):.0f} "
          f"(o classificador marcou {n_prev[1]})")

    print("\nTaxa de aprovação por classe REAL (na amostra):")
    for classe, nome in ((1, "simbólica"), (0, "substantiva")):
        g = df[df.verdade == classe]
        print(f"  {nome:12s} {g.virou_lei.mean():.1%}  (n={len(g)})")

    erros = df[df.verdade != df.simbolica]
    if len(erros):
        print(f"\nErros do classificador ({len(erros)}):")
        for _, r in erros.iterrows():
            previsto = "simbólica" if r.simbolica else "substantiva"
            print(f"  [{previsto} -> {'simbólica' if r.verdade else 'substantiva'}] {r.ementa[:110]}")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("passo", choices=["amostra", "avaliar"])
    args = parser.parse_args()
    sortear() if args.passo == "amostra" else avaliar()


if __name__ == "__main__":
    main()
