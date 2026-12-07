#!/usr/bin/env python3
"""Modelo diagnóstico do sucesso legislativo: o que se associa a um projeto virar lei?

Unidade: Projeto de Lei Ordinária (PLO) apresentado por vereador na 18ª Legislatura.
Desfecho: virou norma (vínculo matéria->norma das normas coletadas).
Modelo: logística via GEE agrupada por primeiro autor (correlação exchangeable),
porque projetos do mesmo vereador não são independentes.

Variáveis contínuas são padronizadas: cada odds ratio é "por 1 desvio-padrão".

Saída:
  - resultados/base_sucesso.csv
  - resultados/modelo_sucesso.txt
  - resultados/leis_substantivas.txt
"""
import glob
import html
import json
import math
import re
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd
import statsmodels.api as sm
import statsmodels.formula.api as smf

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "dados" / "18-legislatura"
GRAFOS = ROOT / "grafos"
OUT = ROOT / "resultados"

ZELADORIA = {"infraestrutura", "limpeza_urbana", "saneamento", "agua", "iluminacao"}
MIN_PLOS_TEMA = 30

# Lei simbólica: datas, patrimônio imaterial, nomes de rua, títulos, utilidade pública.
SIMBOLICA = re.compile(
    r"patrim[oô]nio|declara|semana|calend[aá]rio|denomin|altera o nome"
    r"|institui.{0,30}\bdia\b|utilidade p[uú]blica|t[ií]tulo de cidad|medalha|comenda|hino|s[ií]mbolo"
    r"|campanha|(janeiro|fevereiro|mar[cç]o|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro)"
    r"\s+(rosa|azul|amarelo|verde|roxo|lil[aá]s|laranja|vermelho|branco|dourado|cinza)",
    re.IGNORECASE,
)
# Revogar lei antiga é limpeza do acervo, não política nova.
REVOGACAO = re.compile(r"\s*revoga", re.IGNORECASE)


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def materias_que_viraram_lei():
    ids = set()
    for f in glob.glob(str(DATA / "normas" / "detalhe" / "*.json")):
        for m in load(f).get("materia") or []:
            ids.add(m.get("@id", "").rstrip("/").split("/")[-1])
    return ids


def presidentes_de_comissao():
    """Vereadores que presidiram alguma comissão em período que toca 2021–2024."""
    ids = set()
    for f in glob.glob(str(DATA / "comissoes" / "[0-9]*.json")):
        for periodo in load(f).get("periodos", []):
            if periodo.get("end", "") < "2021-01-01" or periodo.get("start", "") > "2024-12-31":
                continue
            ids |= {int(m["id"]) for m in periodo.get("items", []) if m.get("cargo") == "Presidente"}
    return ids


def features_autor(nome_id):
    """Uma linha por vereador com as variáveis de nível autor."""
    feats = {f["id"]: f for f in load(GRAFOS / "features_vereador.json")}

    grau_g3 = Counter()
    for e in load(GRAFOS / "G3.json")["edges"]:
        grau_g3[e["source"]] += e["weight"]
        grau_g3[e["target"]] += e["weight"]

    perfil = {}
    for e in load(GRAFOS / "G_temas.json")["edges"]:
        perfil.setdefault(e["source"], Counter())[e["target"].removeprefix("T_")] += e["weight"]

    presidentes = presidentes_de_comissao()

    linhas = []
    for vid, f in feats.items():
        p = perfil.get(vid, Counter())
        total = sum(p.values())
        linhas.append({
            "autor": vid,
            "nome": f["nome"],
            "partido": f["partido"],
            "pct_zeladoria": sum(p[t] for t in ZELADORIA) / total if total else 0.0,
            "presenca": f["taxa_presenca"],
            "log_votos": math.log1p(f["votos"]),
            "coautoria_g3": math.log1p(grau_g3[vid]),
            "presidente_comissao": int(vid in presidentes),
        })
    return pd.DataFrame(linhas)


def montar_base():
    vereadores = load(DATA / "vereadores" / "_index.json")["items"]
    nome_id = {v[k]: v["id"] for v in vereadores for k in ("title", "description") if v.get(k)}
    temas = load(GRAFOS / "temas_materias.json")
    leis = materias_que_viraram_lei()

    linhas = []
    for m in load(DATA / "materias" / "_index.json")["items"]:
        if not m.get("title", "").startswith("Projeto de Lei Ordinária"):
            continue
        autores = [nome_id[a["title"]] for a in m.get("authorship") or [] if a.get("title") in nome_id]
        if not autores:
            continue
        mid = str(m["id"])
        ementa = (m.get("description") or "").strip()
        linhas.append({
            "materia": mid,
            "autor": autores[0],
            "ano": int(m.get("_ano") or m["date"][:4]),
            "coautoria": int(len(autores) >= 2),
            "virou_lei": int(mid in leis),
            "simbolica": int(bool(SIMBOLICA.search(ementa))),
            "revogacao": int(bool(REVOGACAO.match(ementa))),
            **{f"tema_{t}": 1 for t in temas.get(mid, []) if t != "outros"},
        })

    base = pd.DataFrame(linhas).fillna(0)
    tema_cols = [c for c in base if c.startswith("tema_")]
    base[tema_cols] = base[tema_cols].astype(int)

    # Volume de PLOs do autor: quem propõe muito pode ter taxa menor
    base["log_vol_plo"] = np.log(base.groupby("autor")["materia"].transform("count"))
    return base.merge(features_autor(nome_id), on="autor", how="left")


def descritivo(base, tema_cols):
    print(f"PLOs de vereador: {len(base)} | viraram lei: {base.virou_lei.sum()} "
          f"({base.virou_lei.mean():.1%}) | autores: {base.autor.nunique()}\n")

    print("Taxa por ano de apresentação (2024 tem pouco tempo de tramitação):")
    for ano, g in base.groupby("ano"):
        print(f"  {ano}: {g.virou_lei.mean():6.1%}  (n={len(g)})")

    print("\nTaxa por tema (um PLO pode ter vários):")
    for col in sorted(tema_cols, key=lambda c: -base[base[c] == 1].virou_lei.mean()):
        g = base[base[col] == 1]
        print(f"  {col.removeprefix('tema_'):22s} {g.virou_lei.mean():6.1%}  (n={len(g)})")
    sem = base[base[tema_cols].sum(axis=1) == 0]
    print(f"  {'(sem tema)':22s} {sem.virou_lei.mean():6.1%}  (n={len(sem)})")


def ajustar(df, termos, continuas):
    """GEE logit agrupado por autor; contínuas padronizadas (OR por 1 DP)."""
    df = df.copy()
    df[continuas] = (df[continuas] - df[continuas].mean()) / df[continuas].std()

    formula = "virou_lei ~ " + " + ".join(termos + continuas)
    modelo = smf.gee(formula, groups="autor", data=df,
                     family=sm.families.Binomial(),
                     cov_struct=sm.cov_struct.Exchangeable()).fit()

    ci = modelo.conf_int()
    tabela = pd.DataFrame({
        "OR": np.exp(modelo.params),
        "IC95_inf": np.exp(ci[0]),
        "IC95_sup": np.exp(ci[1]),
        "p": modelo.pvalues,
    }).drop(index="Intercept").sort_values("OR", ascending=False)
    return modelo, tabela


def reportar(titulo, modelo, tabela, arquivo):
    print(f"\n{titulo}. OR > 1 = mais chance de virar lei:\n")
    with pd.option_context("display.float_format", "{:.3f}".format, "display.width", 120):
        print(tabela.to_string())
    print(f"\nCorrelação intra-autor estimada: {modelo.cov_struct.dep_params:.3f}")
    (OUT / arquivo).write_text(
        str(modelo.summary()) + "\n\nOdds ratios:\n" + tabela.to_string(), encoding="utf-8"
    )


def listar_leis_substantivas(sub):
    """Lista, por autor, os PLOs substantivos que viraram lei, para conferência manual."""
    materias = {str(m["id"]): m for m in load(DATA / "materias" / "_index.json")["items"]}
    temas = load(GRAFOS / "temas_materias.json")
    leis = sub[sub.virou_lei == 1]
    n_sub = sub.groupby("autor").size()
    L = [f"Leis substantivas: PLOs de vereador apresentados em 2021–2023 que viraram norma ({len(leis)})",
         "Fonte: resultados/base_sucesso.csv (simbolica=0, revogacao=0, ano<=2023, virou_lei=1)"]
    nome = dict(zip(leis.autor, leis.nome))
    for autor, n in sorted(Counter(leis.autor).items(), key=lambda x: (-x[1], nome[x[0]])):
        g = leis[leis.autor == autor]
        L.append(f"\n== {g.nome.iloc[0]} ({g.partido.iloc[0]}): {n} lei(s) de {n_sub[autor]} PLOs substantivos")
        for mid in g.materia:
            m = materias[mid]
            ts = [t for t in temas.get(mid, []) if t != "outros"]
            L.append(f"- {m['title']} [{', '.join(ts) or 'sem tema'}]")
            autores = [a["title"] for a in m.get("authorship") or []]
            if len(autores) > 1:
                L.append(f"  autores: {', '.join(autores)}")
            ementa = html.unescape(html.unescape(m.get("description") or ""))  # vem escapada duas vezes
            L.append(f"  {' '.join(ementa.split())}")
    (OUT / "leis_substantivas.txt").write_text("\n".join(L) + "\n", encoding="utf-8")


def main():
    base = montar_base()
    tema_cols = [c for c in base if c.startswith("tema_") and base[c].sum() >= MIN_PLOS_TEMA]
    base = base.drop(columns=[c for c in base if c.startswith("tema_") and c not in tema_cols])
    OUT.mkdir(exist_ok=True)
    base.to_csv(OUT / "base_sucesso.csv", index=False)

    descritivo(base, tema_cols)

    # Modelo 1: todos os PLOs, com temas
    modelo, tabela = ajustar(
        base,
        termos=tema_cols + ["coautoria", "presidente_comissao", "C(ano)"],
        continuas=["pct_zeladoria", "presenca", "log_votos", "coautoria_g3", "log_vol_plo"],
    )
    reportar("Modelo 1: todos os PLOs (GEE logit, agrupado por autor)",
             modelo, tabela, "modelo_sucesso.txt")

    # Modelo 2: só leis substantivas. Sai simbólica, revogação e 2024 (censura:
    # pouco tempo de tramitação). Poucos eventos -> poucas variáveis.
    print("\nSimbólica vs. substantiva:")
    for nome, g in base.groupby(base.simbolica.map({1: "simbólica", 0: "substantiva"})):
        print(f"  {nome:12s} {g.virou_lei.mean():6.1%}  ({g.virou_lei.sum()}/{len(g)})")

    sub = base[(base.simbolica == 0) & (base.revogacao == 0) & (base.ano <= 2023)]
    print(f"\nBase substantiva 2021–2023: {len(sub)} PLOs, {sub.virou_lei.sum()} viraram lei, "
          f"{sub.autor.nunique()} autores")
    modelo, tabela = ajustar(
        sub,
        termos=["presidente_comissao", "C(ano)"],
        continuas=["presenca", "coautoria_g3", "log_vol_plo"],
    )
    reportar("Modelo 2: PLOs substantivos 2021–2023", modelo, tabela, "modelo_substantivo.txt")
    listar_leis_substantivas(sub)

    # Sensibilidade: poucos autores sem nenhuma coautoria concentram muitas leis
    # substantivas e puxam os efeitos de presença e coautoria_g3.
    isolados = sub[sub.coautoria_g3 == 0]
    print(f"\nSensibilidade: sem os {isolados.autor.nunique()} autores sem coautoria "
          f"({isolados.virou_lei.sum()} das {sub.virou_lei.sum()} leis: "
          f"{', '.join(isolados.nome.unique())}):")
    modelo, tabela = ajustar(
        sub[sub.coautoria_g3 > 0],
        termos=["presidente_comissao", "C(ano)"],
        continuas=["presenca", "coautoria_g3", "log_vol_plo"],
    )
    reportar("Modelo 2b: substantivos sem autores isolados", modelo, tabela,
             "modelo_substantivo_sensibilidade.txt")
    print(f"\nArquivos em: {OUT}")


if __name__ == "__main__":
    main()
