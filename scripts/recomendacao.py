#!/usr/bin/env python3
"""Recomendação para a plataforma: projetos parecidos e vereadores por tema.

Comandos:

  python scripts/recomendacao.py similares <id_materia> [-k 10]
      Projetos mais parecidos pelo texto da ementa (TF-IDF, cosseno), com
      autores e temas em comum como explicação.

  python scripts/recomendacao.py duplicatas
      Pares de projetos com similaridade ≥ LIMIAR_DUPLICATA, classificados
      (texto idêntico ou quase; mesmo autor ou não; quantos viraram lei).

  python scripts/recomendacao.py vereadores [--temas saude educacao] [--busca "iluminação"]
      Quem legisla sobre o assunto: PageRank personalizado no grafo
      Vereador–Matéria–Tema (todas as matérias), partindo dos temas e/ou das
      matérias cuja ementa contém as palavras buscadas. Ao lado do ranking:
      quantas matérias, quantos PLOs, quantas leis e quantas são simbólicas,
      porque volume não é qualidade.

  python scripts/recomendacao.py exportar
      Gera os arquivos para a plataforma em resultados/recomendacao/ e o
      Spearman entre o ranking e a contagem de projetos por tema
      (spearman_ppr_contagem.txt).

Projetos = tipos que tramitam como projeto (PLO, PLE, PDL, Resolução, Emenda à
Lei Orgânica, Lei Complementar).
"""
import argparse
import csv
import glob
import html
import json
import re
import unicodedata
from collections import Counter
from pathlib import Path

import networkx as nx
from scipy.stats import spearmanr
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.neighbors import NearestNeighbors

from diagnostico_sucesso import SIMBOLICA

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "dados" / "18-legislatura"
GRAFOS = ROOT / "grafos"
OUT = ROOT / "resultados" / "recomendacao"

TIPOS_PROJETO = {
    "Projeto de Lei Ordinária", "Projeto de Lei do Executivo", "Projeto de Decreto Legislativo",
    "Projeto de Resolução", "Projeto de Emenda à Lei Orgânica", "Projeto de Lei Complementar",
}
LIMIAR_DUPLICATA = 0.75
# Rotina administrativa: texto repetido por natureza, não é duplicata de mérito
ROTINA = re.compile(r"ausentar do Pa[ií]s|remunera[cç][aã]o d|reajuste|opera[cç][aã]o de cr[eé]dito"
                    r"|desafetar|abre cr[eé]dito|cr[eé]dito (adicional|especial|suplementar)", re.IGNORECASE)
ALPHA_PPR = 0.7  # prob. de seguir andando; 1 − alpha = volta ao ponto de partida


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def sem_acento(s):
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()


class Base:
    """Matérias, autores, temas e leis, carregados uma vez."""

    def __init__(self):
        vereadores = load(DATA / "vereadores" / "_index.json")["items"]
        self.nome_id = {v[k]: v["id"] for v in vereadores for k in ("title", "description") if v.get(k)}
        self.rotulo = {v["id"]: v["title"] for v in vereadores}
        self.temas = load(GRAFOS / "temas_materias.json")
        self.leis = set()
        for f in glob.glob(str(DATA / "normas" / "detalhe" / "*.json")):
            for m in load(f).get("materia") or []:
                self.leis.add(m.get("@id", "").rstrip("/").split("/")[-1])

        self.materias = {}
        for m in load(DATA / "materias" / "_index.json")["items"]:
            self.materias[str(m["id"])] = {
                "titulo": m.get("title", ""),
                "tipo": m.get("title", "").split(" nº")[0],
                "ementa": " ".join(html.unescape(html.unescape(m.get("description") or "")).split()),
                "autores": [self.nome_id[a["title"]] for a in m.get("authorship") or []
                            if a.get("title") in self.nome_id],
                "autoria": [a.get("title", "") for a in m.get("authorship") or []],
                "data": m.get("date", "")[:10],
            }

    def temas_de(self, mid):
        return [t for t in self.temas.get(mid, []) if t != "outros"]


# ---------------------------------------------------------------- 1. similares

class Similares:
    def __init__(self, base):
        self.b = base
        self.ids = [i for i, m in base.materias.items() if m["tipo"] in TIPOS_PROJETO and m["ementa"]]
        textos = [base.materias[i]["ementa"] for i in self.ids]
        self.X = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True,
                                 strip_accents="unicode").fit_transform(textos)
        self.nn = NearestNeighbors(metric="cosine").fit(self.X)
        self.pos = {i: k for k, i in enumerate(self.ids)}

    def vizinhos(self, mid, k=10):
        dist, idx = self.nn.kneighbors(self.X[self.pos[mid]], n_neighbors=k + 1)
        a = self.b.materias[mid]
        saida = []
        for d, j in zip(dist[0], idx[0]):
            outro = self.ids[j]
            if outro == mid:
                continue
            o = self.b.materias[outro]
            saida.append({
                "materia": outro,
                "titulo": o["titulo"],
                "ementa": o["ementa"],
                "similaridade": round(1 - d, 3),
                "virou_lei": outro in self.b.leis,
                "autores_em_comum": [self.b.rotulo[v] for v in set(a["autores"]) & set(o["autores"])],
                "temas_em_comum": sorted(set(self.b.temas_de(mid)) & set(self.b.temas_de(outro))),
            })
        return saida[:k]

    def duplicatas(self):
        dist, idx = self.nn.kneighbors(self.X, n_neighbors=6)
        pares = set()
        for k, (ds, js) in enumerate(zip(dist, idx)):
            for d, j in zip(ds, js):
                if j != k and 1 - d >= LIMIAR_DUPLICATA:
                    pares.add((min(k, j), max(k, j), round(1 - d, 3)))
        linhas = []
        for k, j, s in sorted(pares, key=lambda p: -p[2]):
            a, o = self.b.materias[self.ids[k]], self.b.materias[self.ids[j]]
            mesmo_autor = bool(set(a["autoria"]) & set(o["autoria"]))
            leis = (self.ids[k] in self.b.leis) + (self.ids[j] in self.b.leis)
            rotina = bool(ROTINA.search(a["ementa"]) and ROTINA.search(o["ementa"]))
            linhas.append({
                "similaridade": s,
                "categoria": "rotina administrativa" if rotina
                else "texto idêntico" if s >= 0.98 else "quase idêntico",
                "mesmo_autor": "sim" if mesmo_autor else "não",
                "viraram_lei": leis,
                "projeto_a": a["titulo"], "autoria_a": "; ".join(a["autoria"]), "ementa_a": a["ementa"],
                "projeto_b": o["titulo"], "autoria_b": "; ".join(o["autoria"]), "ementa_b": o["ementa"],
            })
        return linhas


# ---------------------------------------------------------------- 2. vereadores

class Vereadores:
    """Grafo Vereador–Projeto–Tema só com projetos: quem legisla, não quem pede.
    Requerimentos (51 mil, quase todos pedidos ao Executivo) entram só como
    coluna de contexto."""

    def __init__(self, base):
        self.b = base
        self.G = nx.Graph()
        for mid, m in base.materias.items():
            if m["tipo"] not in TIPOS_PROJETO:
                continue
            for v in m["autores"]:
                self.G.add_edge(v, f"M_{mid}")
            for t in base.temas_de(mid):
                self.G.add_edge(f"M_{mid}", f"T_{t}")

    def casam(self, temas, busca):
        padrao = re.compile(r"\b(" + "|".join(re.escape(sem_acento(t)) for t in busca) + r")\b") if busca else None
        return {mid for mid, m in self.b.materias.items()
                if (padrao and padrao.search(sem_acento(m["ementa"])))
                or set(temas) & set(self.b.temas_de(mid))}

    def ranking(self, temas=(), busca=(), n=10):
        casadas = self.casam(temas, busca)
        partida = {f"T_{t}" for t in temas if f"T_{t}" in self.G}
        if busca:
            partida |= {f"M_{mid}" for mid in casadas if f"M_{mid}" in self.G}
        if not partida:
            raise SystemExit("Nenhum projeto encontrado para esses temas/palavras.")

        pr = nx.pagerank(self.G, alpha=ALPHA_PPR, personalization={p: 1 for p in partida})
        por_autor = {}
        for mid in casadas:
            for v in self.b.materias[mid]["autores"]:
                por_autor.setdefault(v, []).append(mid)
        linhas = []
        for v in sorted((v for v in self.b.rotulo if v in self.G), key=lambda v: -pr[v])[:n]:
            minhas = [self.b.materias[mid] | {"id": mid} for mid in por_autor.get(v, [])]
            projetos = [m for m in minhas if m["tipo"] in TIPOS_PROJETO]
            plos = [m for m in projetos if m["tipo"] == "Projeto de Lei Ordinária"]
            leis = [m for m in plos if m["id"] in self.b.leis]
            linhas.append({
                "vereador": self.b.rotulo[v], "ppr": round(pr[v], 5),
                "projetos": len(projetos), "plos": len(plos), "leis": len(leis),
                "leis_simbolicas": sum(bool(SIMBOLICA.search(m["ementa"])) for m in leis),
                "requerimentos": sum(m["tipo"] == "Requerimento" for m in minhas),
            })
        n_proj = sum(self.b.materias[mid]["tipo"] in TIPOS_PROJETO for mid in casadas)
        return linhas, n_proj


# ---------------------------------------------------------------- CLI

def imprimir_ranking(linhas, n_proj):
    print(f"{n_proj} projetos casam com a busca\n")
    print(f"{'#':>2} {'Vereador':24s} {'PPR':>7s} {'projetos':>9s} {'PLOs':>5s} {'leis':>5s} "
          f"{'simbólicas':>11s} {'requerim.':>10s}")
    for i, l in enumerate(linhas, 1):
        print(f"{i:>2} {l['vereador']:24s} {l['ppr']:7.4f} {l['projetos']:9d} {l['plos']:5d} "
              f"{l['leis']:5d} {l['leis_simbolicas']:11d} {l['requerimentos']:10d}")


def exportar(base):
    OUT.mkdir(parents=True, exist_ok=True)
    sim = Similares(base)
    (OUT / "projetos_similares.json").write_text(json.dumps(
        {mid: sim.vizinhos(mid, 5) for mid in sim.ids}, ensure_ascii=False), encoding="utf-8")

    dup = sim.duplicatas()
    with open(OUT / "duplicatas.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=dup[0].keys())
        w.writeheader()
        w.writerows(dup)

    ver = Vereadores(base)
    todos = sorted({t for ts in base.temas.values() for t in ts if t != "outros"})
    por_tema = {t: ver.ranking(temas=[t])[0] for t in todos}
    (OUT / "vereadores_por_tema.json").write_text(
        json.dumps(por_tema, ensure_ascii=False, indent=1), encoding="utf-8")

    # O PageRank personalizado muda a ordem da simples contagem de projetos?
    linhas = ["Spearman entre PPR e nº de projetos no tema, nos 10 primeiros do ranking", ""]
    for t, ranking in por_tema.items():
        rho = spearmanr([l["ppr"] for l in ranking], [l["projetos"] for l in ranking])[0]
        linhas.append(f"{t:22s} {rho:5.2f}")
    (OUT / "spearman_ppr_contagem.txt").write_text("\n".join(linhas) + "\n", encoding="utf-8")
    print(f"Exportado em {OUT}: {len(sim.ids)} projetos com similares, "
          f"{len(dup)} pares de duplicatas, {len(todos)} temas")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("similares"); s.add_argument("materia"); s.add_argument("-k", type=int, default=10)
    sub.add_parser("duplicatas")
    v = sub.add_parser("vereadores")
    v.add_argument("--temas", nargs="*", default=[]); v.add_argument("--busca", nargs="*", default=[])
    v.add_argument("-n", type=int, default=10)
    sub.add_parser("exportar")
    args = ap.parse_args()

    base = Base()
    if args.cmd == "similares":
        m = base.materias[args.materia]
        print(f"{m['titulo']}: {m['ementa']}\n")
        for r in Similares(base).vizinhos(args.materia, args.k):
            extra = "; ".join(filter(None, [
                "lei" if r["virou_lei"] else "",
                "autor em comum: " + ", ".join(r["autores_em_comum"]) if r["autores_em_comum"] else "",
                "temas: " + ", ".join(r["temas_em_comum"]) if r["temas_em_comum"] else ""]))
            print(f"  {r['similaridade']:.2f}  {r['titulo']}  [{extra}]\n        {r['ementa'][:110]}")
    elif args.cmd == "duplicatas":
        dup = Similares(base).duplicatas()
        print(f"{len(dup)} pares com similaridade ≥ {LIMIAR_DUPLICATA}")
        print("Por categoria:", dict(Counter(d["categoria"] for d in dup)))
        merito = [d for d in dup if d["categoria"] != "rotina administrativa"]
        print(f"Sem rotina ({len(merito)} pares):")
        print("  mesmo autor:", dict(Counter(d["mesmo_autor"] for d in merito)))
        print("  quantos do par viraram lei:", dict(Counter(d["viraram_lei"] for d in merito)))
        print("\nAutores diferentes, mesmo texto:")
        for d in [d for d in merito if d["mesmo_autor"] == "não"]:
            print(f"\n  {d['similaridade']:.2f} {d['projeto_a']} ({d['autoria_a']}) × "
                  f"{d['projeto_b']} ({d['autoria_b']})\n    {d['ementa_a'][:120]}")
    elif args.cmd == "vereadores":
        imprimir_ranking(*Vereadores(base).ranking(args.temas, args.busca, args.n))
    else:
        exportar(base)


if __name__ == "__main__":
    main()
