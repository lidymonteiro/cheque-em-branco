#!/usr/bin/env python3
"""Figuras de rede para o artigo (artigo/fig_*.pdf) e para o deck
(resultados/figuras/*.png, sem legenda: a legenda vai no slide).

  fig_coautoria.pdf   G3 coautoria, cor = comunidade Louvain, tamanho = grau
  fig_relatorias.pdf  Relator -> autor, tamanho = pareceres dados; Executivo em destaque
  fig_knn_autoria.pdf Recorte do grafo kNN da previsão de autoria: matérias novas,
                      as 20 antigas mais parecidas e os autores destas
"""
import json
import math
import pickle
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import networkx as nx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).parent))
from relatorias import EXECUTIVO, ler_pareceres, nomes  # noqa: E402

GRAFOS = ROOT / "grafos"
OUT = ROOT / "artigo"
PNG = ROOT / "resultados" / "figuras"


def salvar(fig, ax, nome):
    OUT.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT / f"{nome}.pdf")
    ax.get_legend().remove()
    PNG.mkdir(parents=True, exist_ok=True)
    fig.savefig(PNG / f"{nome}.png", dpi=220, bbox_inches="tight", facecolor="white")
CORES = ["#1F4E79", "#E07B24", "#7F7F7F", "#4CA38A"]  # distinguíveis também em cinza
plt.rcParams.update({"font.family": "serif", "font.size": 9})


def coautoria():
    G = pickle.load(open(GRAFOS / "G3.pkl", "rb"))
    memb = json.load(open(GRAFOS / "comunidades.json"))["G3_coautoria"]["louvain"]["membership"]
    comunidade = {int(k): v["comunidade"] for k, v in memb.items()}
    for _, _, d in G.edges(data=True):
        d["forca"] = math.log1p(d["weight"])
    pos = nx.spring_layout(G, weight="forca", seed=42, k=0.35, iterations=300)
    grau = dict(G.degree())

    fig, ax = plt.subplots(figsize=(7, 4.4))
    fracas = [(u, v) for u, v, d in G.edges(data=True) if d["weight"] == 1]
    fortes = [(u, v) for u, v, d in G.edges(data=True) if d["weight"] > 1]
    nx.draw_networkx_edges(G, pos, edgelist=fracas, ax=ax, width=0.3, edge_color="#C8C8C8", alpha=0.5)
    nx.draw_networkx_edges(G, pos, edgelist=fortes, ax=ax, width=0.9, edge_color="#6E6E6E", alpha=0.6)
    nx.draw_networkx_nodes(G, pos, ax=ax, node_size=[20 + 6 * grau[n] for n in G],
                           node_color=[CORES[comunidade.get(n, 3) % len(CORES)] for n in G],
                           edgecolors="white", linewidths=0.6)
    for c in sorted(set(comunidade.values())):
        ax.scatter([], [], s=40, color=CORES[c % len(CORES)], label=f"Comunidade {c + 1}")
    ax.plot([], [], color="#6E6E6E", lw=0.9, label="2+ matérias juntos")
    ax.plot([], [], color="#C8C8C8", lw=0.6, label="1 matéria junto")
    ax.legend(loc="upper left", bbox_to_anchor=(1.0, 1.0), frameon=False)
    ax.axis("off")
    fig.tight_layout()
    salvar(fig, ax, "fig_coautoria")
    print(f"coautoria: {G.number_of_nodes()} nós, {G.number_of_edges()} arestas")


def relatorias():
    nome_id, _ = nomes()
    pareceres, _, _ = ler_pareceres(nome_id)
    RA = nx.DiGraph()
    for p in pareceres:
        for a in p["autores"]:
            if a != p["relator"]:
                w = RA.get_edge_data(p["relator"], a, {"weight": 0})["weight"]
                RA.add_edge(p["relator"], a, weight=w + 1)
    dados = {v: RA.out_degree(v, weight="weight") for v in RA}
    for _, _, d in RA.edges(data=True):
        d["forca"] = math.log1p(d["weight"])
    pos = nx.spring_layout(RA.to_undirected(), weight="forca", seed=7, k=0.35, iterations=300)

    fig, ax = plt.subplots(figsize=(7, 4.4))
    pesos = [d["weight"] for _, _, d in RA.edges(data=True)]
    nx.draw_networkx_edges(RA, pos, ax=ax, width=[0.2 + 0.25 * math.sqrt(w) for w in pesos],
                           edge_color="#9A9A9A", alpha=0.4, arrows=True, arrowsize=4,
                           arrowstyle="-|>")
    outros = [v for v in RA if v != EXECUTIVO]
    nx.draw_networkx_nodes(RA, pos, nodelist=outros, ax=ax,
                           node_size=[25 + 0.5 * dados[v] for v in outros],
                           node_color=[CORES[0] if dados[v] > 0 else "#BDBDBD" for v in outros],
                           edgecolors="#4D4D4D", linewidths=0.4)
    nx.draw_networkx_nodes(RA, pos, nodelist=[EXECUTIVO], ax=ax, node_shape="s",
                           node_size=260, node_color=CORES[1], edgecolors="black", linewidths=0.6)
    ax.annotate("Executivo", pos[EXECUTIVO], xytext=(-60, 14), textcoords="offset points", fontsize=9, bbox=dict(boxstyle="round,pad=0.2", fc="white", ec="none", alpha=0.85))
    ax.scatter([], [], s=40, color=CORES[0], label="Vereador relator (tamanho = pareceres)")
    ax.scatter([], [], s=40, color="#BDBDBD", edgecolors="#4D4D4D", label="Vereador só autor")
    ax.scatter([], [], s=40, color=CORES[1], marker="s", label="Prefeito (Executivo)")
    ax.legend(loc="upper left", bbox_to_anchor=(1.0, 1.0), frameon=False)
    ax.axis("off")
    fig.tight_layout()
    salvar(fig, ax, "fig_relatorias")
    print(f"relatorias: {RA.number_of_nodes()} nós, {RA.number_of_edges()} arestas")


def knn_autoria(n_novas=3, k=20, seed=5):
    """Recorte do grafo usado na previsão de autoria (predicao_autoria.py).
    Sorteia matérias novas (2023–24) de autores diferentes, liga cada uma às k
    matérias de treino mais parecidas (cosseno TF-IDF) e estas aos autores."""
    import numpy as np
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.preprocessing import normalize
    from predicao_autoria import CORTE, montar

    materias, _ = montar()
    treino = [i for i, m in enumerate(materias) if m["ano"] <= CORTE]
    teste = [i for i, m in enumerate(materias) if m["ano"] > CORTE]
    tfidf = TfidfVectorizer(min_df=3, ngram_range=(1, 2), sublinear_tf=True,
                            strip_accents="unicode", max_features=50000)
    tfidf.fit([materias[i]["ementa"] for i in treino])
    Xt = normalize(tfidf.transform([materias[i]["ementa"] for i in treino]))

    rng = np.random.default_rng(seed)
    novas, autores_vistos = [], set()
    for i in rng.permutation(teste):
        autor = materias[i]["autores"][0]
        if autor not in autores_vistos:
            novas.append(i)
            autores_vistos.add(autor)
        if len(novas) == n_novas:
            break

    G = nx.Graph()
    for n, i in enumerate(novas, 1):
        sim = (normalize(tfidf.transform([materias[i]["ementa"]])) @ Xt.T).toarray().ravel()
        for j in np.argsort(-sim)[:k]:
            G.add_edge(("nova", n), ("antiga", treino[j]), tipo="parecida")
            for a in materias[treino[j]]["autores"]:
                G.add_edge(("antiga", treino[j]), ("ver", a), tipo="autora")
    reais = {("ver", materias[i]["autores"][0]) for i in novas}
    pos = nx.spring_layout(G, seed=seed, k=0.45, iterations=500)

    fig, ax = plt.subplots(figsize=(7, 4.4))
    por_tipo = lambda t: [(u, v) for u, v, d in G.edges(data=True) if d["tipo"] == t]
    nx.draw_networkx_edges(G, pos, edgelist=por_tipo("parecida"), ax=ax, width=0.5,
                           edge_color="#E07B24", alpha=0.55, style="dashed")
    nx.draw_networkx_edges(G, pos, edgelist=por_tipo("autora"), ax=ax, width=0.6,
                           edge_color="#7F7F7F", alpha=0.6)
    antigas = [v for v in G if v[0] == "antiga"]
    vers = [v for v in G if v[0] == "ver"]
    nx.draw_networkx_nodes(G, pos, nodelist=antigas, ax=ax, node_size=14, node_color="#BDBDBD",
                           edgecolors="#7F7F7F", linewidths=0.3)
    novos = [v for v in G if v[0] == "nova"]
    nx.draw_networkx_nodes(G, pos, nodelist=novos, ax=ax, node_shape="s", node_size=320,
                           node_color=CORES[1], edgecolors="black", linewidths=0.6)
    nx.draw_networkx_nodes(G, pos, nodelist=vers, ax=ax, node_size=[40 + 6 * G.degree(v) for v in vers],
                           node_color=CORES[0], edgecolors=["black" if v in reais else "white" for v in vers],
                           linewidths=[1.8 if v in reais else 0.5 for v in vers])
    ax.scatter([], [], s=50, color=CORES[1], marker="s", edgecolors="black", label="Matéria nova (2023–24)")
    ax.scatter([], [], s=15, color="#BDBDBD", edgecolors="#7F7F7F", label=f"Matéria antiga ({k} mais parecidas)")
    ax.scatter([], [], s=40, color=CORES[0], label="Vereador (tamanho = votos)")
    ax.scatter([], [], s=40, color=CORES[0], edgecolors="black", linewidths=1.8, label="Autor real da matéria nova")
    ax.plot([], [], color="#E07B24", lw=0.8, ls="--", label="parecida (kNN de texto)")
    ax.plot([], [], color="#7F7F7F", lw=0.8, label="autora")
    ax.legend(loc="upper left", bbox_to_anchor=(1.0, 1.0), frameon=False)
    ax.axis("off")
    fig.tight_layout()
    salvar(fig, ax, "fig_knn_autoria")
    print(f"knn_autoria: {len(novos)} novas, {len(antigas)} antigas, {len(vers)} vereadores")


if __name__ == "__main__":
    coautoria()
    relatorias()
    knn_autoria()
