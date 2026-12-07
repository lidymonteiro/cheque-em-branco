#!/usr/bin/env python3
"""Node2vec no grafo Vereador–Matéria–Tema (G4 + camada Tema).

O G4 sozinho não serve: 99,6% das matérias têm um só autor, então cada vereador
é uma estrela isolada e os passeios não saem dela. Ligar cada matéria ao seu
tema faz os passeios cruzarem entre vereadores que legislam sobre o mesmo
assunto, e o embedding passa a medir afinidade temática.

Clusteriza os embeddings dos vereadores com KMeans e compara com partidos e
com as comunidades do Louvain no G3.

O Word2Vec treina com várias threads e não é determinístico mesmo com semente
fixa. Por isso o agrupamento com k=2 é repetido em SEMENTES_ESTABILIDADE: o
"núcleo" são os vereadores que caem no grupo menor em todas as sementes.

Saída:
  - grafos/node2vec_embeddings.json  (vereador_id -> vetor)
  - grafos/node2vec_clusters.json    (atribuições + métricas)
  - grafos/node2vec_umap.json        (coordenadas 2D para viz)
  - resultados/node2vec_estabilidade.txt (grupo menor por semente, núcleo, zeladoria)
"""
import json
import pickle
import random
import sys
from collections import Counter
from pathlib import Path

import numpy as np
import networkx as nx
from gensim.models import Word2Vec
from sklearn.cluster import KMeans
from sklearn.metrics import (
    adjusted_rand_score,
    normalized_mutual_info_score,
    silhouette_score,
)

sys.path.insert(0, str(Path(__file__).parent))
from diagnostico_sucesso import ZELADORIA  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "grafos"
RESULTADOS = ROOT / "resultados"
SEED = 42
SEMENTES_ESTABILIDADE = [42, 1, 2, 3, 4, 5, 6, 7]

# node2vec params
DIMENSIONS = 64
WALK_LENGTH = 30
NUM_WALKS = 20
P = 1.0  # return param
Q = 2.0  # in-out param (>1 favorece BFS = homofilia)
WORKERS = 4
WINDOW = 5
EPOCHS = 3


def carregar_G4():
    with open(OUT / "G4.pkl", "rb") as f:
        return pickle.load(f)


def adicionar_temas(G):
    """Liga cada matéria do G4 aos seus temas. "outros" fica de fora: seria um
    hub de 7,7 mil matérias sem relação entre si."""
    temas = json.loads((OUT / "temas_materias.json").read_text())
    for mid, ts in temas.items():
        m_node = f"M_{mid}"
        if m_node not in G:
            continue
        for t in ts:
            if t != "outros":
                G.add_edge(m_node, f"T_{t}")


def carregar_comunidades_louvain():
    """Carrega comunidades do Louvain no G3 para comparação."""
    p = OUT / "comunidades.json"
    if not p.exists():
        return {}
    data = json.loads(p.read_text())
    g3 = data.get("G3_coautoria", {}).get("louvain", {})
    return g3.get("membership", {})


def carregar_vereadores():
    p = ROOT / "dados" / "18-legislatura" / "vereadores" / "_index.json"
    raw = json.loads(p.read_text())
    return {v["id"]: v for v in raw["items"]}


def node2vec_walk(adj, start, rng):
    """Random walk node2vec num grafo sem pesos e sem triângulos.

    Vereador–Matéria–Tema não tem triângulos (não há aresta Vereador–Tema nem
    Matéria–Matéria), então nenhum vizinho do nó atual é vizinho do anterior.
    Só há dois casos: voltar (peso 1/p) ou seguir para outro vizinho (peso 1/q).
    """
    walk = [start]
    for _ in range(WALK_LENGTH - 1):
        nbrs = adj[walk[-1]]
        if not nbrs:
            break
        if len(walk) == 1 or len(nbrs) == 1:
            walk.append(rng.choice(nbrs))
            continue
        prev = walk[-2]
        p_volta = (1 / P) / (1 / P + (len(nbrs) - 1) / Q)
        if rng.random() < p_volta:
            walk.append(prev)
        else:
            nxt = rng.choice(nbrs)
            while nxt == prev:
                nxt = rng.choice(nbrs)
            walk.append(nxt)
    return [str(n) for n in walk]


def run_node2vec(G, seed=SEED):
    """Gera walks e treina Word2Vec."""
    rng = random.Random(seed)
    adj = {n: list(G.neighbors(n)) for n in G.nodes}
    nodes = list(G.nodes)
    print(f"  Gerando {NUM_WALKS} walks × {len(nodes)} nós...")
    walks = []
    for _ in range(NUM_WALKS):
        rng.shuffle(nodes)
        walks.extend(node2vec_walk(adj, node, rng) for node in nodes)

    print(f"  {len(walks)} walks geradas. Treinando Word2Vec...")
    model = Word2Vec(
        walks, vector_size=DIMENSIONS, window=WINDOW,
        min_count=0, sg=1, workers=WORKERS, epochs=EPOCHS, seed=seed,
    )
    return model


def extrair_embeddings_vereadores(model, vereadores):
    """Extrai embeddings apenas dos nós vereador (ids numéricos)."""
    embeddings = {}
    for vid in vereadores:
        key = str(vid)
        if key in model.wv:
            embeddings[vid] = model.wv[key].tolist()
    return embeddings


def clusterizar(embeddings, vereadores, louvain_membership):
    """KMeans sobre embeddings dos vereadores, compara com partidos e Louvain."""
    vids = sorted(embeddings.keys())
    X = np.array([embeddings[vid] for vid in vids])

    # Partidos como labels
    partidos = []
    partido_set = set()
    for vid in vids:
        v = vereadores.get(vid, {})
        p = (v.get("partido") or [{}])[0].get("token", "?")
        partidos.append(p)
        partido_set.add(p)
    partido_map = {p: i for i, p in enumerate(sorted(partido_set))}
    partido_nums = [partido_map[p] for p in partidos]

    # Louvain labels (-1 = vereador fora do G3, sem coautoria)
    louvain_labels = [
        louvain_membership.get(str(vid), {}).get("comunidade", -1) for vid in vids
    ]
    com_louvain = [i for i, l in enumerate(louvain_labels) if l >= 0]

    results = {}
    best_k = 3
    best_sil = -1

    for k in range(2, 7):
        km = KMeans(n_clusters=k, n_init=20, random_state=SEED)
        labels = km.fit_predict(X)
        sil = silhouette_score(X, labels)

        ari_partido = adjusted_rand_score(partido_nums, labels)
        nmi_partido = normalized_mutual_info_score(partido_nums, labels)

        # Só sobre quem tem comunidade no G3: juntar os -1 num grupo falso distorce o ARI
        lv = [louvain_labels[i] for i in com_louvain]
        lb = [labels[i] for i in com_louvain]
        ari_louvain = adjusted_rand_score(lv, lb) if lv else None
        nmi_louvain = normalized_mutual_info_score(lv, lb) if lv else None

        results[k] = {
            "silhouette": round(sil, 4),
            "ARI_vs_partido": round(ari_partido, 4),
            "NMI_vs_partido": round(nmi_partido, 4),
            "ARI_vs_louvain": round(ari_louvain, 4) if ari_louvain is not None else None,
            "NMI_vs_louvain": round(nmi_louvain, 4) if nmi_louvain is not None else None,
        }

        if sil > best_sil:
            best_sil = sil
            best_k = k

        print(f"  k={k}: silhouette={sil:.4f} ARI_partido={ari_partido:.4f} NMI_partido={nmi_partido:.4f}" +
              (f" ARI_louvain={ari_louvain:.4f}" if ari_louvain is not None else ""))

    # Melhor k
    km = KMeans(n_clusters=best_k, n_init=20, random_state=SEED)
    best_labels = km.fit_predict(X)

    membership = {}
    for i, vid in enumerate(vids):
        v = vereadores.get(vid, {})
        membership[str(vid)] = {
            "label": v.get("title", str(vid)),
            "partido": partidos[i],
            "cluster_node2vec": int(best_labels[i]),
            "comunidade_louvain": louvain_labels[i],
        }

    return results, best_k, membership, X, vids, partidos, best_labels


def umap_2d(X, vids, partidos, labels, vereadores):
    """Reduz embeddings para 2D com UMAP."""
    try:
        from umap import UMAP
    except ImportError:
        print("  umap-learn não instalado, pulando projeção 2D")
        return None

    reducer = UMAP(n_components=2, random_state=SEED, n_neighbors=min(15, len(X) - 1))
    coords = reducer.fit_transform(X)

    pontos = []
    for i, vid in enumerate(vids):
        v = vereadores.get(vid, {})
        pontos.append({
            "id": vid,
            "label": v.get("title", str(vid)),
            "partido": partidos[i],
            "cluster": int(labels[i]),
            "x": round(float(coords[i, 0]), 4),
            "y": round(float(coords[i, 1]), 4),
        })
    return pontos


def pct_zeladoria():
    """Fração das matérias de cada vereador classificadas em temas de zeladoria."""
    perfil = {}
    for e in json.loads((OUT / "G_temas.json").read_text(encoding="utf-8"))["edges"]:
        perfil.setdefault(e["source"], Counter())[e["target"].removeprefix("T_")] += e["weight"]
    return {v: sum(c[t] for t in ZELADORIA) / sum(c.values()) for v, c in perfil.items() if sum(c.values())}


def estabilidade(G, vereadores):
    """Repete node2vec + KMeans(k=2) em várias sementes e acha o núcleo estável."""
    L = ["Estabilidade do agrupamento node2vec (k=2) entre sementes", ""]
    grupos = []
    for seed in SEMENTES_ESTABILIDADE:
        emb = extrair_embeddings_vereadores(run_node2vec(G, seed), vereadores)
        vids = list(emb)
        X = np.array([emb[v] for v in vids])
        labels = KMeans(n_clusters=2, n_init=20, random_state=seed).fit_predict(X)
        menor = min((0, 1), key=lambda c: (labels == c).sum())
        grupo = {v for v, l in zip(vids, labels) if l == menor}
        grupos.append(grupo)
        L.append(f"semente {seed:2d}: silhueta {silhouette_score(X, labels):.3f}, grupo menor com {len(grupo)}")
        print(L[-1])

    nome = lambda v: vereadores.get(v, {}).get("title", str(v))
    nucleo = set.intersection(*grupos)
    zel = pct_zeladoria()
    no_nucleo = [zel[v] for v in zel if v in nucleo]
    fora = [zel[v] for v in zel if v not in nucleo and v in vereadores]
    L += ["", f"Núcleo (no grupo menor em todas as {len(grupos)} sementes): {len(nucleo)} vereadores",
          "  " + ", ".join(sorted(nome(v) for v in nucleo)),
          "", "Matérias de zeladoria urbana (média por vereador):",
          f"  núcleo: {np.mean(no_nucleo):.0%} (n={len(no_nucleo)}) | "
          f"demais: {np.mean(fora):.0%} (n={len(fora)})"]
    RESULTADOS.mkdir(exist_ok=True)
    (RESULTADOS / "node2vec_estabilidade.txt").write_text("\n".join(L) + "\n", encoding="utf-8")
    print("\n".join(L[-6:]))


def main():
    print("Carregando G4 bipartido...")
    G4 = carregar_G4()
    print(f"  {G4.number_of_nodes()} nós, {G4.number_of_edges()} arestas")

    vereadores = carregar_vereadores()
    louvain = carregar_comunidades_louvain()
    print(f"  {len(vereadores)} vereadores, {len(louvain)} com comunidade Louvain")

    adicionar_temas(G4)
    print(f"  + temas: {G4.number_of_nodes()} nós, {G4.number_of_edges()} arestas, "
          f"{nx.number_connected_components(G4)} componente(s)")

    print(f"Rodando node2vec (d={DIMENSIONS}, walks={NUM_WALKS}×{WALK_LENGTH}, p={P}, q={Q})...")
    model = run_node2vec(G4)

    print("Extraindo embeddings dos vereadores...")
    embeddings = extrair_embeddings_vereadores(model, vereadores)
    print(f"  {len(embeddings)} vereadores com embedding")

    print("\nClusterizando (KMeans, k=2..6):")
    results, best_k, membership, X, vids, partidos, labels = clusterizar(
        embeddings, vereadores, louvain
    )
    print(f"\n  Melhor k={best_k}")
    for c in sorted(set(labels)):
        nomes = [membership[str(v)]["label"] for v, l in zip(vids, labels) if l == c]
        print(f"    C{c} ({len(nomes)}): {', '.join(nomes)}")

    print("\nProjeção UMAP 2D...")
    umap_data = umap_2d(X, vids, partidos, labels, vereadores)

    # Salvar
    OUT.mkdir(parents=True, exist_ok=True)

    (OUT / "node2vec_embeddings.json").write_text(
        json.dumps({str(k): v for k, v in embeddings.items()}, indent=2),
        encoding="utf-8",
    )

    (OUT / "node2vec_clusters.json").write_text(
        json.dumps({
            "params": {"dimensions": DIMENSIONS, "walk_length": WALK_LENGTH,
                       "num_walks": NUM_WALKS, "p": P, "q": Q},
            "k_results": results,
            "best_k": best_k,
            "membership": membership,
        }, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    if umap_data:
        (OUT / "node2vec_umap.json").write_text(
            json.dumps(umap_data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    print(f"\nArquivos em: {OUT}")
    print("  node2vec_embeddings.json, node2vec_clusters.json, node2vec_umap.json")

    print(f"\nEstabilidade em {len(SEMENTES_ESTABILIDADE)} sementes (alguns minutos)...")
    estabilidade(G4, vereadores)


if __name__ == "__main__":
    main()
