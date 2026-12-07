#!/usr/bin/env python3
"""Detecção de comunidades nos grafos projetados (Vereador–Vereador).

Aplica Louvain e Leiden nos grafos G3 (co-autoria), G1 (co-votação) e
G5 (co-comissão). Compara as comunidades detectadas com os partidos reais
usando ARI e NMI, com teste de permutação: os rótulos de partido são
embaralhados N_PERMUTACOES vezes para obter a distribuição nula (comunidades
sem relação com partido). Isso também corrige a inflação do NMI quando há
muitos partidos pequenos: o NMI observado é comparado ao NMI do acaso.

Saída:
  - grafos/comunidades.json  (atribuições e métricas)
  - stdout com resumo
"""
import json
import pickle
import random
from collections import Counter, defaultdict
from pathlib import Path

import igraph as ig
import leidenalg
import networkx as nx
from sklearn.metrics import adjusted_rand_score, normalized_mutual_info_score

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "grafos"

GRAFOS = {
    "G3_coautoria": OUT / "G3.pkl",
    "G1_covotacao": OUT / "G1.pkl",
    "G5_cocomissao": OUT / "G5.pkl",
}

N_PERMUTACOES = 1000
SEED = 42


def nx_to_igraph(G_nx):
    """Converte grafo networkx não-dirigido para igraph, preservando ids e pesos."""
    nodes = list(G_nx.nodes)
    node_idx = {n: i for i, n in enumerate(nodes)}
    edges = [(node_idx[u], node_idx[v]) for u, v in G_nx.edges]
    weights = [G_nx[u][v].get("weight", 1) for u, v in G_nx.edges]
    labels = [G_nx.nodes[n].get("label", str(n)) for n in nodes]
    partidos = [G_nx.nodes[n].get("partido", "") for n in nodes]

    G_ig = ig.Graph(n=len(nodes), edges=edges, directed=False)
    G_ig.vs["name"] = [str(n) for n in nodes]
    G_ig.vs["node_id"] = nodes
    G_ig.vs["label"] = labels
    G_ig.vs["partido"] = partidos
    G_ig.es["weight"] = weights
    return G_ig


def detectar_comunidades(G_ig):
    """Roda Louvain e Leiden. Retorna dict com as partições."""
    # Louvain (igraph built-in)
    louvain = G_ig.community_multilevel(weights="weight")

    # Leiden (modularity)
    leiden = leidenalg.find_partition(
        G_ig, leidenalg.ModularityVertexPartition, weights="weight", seed=SEED
    )

    # leiden.modularity ignora os pesos; calcula as duas pelo igraph, ponderadas
    return {
        "louvain": louvain.membership,
        "leiden": list(leiden.membership),
        "louvain_modularity": G_ig.modularity(louvain.membership, weights="weight"),
        "leiden_modularity": G_ig.modularity(leiden.membership, weights="weight"),
    }


def partido_labels(G_ig):
    """Converte partidos em labels numéricos para ARI/NMI."""
    partidos = G_ig.vs["partido"]
    unique = sorted(set(partidos))
    mapping = {p: i for i, p in enumerate(unique)}
    return [mapping[p] for p in partidos], unique


def comparar(membership, partido_nums):
    """ARI e NMI entre comunidades detectadas e partidos."""
    return {
        "ARI": adjusted_rand_score(partido_nums, membership),
        "NMI": normalized_mutual_info_score(partido_nums, membership),
    }


def teste_permutacao(membership, partido_nums, observado, n_perm=N_PERMUTACOES):
    """Embaralha os partidos e mede quantas vezes o acaso iguala o observado.

    p = (1 + nº de permutações com métrica ≥ observada) / (1 + n_perm).
    """
    rng = random.Random(SEED)
    nulos = {"ARI": [], "NMI": []}
    partidos = list(partido_nums)
    for _ in range(n_perm):
        rng.shuffle(partidos)
        nulos["ARI"].append(adjusted_rand_score(partidos, membership))
        nulos["NMI"].append(normalized_mutual_info_score(partidos, membership))

    resultado = {}
    for m, valores in nulos.items():
        valores.sort()
        acima = sum(v >= observado[m] for v in valores)
        resultado[f"{m}_nulo_media"] = round(sum(valores) / n_perm, 4)
        resultado[f"{m}_nulo_p95"] = round(valores[int(0.95 * n_perm)], 4)
        resultado[f"{m}_p"] = round((1 + acima) / (1 + n_perm), 4)
    return resultado


def descrever_comunidades(G_ig, membership, metodo):
    """Imprime composição de cada comunidade."""
    coms = defaultdict(list)
    for i, c in enumerate(membership):
        coms[c].append(i)

    print(f"\n  {metodo}: {len(coms)} comunidades")
    for c_id in sorted(coms):
        membros = coms[c_id]
        nomes = [G_ig.vs[i]["label"] for i in membros]
        partidos = Counter(G_ig.vs[i]["partido"] for i in membros)
        partidos_str = ", ".join(f"{p}:{n}" for p, n in partidos.most_common())
        print(f"    C{c_id} ({len(membros)}): {partidos_str}")
        print(f"         {', '.join(nomes)}")


def analisar_grafo(nome, path):
    """Pipeline completo para um grafo."""
    print(f"\n{'='*60}")
    print(f"  {nome}")
    print(f"{'='*60}")

    G_nx = pickle.load(open(path, "rb"))
    print(f"  {G_nx.number_of_nodes()} nós, {G_nx.number_of_edges()} arestas")

    G_ig = nx_to_igraph(G_nx)
    result = detectar_comunidades(G_ig)

    partido_nums, partido_names = partido_labels(G_ig)
    print(f"  Partidos: {len(partido_names)} ({', '.join(partido_names)})")

    metricas = {}
    for metodo in ("louvain", "leiden"):
        membership = result[metodo]
        mod = result[f"{metodo}_modularity"]
        comp = comparar(membership, partido_nums)
        perm = teste_permutacao(membership, partido_nums, comp)

        print(f"\n  [{metodo.upper()}] modularidade={mod:.4f}")
        for m in ("ARI", "NMI"):
            print(f"    {m}={comp[m]:.4f}  acaso: média {perm[m + '_nulo_media']:.4f}, "
                  f"p95 {perm[m + '_nulo_p95']:.4f}  p={perm[m + '_p']:.4f}")

        descrever_comunidades(G_ig, membership, metodo)

        metricas[metodo] = {
            "modularity": round(mod, 4),
            "n_comunidades": len(set(membership)),
            "ARI": round(comp["ARI"], 4),
            "NMI": round(comp["NMI"], 4),
            **perm,
            "membership": {
                str(G_ig.vs[i]["node_id"]): {
                    "comunidade": membership[i],
                    "label": G_ig.vs[i]["label"],
                    "partido": G_ig.vs[i]["partido"],
                }
                for i in range(len(membership))
            },
        }

    return metricas


def main():
    # Louvain do igraph usa o gerador do próprio igraph: sem isso não é reprodutível
    random.seed(SEED)
    ig.set_random_number_generator(random)
    resultados = {}
    for nome, path in GRAFOS.items():
        if not path.exists():
            print(f"SKIP {nome}: {path} não encontrado")
            continue
        resultados[nome] = analisar_grafo(nome, path)

    # Salvar
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "comunidades.json").write_text(
        json.dumps(resultados, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"\nResultados salvos em {OUT / 'comunidades.json'}")


if __name__ == "__main__":
    main()
