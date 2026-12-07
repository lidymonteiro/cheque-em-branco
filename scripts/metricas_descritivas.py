#!/usr/bin/env python3
"""Métricas descritivas e homofilia partidária dos grafos Vereador–Vereador.

Para G3 (coautoria), G1 (co-votação), G5 (co-comissão) e co-ausência:
  - descritivas: nós, arestas, densidade, grau, agrupamento, caminho médio,
    assortatividade de grau;
  - homofilia por partido, com teste de permutação (partidos embaralhados):
      * assortatividade de atributo (Newman), sem peso;
      * diferença de peso médio entre pares do mesmo partido e de partidos
        diferentes, sobre todos os pares (não-aresta = 0). É a medida que
        importa em grafos densos como o G1, onde quase todos estão ligados.

Partido de cada vereador: o de maior tempo de filiação no mandato (2021–2024),
porque metade trocou de partido. Sensibilidade: partido depois da janela
partidária de 2024 (em 2024-06-30), quando 21 vereadores já tinham trocado.
Co-ausência é normalizada pelas faltas de cada um (cosseno), senão dois
vereadores muito faltosos parecem "parceiros".

Teste temporal das trocas de partido: com o G1 refeito só com votações
anteriores à janela de 2024, cada vereador que trocou é comparado em sua
concordância com membros do partido de destino vs. do partido de origem
(teste do sinal entre vereadores).

Saída: resultados/metricas_descritivas.txt e .json
"""
import glob
import json
import pickle
import random
from datetime import date
from itertools import combinations
from pathlib import Path

import networkx as nx
import numpy as np
from scipy.stats import binomtest

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "dados" / "18-legislatura"
GRAFOS = ROOT / "grafos"
OUT = ROOT / "resultados"

INICIO, FIM = date(2021, 1, 1), date(2024, 12, 31)
POS_JANELA = date(2024, 6, 30)
JANELA = "2024-03-01"  # abertura da janela partidária
N_PERMUTACOES = 1000
SEED = 42

ARQUIVOS = {
    "G3 coautoria": "G3.pkl",
    "G1 co-votação": "G1.pkl",
    "G5 co-comissão": "G5.pkl",
    "Co-ausência": "coausencia.pkl",
}


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def data(s, padrao):
    """A API traz datas vazias e algumas malformadas (ex.: '1-01-01'): viram o padrão."""
    try:
        return date.fromisoformat(s[:10])
    except (TypeError, ValueError):
        return padrao


def partidos():
    """Partido predominante no mandato e partido após a janela de 2024, por vereador."""
    predominante, pos_janela = {}, {}
    for f in glob.glob(str(DATA / "vereadores" / "[0-9]*.json")):
        d = load(f)
        vid = int(d["id"])
        dias = {}
        for fil in d.get("filiacoes") or []:
            ini = max(data(fil.get("data_filiacao"), INICIO), INICIO)
            fim = min(data(fil.get("data_desfiliacao"), FIM), FIM)
            if fim > ini:
                dias[fil["token"]] = dias.get(fil["token"], 0) + (fim - ini).days
            if ini <= POS_JANELA < fim:
                pos_janela[vid] = fil["token"]
        if dias:
            predominante[vid] = max(dias, key=dias.get)
    return predominante, pos_janela


def normalizar_coausencia(G):
    """Peso = faltas conjuntas / sqrt(faltas_a × faltas_b)."""
    feats = {f["id"]: f for f in load(GRAFOS / "features_vereador.json")}
    faltas = {v: f["total_sessoes_com_presenca"] - f["sessoes_presente"] for v, f in feats.items()}
    for a, b, d in G.edges(data=True):
        denom = (faltas.get(a, 0) * faltas.get(b, 0)) ** 0.5
        d["weight"] = d["weight"] / denom if denom else 0.0
    return G


def descritivas(G):
    graus = [g for _, g in G.degree()]
    maior = G.subgraph(max(nx.connected_components(G), key=len))
    return {
        "nos": G.number_of_nodes(),
        "arestas": G.number_of_edges(),
        "densidade": nx.density(G),
        "grau_medio": float(np.mean(graus)),
        "grau_max": max(graus),
        "componentes": nx.number_connected_components(G),
        "agrupamento_medio": nx.average_clustering(G),
        "transitividade": nx.transitivity(G),
        "caminho_medio_maior_comp": nx.average_shortest_path_length(maior),
        "assortatividade_grau": nx.degree_assortativity_coefficient(G),
    }


def homofilia(G, partido):
    """Assortatividade de atributo e diferença de peso médio mesmo vs. outro partido."""
    nos = [n for n in G if n in partido]
    H = G.subgraph(nos)
    pares = list(combinations(nos, 2))
    pesos = np.array([H[a][b].get("weight", 1) if H.has_edge(a, b) else 0.0 for a, b in pares])
    idx = {n: i for i, n in enumerate(nos)}
    ia = np.array([idx[a] for a, _ in pares])
    ib = np.array([idx[b] for _, b in pares])

    def medidas(rotulos):
        nx.set_node_attributes(H, dict(zip(nos, rotulos)), "_p")
        assort = nx.attribute_assortativity_coefficient(H, "_p")
        cod = {p: i for i, p in enumerate(set(rotulos))}
        r = np.array([cod[p] for p in rotulos])
        mesmo = r[ia] == r[ib]
        return assort, pesos[mesmo].mean() - pesos[~mesmo].mean()

    rotulos = [partido[n] for n in nos]
    obs_a, obs_d = medidas(rotulos)

    rng = random.Random(SEED)
    nulo_a, nulo_d = [], []
    embaralhado = list(rotulos)
    for _ in range(N_PERMUTACOES):
        rng.shuffle(embaralhado)
        a, d = medidas(embaralhado)
        nulo_a.append(a)
        nulo_d.append(d)

    p = lambda obs, nulo: (1 + sum(v >= obs for v in nulo)) / (1 + N_PERMUTACOES)
    return {
        "assortatividade_partido": obs_a,
        "assortatividade_nulo_media": float(np.mean(nulo_a)),
        "assortatividade_p": p(obs_a, nulo_a),
        "dif_peso_mesmo_partido": obs_d,
        "dif_peso_nulo_media": float(np.mean(nulo_d)),
        "dif_peso_p": p(obs_d, nulo_d),
        "pares_mesmo_partido": int(sum(
            partido[a] == partido[b] for a, b in combinations(nos, 2))),
    }


def covotacao_ate(limite):
    """G1 refeito só com votações com divergência em sessões antes de `limite`."""
    sessoes = DATA / "sessoes"
    conc, disc = {}, {}
    for f in sessoes.glob("*_votacao.json"):
        meta = sessoes / f.name.replace("_votacao", "")
        if not meta.exists() or load(meta).get("date", "9999") >= limite:
            continue
        for item in load(f).get("items", []):
            for bloco in item.get("votos", []):
                if not (bloco.get("contrario") or bloco.get("abstencao")):
                    continue
                votos = {}
                for chave in ("favoravel", "contrario", "abstencao"):
                    for v in bloco.get(chave, []):
                        if str(v.get("id", "")).isdigit():
                            votos[int(v["id"])] = chave
                for a, b in combinations(sorted(votos), 2):
                    alvo = conc if votos[a] == votos[b] else disc
                    alvo[(a, b)] = alvo.get((a, b), 0) + 1
    G = nx.Graph()
    for par in set(conc) | set(disc):
        c, d = conc.get(par, 0), disc.get(par, 0)
        G.add_edge(*par, weight=c / (c + d))
    return G


def trocas_vs_voto(G, origem, destino):
    """Cada vereador que trocou: concordância com o destino − com a origem."""
    difs = []
    for v in G:
        if v not in origem or origem[v] == destino.get(v):
            continue
        com = lambda part: [G[v][u]["weight"] for u in G[v] if part.get(u) == part[v]]
        antigo, novo = com(origem), com(destino)
        if antigo and novo:
            difs.append((v, np.mean(antigo), np.mean(novo)))
    positivos = sum(n > a for _, a, n in difs)
    return {
        "vereadores": len(difs),
        "concordancia_media_origem": float(np.mean([a for _, a, _ in difs])),
        "concordancia_media_destino": float(np.mean([n for _, _, n in difs])),
        "mais_perto_do_destino": positivos,
        "p_sinal": binomtest(positivos, len(difs), 0.5).pvalue,
    }


def main():
    predominante, pos_janela = partidos()
    resultado, linhas = {}, []

    for nome, arquivo in ARQUIVOS.items():
        G = pickle.load(open(GRAFOS / arquivo, "rb"))
        if nome == "Co-ausência":
            G = normalizar_coausencia(G)
        desc = descritivas(G)
        hom = homofilia(G, predominante)
        sens = homofilia(G, pos_janela)
        resultado[nome] = {"descritivas": desc, "homofilia": hom, "homofilia_partido_pos_janela_2024": sens}

        linhas += [
            f"\n== {nome}",
            f"  {desc['nos']} nós, {desc['arestas']} arestas, densidade {desc['densidade']:.3f}, "
            f"grau médio {desc['grau_medio']:.1f} (máx {desc['grau_max']}), "
            f"{desc['componentes']} componente(s)",
            f"  agrupamento médio {desc['agrupamento_medio']:.3f}, transitividade "
            f"{desc['transitividade']:.3f}, caminho médio {desc['caminho_medio_maior_comp']:.2f}, "
            f"assortatividade de grau {desc['assortatividade_grau']:.3f}",
        ]
        for rotulo, h in (("partido predominante", hom), ("partido após janela 2024", sens)):
            linhas.append(
                f"  Homofilia ({rotulo}): assortatividade {h['assortatividade_partido']:.3f} "
                f"(acaso {h['assortatividade_nulo_media']:.3f}, p={h['assortatividade_p']:.3f}) | "
                f"peso mesmo − outro partido {h['dif_peso_mesmo_partido']:+.3f} "
                f"(acaso {h['dif_peso_nulo_media']:+.3f}, p={h['dif_peso_p']:.3f})")

    G_antes = covotacao_ate(JANELA)
    hom = homofilia(G_antes, predominante)
    sens = homofilia(G_antes, pos_janela)
    trocas = trocas_vs_voto(G_antes, predominante, pos_janela)
    resultado["G1 antes da janela"] = {"homofilia": hom, "homofilia_partido_pos_janela_2024": sens,
                                       "trocas_vs_voto": trocas}
    linhas += [
        f"\n== G1 co-votação só antes de {JANELA} ({G_antes.number_of_nodes()} nós)",
        f"  Homofilia (partido predominante): peso mesmo − outro {hom['dif_peso_mesmo_partido']:+.3f} "
        f"(p={hom['dif_peso_p']:.3f}) | (partido após janela) {sens['dif_peso_mesmo_partido']:+.3f} "
        f"(p={sens['dif_peso_p']:.3f})",
        f"  Quem trocou na janela ({trocas['vereadores']}): concordância com o partido de origem "
        f"{trocas['concordancia_media_origem']:.3f}, com o de destino "
        f"{trocas['concordancia_media_destino']:.3f}; mais perto do destino: "
        f"{trocas['mais_perto_do_destino']} de {trocas['vereadores']} (teste do sinal p={trocas['p_sinal']:.3f})",
    ]

    texto = "\n".join(linhas)
    print(texto)
    OUT.mkdir(exist_ok=True)
    (OUT / "metricas_descritivas.txt").write_text(texto.strip() + "\n", encoding="utf-8")
    (OUT / "metricas_descritivas.json").write_text(
        json.dumps(resultado, ensure_ascii=False, indent=2, default=float), encoding="utf-8")


if __name__ == "__main__":
    main()
