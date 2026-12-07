#!/usr/bin/env python3
"""Teaser de link prediction: prever novas parcerias de coautoria.

Pergunta: com o que se sabe até 2022, dá para prever quais pares de vereadores
vão coassinar um projeto pela primeira vez em 2023–2024?

Desenho (sem vazamento temporal):
  - Coautoria "real": matérias com 2 a 5 vereadores autores. Projetos com 6+
    autores são adesão em massa e viram só uma feature (co-assinatura em massa).
  - Treino: tudo até 2022-12-31. Teste: pares que coassinam pela 1ª vez em 2023–2024.
  - Candidatos: pares de vereadores ativos (autores) nos dois períodos que não
    coassinaram em grupo pequeno até 2022.
  - Cada preditor é um score; métrica AUC-ROC e precisão média (AP), com IC 95%
    por bootstrap sobre os pares.
  - node2vec é retreinado só com matérias até 2022 (grafo Vereador–Matéria–Tema).

Saída: resultados/predicao_coautoria.txt
"""
import glob
import json
import pickle
import random
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path

import networkx as nx
import numpy as np
from sklearn.metrics import average_precision_score, roc_auc_score

import node2vec_autoria as n2v

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "dados" / "18-legislatura"
GRAFOS = ROOT / "grafos"
OUT = ROOT / "resultados"

CORTE = "2022-12-31"
MAX_AUTORES = 5
N_BOOT = 1000
SEED = 42
# Word2Vec só é determinístico com 1 worker; a variação entre seeds entra no resultado.
SEEDS_NODE2VEC = [42, 7, 123, 2024, 31]


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def par(a, b):
    return (a, b) if a < b else (b, a)


def ler_materias():
    vereadores = load(DATA / "vereadores" / "_index.json")["items"]
    nome_id = {v[k]: v["id"] for v in vereadores for k in ("title", "description") if v.get(k)}
    materias = []
    for m in load(DATA / "materias" / "_index.json")["items"]:
        autores = sorted({nome_id[a["title"]] for a in m.get("authorship") or []
                          if a.get("title") in nome_id})
        if autores:
            materias.append({"id": str(m["id"]), "data": m["date"][:10], "autores": autores})
    return materias


def partido_na_data(data):
    partido = {}
    for f in glob.glob(str(DATA / "vereadores" / "[0-9]*.json")):
        d = load(f)
        for fil in d.get("filiacoes") or []:
            fim = fil.get("data_desfiliacao") or "9999"
            if fil.get("data_filiacao", "") <= data < fim:
                partido[int(d["id"])] = fil["token"]
    return partido


def comissoes_ate(data):
    membros = defaultdict(set)
    for f in glob.glob(str(DATA / "comissoes" / "[0-9]*.json")):
        c = load(f)
        for p in c.get("periodos", []):
            if p.get("start", "") <= data and p.get("end", "") >= "2021-01-01":
                for m in p.get("items", []):
                    membros[int(m["id"])].add(c.get("id", f))
    return membros


def perfil_tematico(treino):
    temas = load(GRAFOS / "temas_materias.json")
    perfil = defaultdict(Counter)
    for m in treino:
        for t in temas.get(m["id"], []):
            if t != "outros":
                for a in m["autores"]:
                    perfil[a][t] += 1
    todos = sorted({t for p in perfil.values() for t in p})
    vetor = {v: np.array([p[t] for t in todos], float) for v, p in perfil.items()}
    return {v: x / np.linalg.norm(x) for v, x in vetor.items() if x.any()}


def node2vec_treino(seed):
    """Re-treina o node2vec do G4 + temas só com matérias até o corte."""
    G = pickle.load(open(GRAFOS / "G4.pkl", "rb"))
    futuras = [n for n, d in G.nodes(data=True)
               if d.get("tipo") == "Materia" and d.get("date", "") > CORTE]
    G.remove_nodes_from(futuras)
    n2v.adicionar_temas(G)
    G.remove_nodes_from([n for n in list(G) if G.degree(n) == 0])
    print(f"  node2vec seed={seed}: {G.number_of_nodes()} nós, {G.number_of_edges()} arestas")
    n2v.SEED, n2v.WORKERS = seed, 1
    modelo = n2v.run_node2vec(G)
    return {int(k): modelo.wv[k] / np.linalg.norm(modelo.wv[k])
            for k in modelo.wv.index_to_key if k.isdigit()}


def montar_pares(materias):
    treino = [m for m in materias if m["data"] <= CORTE]
    teste = [m for m in materias if m["data"] > CORTE]

    ativos = {a for m in treino for a in m["autores"]} & {a for m in teste for a in m["autores"]}

    G = nx.Graph()
    G.add_nodes_from(ativos)
    massa = Counter()
    for m in treino:
        n = len(m["autores"])
        for a, b in combinations(m["autores"], 2):
            if 2 <= n <= MAX_AUTORES:
                G.add_edge(a, b)
            elif n > MAX_AUTORES:
                massa[par(a, b)] += 1

    novos = {par(a, b) for m in teste if 2 <= len(m["autores"]) <= MAX_AUTORES
             for a, b in combinations(m["autores"], 2)}

    candidatos = [par(a, b) for a, b in combinations(sorted(ativos), 2)
                  if a in G and b in G and not G.has_edge(a, b)]
    y = np.array([int(p in novos) for p in candidatos])
    return treino, G, massa, candidatos, y


def scores(treino, G, massa, candidatos):
    partido = partido_na_data(CORTE)
    comissoes = comissoes_ate(CORTE)
    perfil = perfil_tematico(treino)

    def cos(d, a, b):
        return float(d[a] @ d[b]) if a in d and b in d else 0.0

    aa = {par(a, b): s for a, b, s in nx.adamic_adar_index(G, candidatos)}
    return {
        "Vizinhos em comum": [len(list(nx.common_neighbors(G, a, b))) for a, b in candidatos],
        "Adamic-Adar": [aa[p] for p in candidatos],
        "Co-assinatura em massa (6+)": [massa[p] for p in candidatos],
        "Mesmo partido em 2022": [int(partido.get(a) is not None and partido.get(a) == partido.get(b))
                                  for a, b in candidatos],
        "Comissão em comum": [len(comissoes[a] & comissoes[b]) for a, b in candidatos],
        "Perfil temático (cosseno)": [cos(perfil, a, b) for a, b in candidatos],
    } | {
        f"node2vec seed={seed}": [cos(emb, a, b) for a, b in candidatos]
        for seed in SEEDS_NODE2VEC
        for emb in [node2vec_treino(seed)]
    }


def avaliar(y, s, rng):
    s = np.asarray(s, float)
    auc, ap = roc_auc_score(y, s), average_precision_score(y, s)
    boot_auc, boot_ap = [], []
    idx = np.arange(len(y))
    for _ in range(N_BOOT):
        b = rng.choice(idx, len(idx))
        if y[b].min() == y[b].max():
            continue
        boot_auc.append(roc_auc_score(y[b], s[b]))
        boot_ap.append(average_precision_score(y[b], s[b]))
    q = lambda xs: np.percentile(xs, [2.5, 97.5])
    return auc, q(boot_auc), ap, q(boot_ap)


def main():
    random.seed(SEED)
    rng = np.random.default_rng(SEED)

    materias = ler_materias()
    treino, G, massa, candidatos, y = montar_pares(materias)
    linhas = [
        f"Vereadores ativos nos dois períodos: {G.number_of_nodes()}",
        f"Pares com coautoria (2–{MAX_AUTORES} autores) até 2022: {G.number_of_edges()}",
        f"Pares candidatos: {len(candidatos)} | novos em 2023–2024: {y.sum()} "
        f"(taxa de base = AP do acaso: {y.mean():.3f})",
        "",
    ]
    for l in linhas:
        print(l)

    print("Calculando preditores...")
    tabela, aucs_n2v = [], []
    for nome, s in scores(treino, G, massa, candidatos).items():
        auc, ic_auc, ap, ic_ap = avaliar(y, s, rng)
        if nome.startswith("node2vec"):
            aucs_n2v.append(auc)
        tabela.append(f"{nome:30s} AUC {auc:.3f} [{ic_auc[0]:.3f}–{ic_auc[1]:.3f}]   "
                      f"AP {ap:.3f} [{ic_ap[0]:.3f}–{ic_ap[1]:.3f}]")

    tabela.append(f"\nnode2vec entre seeds: AUC média {np.mean(aucs_n2v):.3f}, "
                  f"mín {min(aucs_n2v):.3f}, máx {max(aucs_n2v):.3f}")
    positivos = [p for p, yy in zip(candidatos, y) if yy]
    partido = partido_na_data(CORTE)
    mesmo = sum(partido.get(a) == partido.get(b) for a, b in positivos)
    tabela.append(f"Pares novos do mesmo partido (em 2022): {mesmo} de {len(positivos)}")

    cab = "\nPreditor                       AUC-ROC (IC 95%)        Precisão média (IC 95%)"
    texto = "\n".join(linhas + [cab] + tabela)
    print(cab)
    print("\n".join(tabela))

    OUT.mkdir(exist_ok=True)
    (OUT / "predicao_coautoria.txt").write_text(texto + "\n", encoding="utf-8")
    print(f"\nSalvo em {OUT / 'predicao_coautoria.txt'}")


if __name__ == "__main__":
    main()
