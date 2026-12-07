#!/usr/bin/env python3
"""Quem controla a pauta? Relatorias nas comissões (G6), com PageRank e HITS.

Fonte: detalhe das matérias (committeeOpinion), coletado por
coleta_materias_detalhe.py. Cada parecer tem comissão, relator
("Relatoria de X"), conclusão e data. Só pareceres até 2024-12-31.

Grafos:
  - G6 bipartido dirigido: Vereador relator -> Matéria (substitui o G6 antigo,
    que só tinha a 1ª página de relatorias de cada vereador).
  - Relator -> Autor (projetado): peso = nº de pareceres que o relator deu em
    projetos do autor. Projetos do prefeito têm o nó "Executivo".

Medidas:
  - concentração das relatorias (Gini, participação dos 5 maiores);
  - PageRank em Autor -> Relator: quem é mais "dependido" como relator;
  - HITS em Relator -> Autor: hubs (relatam projetos de muitos autores
    importantes) e authorities (autores relatados por muitos hubs);
  - quem relata os projetos do Executivo;
  - parecer × desfecho: projetos com algum parecer contrário viram lei?

Saída: grafos/G6.{pkl,json}, resultados/relatorias.txt
"""
import glob
import json
import pickle
import re
from collections import Counter, defaultdict
from pathlib import Path

import networkx as nx
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "dados" / "18-legislatura"
GRAFOS = ROOT / "grafos"
OUT = ROOT / "resultados"
FIM = "2024-12-31"
EXECUTIVO = "Executivo"
RELATOR = re.compile(r"Relatoria de\s+(.+)", re.IGNORECASE)


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def nomes():
    vereadores = load(DATA / "vereadores" / "_index.json")["items"]
    nome_id = {v[k].strip(): v["id"] for v in vereadores for k in ("title", "description") if v.get(k)}
    rotulo = {v["id"]: v["title"] for v in vereadores}
    return nome_id, rotulo


def ler_pareceres(nome_id):
    """Uma linha por parecer de matéria da legislatura, até o fim de 2024."""
    leis = set()
    for f in glob.glob(str(DATA / "normas" / "detalhe" / "*.json")):
        for m in load(f).get("materia") or []:
            leis.add(m.get("@id", "").rstrip("/").split("/")[-1])

    pareceres, sem_relator, fora = [], Counter(), Counter()
    for f in glob.glob(str(DATA / "materias" / "detalhe" / "*.json")):
        m = load(f)
        mid = str(m["id"])
        autores = []
        for a in m.get("authorship") or []:
            nome = (a.get("title") or "").strip()
            if nome in nome_id:
                autores.append(nome_id[nome])
            elif "prefeito" in nome.lower():
                autores.append(EXECUTIVO)
        for p in m.get("committeeOpinion") or []:
            if (p.get("date") or "9999") > FIM:
                continue
            achou = RELATOR.search(p.get("description") or "")
            if not achou:
                sem_relator[p.get("description")] += 1
                continue
            nome = achou.group(1).strip()
            if nome not in nome_id:
                fora[nome] += 1
                continue
            comissao = ((p.get("authorship") or [{}])[0]).get("title", "")
            pareceres.append({
                "materia": mid,
                "tipo": m.get("title", "").split(" nº")[0],
                "relator": nome_id[nome],
                "autores": autores,
                "comissao": comissao,
                "conclusao": p.get("conclusionLabel") or p.get("conclusion") or "",
                "data": p.get("date"),
                "virou_lei": mid in leis,
            })
    return pareceres, sem_relator, fora


def gini(valores):
    x = np.sort(np.asarray(valores, float))
    n = len(x)
    return float((2 * np.arange(1, n + 1) - n - 1) @ x / (n * x.sum()))


def main():
    nome_id, rotulo = nomes()
    rotulo[EXECUTIVO] = EXECUTIVO
    pareceres, sem_relator, fora = ler_pareceres(nome_id)
    nome = lambda v: rotulo.get(v, str(v))
    L = []

    L.append(f"Pareceres com relator vereador da legislatura (até {FIM}): {len(pareceres)} "
             f"em {len({p['materia'] for p in pareceres})} matérias")
    L.append(f"Sem relator identificável: {sum(sem_relator.values())} | "
             f"relator fora da lista de vereadores: {sum(fora.values())} {fora.most_common(5)}")
    L.append(f"Por tipo: {dict(Counter(p['tipo'] for p in pareceres).most_common())}")
    L.append(f"Conclusões: {dict(Counter(p['conclusao'] for p in pareceres).most_common())}")

    # G6 bipartido relator -> matéria
    G6 = nx.DiGraph(name="G6_relatoria")
    for p in pareceres:
        G6.add_node(p["relator"], tipo="Vereador", label=nome(p["relator"]))
        G6.add_node(f"M_{p['materia']}", tipo="Materia", label=p["tipo"])
        G6.add_edge(p["relator"], f"M_{p['materia']}", comissao=p["comissao"],
                    conclusao=p["conclusao"], data=p["data"])
    with open(GRAFOS / "G6.pkl", "wb") as f:
        pickle.dump(G6, f)
    (GRAFOS / "G6.json").write_text(json.dumps({
        "nodes": [{"id": n, **d} for n, d in G6.nodes(data=True)],
        "edges": [{"source": u, "target": v, **d} for u, v, d in G6.edges(data=True)],
    }, ensure_ascii=False), encoding="utf-8")

    # Concentração
    por_relator = Counter(p["relator"] for p in pareceres)
    total = sum(por_relator.values())
    top5 = por_relator.most_common(5)
    L.append(f"\nRelatores: {len(por_relator)} | Gini {gini(list(por_relator.values())):.2f} | "
             f"5 maiores: {sum(c for _, c in top5) / total:.0%} dos pareceres")
    L += [f"  {nome(v):28s} {c:4d}" for v, c in por_relator.most_common(10)]

    # Relator -> Autor
    RA = nx.DiGraph()
    for p in pareceres:
        for a in p["autores"]:
            if a == p["relator"]:
                continue
            w = RA.get_edge_data(p["relator"], a, {"weight": 0})["weight"]
            RA.add_edge(p["relator"], a, weight=w + 1)
    L.append(f"\nGrafo Relator -> Autor: {RA.number_of_nodes()} nós, {RA.number_of_edges()} arestas")

    pr = nx.pagerank(RA.reverse(copy=True), weight="weight")
    hubs, auths = nx.hits(RA, max_iter=1000)
    L.append("\nPageRank (autor -> relator), os 10 relatores mais centrais:")
    L += [f"  {nome(v):28s} {s:.3f}" for v, s in sorted(pr.items(), key=lambda x: -x[1])[:10]]
    L.append("\nHITS hubs (relatam projetos de autores centrais):")
    L += [f"  {nome(v):28s} {s:.3f}" for v, s in sorted(hubs.items(), key=lambda x: -x[1])[:10]]
    L.append("\nHITS authorities (autores relatados por relatores centrais):")
    L += [f"  {nome(v):28s} {s:.3f}" for v, s in sorted(auths.items(), key=lambda x: -x[1])[:10]]

    # Quem relata o Executivo
    exec_rel = Counter(p["relator"] for p in pareceres if EXECUTIVO in p["autores"])
    n_exec = sum(exec_rel.values())
    L.append(f"\nPareceres em projetos do Executivo: {n_exec}, por {len(exec_rel)} relatores; "
             f"5 maiores: {sum(c for _, c in exec_rel.most_common(5)) / n_exec:.0%}")
    L += [f"  {nome(v):28s} {c:4d}" for v, c in exec_rel.most_common(10)]

    # Parecer × desfecho (por matéria)
    por_mat = defaultdict(list)
    for p in pareceres:
        por_mat[(p["materia"], p["tipo"], p["virou_lei"])].append(p["conclusao"])
    L.append("\nParecer × desfecho, por tipo (matérias com algum parecer):")
    for tipo in ("Projeto de Lei Ordinária", "Projeto de Lei do Executivo"):
        mats = [(c, lei) for (m, t, lei), c in por_mat.items() if t == tipo]
        contra = [lei for c, lei in mats if any("Contr" in x for x in c)]
        favor = [lei for c, lei in mats if c and all("Favor" in x for x in c)]
        L.append(f"  {tipo}: {len(mats)} matérias | todos favoráveis -> lei "
                 f"{np.mean(favor):.0%} (n={len(favor)}) | algum contrário -> lei "
                 f"{np.mean(contra) if contra else float('nan'):.0%} (n={len(contra)})")

    # Onde nascem os contrários, e quem os dá na CLJ
    plo = [p for p in pareceres if p["tipo"] == "Projeto de Lei Ordinária"]
    contra = Counter(p["comissao"] for p in plo if p["conclusao"] == "Contrário")
    por_comissao = Counter(p["comissao"] for p in plo)
    L.append("\nPareceres contrários em PLO, por comissão:")
    L += [f"  {c:55s} {n:4d} de {por_comissao[c]}" for c, n in contra.most_common(5)]

    clj = [p for p in plo if "Legislação e Justiça" in p["comissao"]]
    rel_clj = Counter(p["relator"] for p in clj)
    contra_clj = Counter(p["relator"] for p in clj if p["conclusao"] == "Contrário")
    L.append(f"\nComissão de Legislação e Justiça (PLO): {len(clj)} pareceres, {len(rel_clj)} relatores")
    L += [f"  {nome(v):28s} {n:4d} pareceres, {contra_clj[v]:3d} contrários ({contra_clj[v] / n:.0%})"
          for v, n in rel_clj.most_common(5)]

    ano_clj = Counter(p["data"][:4] for p in clj)
    contra_ano = Counter(p["data"][:4] for p in clj if p["conclusao"] == "Contrário")
    L.append("Taxa de parecer contrário na CLJ (PLO), por ano do parecer:")
    L += [f"  {a}: {contra_ano[a] / n:.0%} ({contra_ano[a]} de {n})" for a, n in sorted(ano_clj.items())]

    clj_todos = Counter(p["relator"] for p in pareceres if "Legislação e Justiça" in p["comissao"])
    v, n = clj_todos.most_common(1)[0]
    L.append(f"Comissão de Legislação e Justiça (todos os tipos): {sum(clj_todos.values())} pareceres; "
             f"o maior relator ({nome(v)}) deu {n} ({n / sum(clj_todos.values()):.0%})")

    L.append("\nComissões dos 8 maiores relatores:")
    for v, n in por_relator.most_common(8):
        cs = Counter(p["comissao"].replace("Comissão de ", "") for p in pareceres if p["relator"] == v)
        L.append(f"  {nome(v):22s} {n:4d} | " + "; ".join(f"{k[:28]} {c}" for k, c in cs.most_common(2)))

    # Taxa de PLO com algum contrário, por 1º autor
    por_plo = defaultdict(list)
    for p in plo:
        if p["autores"]:
            por_plo[(p["materia"], p["autores"][0])].append(p["conclusao"])
    autor = defaultdict(lambda: [0, 0])
    for (_, a), cs in por_plo.items():
        autor[a][0] += any(c == "Contrário" for c in cs)
        autor[a][1] += 1
    L.append("\nPLOs com algum parecer contrário, por 1º autor (n ≥ 15):")
    L += [f"  {nome(a):28s} {k:3d}/{n:3d}  {k / n:.0%}"
          for a, (k, n) in sorted(autor.items(), key=lambda x: -x[1][0] / x[1][1]) if n >= 15]

    texto = "\n".join(L)
    print(texto)
    OUT.mkdir(exist_ok=True)
    (OUT / "relatorias.txt").write_text(texto + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
