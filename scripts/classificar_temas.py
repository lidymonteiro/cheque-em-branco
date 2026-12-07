#!/usr/bin/env python3
"""Classifica matérias por tema usando dicionário de termos.

Lê dados/18-legislatura/materias/_index.json e gera:
  - grafos/temas_materias.json  (matéria_id -> lista de temas)
  - grafos/G_temas.json         (grafo Vereador -> Tema, peso = nº matérias)
  - grafos/G_temas.graphml      (idem, para Gephi)
  - grafos/distribuicao_temas.json (estatísticas)

Cada matéria pode ter mais de um tema (ex.: "esgoto na escola" = saneamento + educação).
Matérias sem match vão para "outros".
"""
import json
import re
import pickle
from collections import Counter, defaultdict
from pathlib import Path

import networkx as nx

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "dados" / "18-legislatura"
OUT = ROOT / "grafos"

# ---------------------------------------------------------------------------
# Dicionário de temas
# ---------------------------------------------------------------------------

TEMAS = {
    "infraestrutura": [
        "pavimenta", "recapeamento", "calçamento", "escadaria", "corrimão",
        "construção", "muro de contenção", "muro de arrimo", "rampa", "ponte",
        "passarela", "requalificação", "terraplanagem", "paralelepípedo",
        "asfalto", "calçada", "coberta", "encosta",
    ],
    "saneamento": [
        "esgoto", "drenagem", "canaleta", "galeria", "desobstrução",
        "tampa de esgoto", "bueiro", "fossa", "rede de esgoto",
    ],
    "limpeza_urbana": [
        "limpeza", "capinação", "varrição", "entulho", "coleta de lixo",
        "retirada de lixo", "lixeira",
    ],
    "agua": [
        "compesa", "abastecimento", "fornecimento de água",
        "falta de água", "caixa d'água", "água potável",
    ],
    "transito_mobilidade": [
        "cttu", "trânsito", "sinalização", "semáforo", "estacionamento",
        "transporte", "ônibus", "ciclovia", "acessibilidade", "mobilidade",
        "faixa de pedestre", "lombada", "redutor de velocidade",
    ],
    "iluminacao": [
        "iluminação", "poste", "luminária", "celpe", "neoenergia",
        "luz pública",
    ],
    "meio_ambiente": [
        "poda", "árvore", "meio ambiente", "arborização", "área verde",
        "sustentab", "ambiental", "desmatamento", "reflorestamento",
    ],
    "saude": [
        "saúde", "hospital", " upa ", "posto de saúde", "vacinação",
        " sus ", "médic", "enferm", "clínica", "leito", "atendimento médico",
        "urgência", "emergência", "farmácia", "mental",
    ],
    "educacao": [
        "educa", "escola", "escolar", "ensino", "creche", "professor",
        "aluno", "merenda", "alfabetiza", "universid", "pedagog",
        "estudante", "magistério",
    ],
    "seguranca": [
        "policiamento", "segurança", "defesa social", "guarda municipal",
        "violência", "câmera", "vigilância", "criminalidade", "assalto",
        "delegacia",
    ],
    "cultura_esporte": [
        "cultura", "cultural", "esporte", "esportiv", "museu", "teatro",
        "patrimônio", "carnaval", "festa", "lazer", "turismo", "artístic",
        "musical", "biblioteca", "frevo", "maracatu",
    ],
    "assistencia_social": [
        "assistência social", "moradia", "habitação", "vulnerab",
        "inclusão", "pessoa com deficiência", "idoso", "criança",
        "adolescente", "mulher", "lgbtq", "igualdade", "direitos humanos",
        "sem-teto", "população de rua",
    ],
    "homenagens": [
        "título de cidadão", "título de cidadã", "medalha", "mérito",
        "aplausos", "congratulações", "voto de pesar", "homenag",
        "cidadão do recife", "cidadã do recife", "cidadão recifense",
    ],
    "denominacao": [
        "denomina", "próxima rua a ser construída", "designação de nome",
    ],
    "calendario": [
        "calendário oficial", "calendário de eventos",
    ],
}

# Pré-compila regex para cada tema
TEMA_PATTERNS = {}
for tema, termos in TEMAS.items():
    pattern = "|".join(re.escape(t) for t in termos)
    TEMA_PATTERNS[tema] = re.compile(pattern, re.IGNORECASE)

# Padrão especial: "institui.*dia (municipal|do|da)" para calendário
CALENDARIO_EXTRA = re.compile(
    r"institui.{0,30}dia\s+(municipal|do|da|dos|das)\b", re.IGNORECASE
)


def classificar(texto):
    """Retorna lista de temas que casam com o texto."""
    if not texto:
        return ["outros"]
    temas = []
    for tema, pat in TEMA_PATTERNS.items():
        if pat.search(texto):
            temas.append(tema)
    if CALENDARIO_EXTRA.search(texto) and "calendario" not in temas:
        temas.append("calendario")
    return temas or ["outros"]


def nome_para_id():
    raw = json.loads((DATA / "vereadores/_index.json").read_text())
    mapa = {}
    for v in raw["items"]:
        for campo in ("title", "description"):
            nome = v.get(campo)
            if nome:
                mapa[nome] = v["id"]
    return mapa


def main():
    materias = json.loads((DATA / "materias/_index.json").read_text())
    items = materias["items"]
    nome_id = nome_para_id()

    # Classificar cada matéria
    mat_temas = {}
    tema_count = Counter()
    tema_tipo = defaultdict(Counter)
    for it in items:
        mid = it["id"]
        texto = (it.get("description") or "") + " " + (it.get("title") or "")
        temas = classificar(texto)
        mat_temas[mid] = temas
        tipo = it.get("title", "").split(" nº")[0]
        for t in temas:
            tema_count[t] += 1
            tema_tipo[t][tipo] += 1

    # Estatísticas
    total = len(items)
    outros = sum(1 for ts in mat_temas.values() if ts == ["outros"])
    cobertura = 1 - outros / total

    print(f"Total matérias: {total}")
    print(f"Classificadas: {total - outros} ({cobertura:.1%})")
    print(f"Sem tema (outros): {outros}")
    print()
    print("Distribuição por tema:")
    for t, c in tema_count.most_common():
        pct = c / total * 100
        print(f"  {t:25s} {c:>6d}  ({pct:.1f}%)")

    # Grafo Vereador -> Tema
    G = nx.DiGraph(name="G_temas")
    vereador_tema = defaultdict(Counter)
    for it in items:
        mid = it["id"]
        temas = mat_temas[mid]
        autores = []
        for a in it.get("authorship") or []:
            vid = nome_id.get(a.get("title"))
            if vid is not None:
                autores.append(vid)
        for vid in autores:
            for t in temas:
                vereador_tema[vid][t] += 1

    # Adicionar nós e arestas
    ver_index = json.loads((DATA / "vereadores/_index.json").read_text())
    ver_map = {v["id"]: v for v in ver_index["items"]}

    for vid, temas in vereador_tema.items():
        v = ver_map.get(vid, {})
        G.add_node(vid, tipo="Vereador", label=v.get("title", str(vid)),
                   partido=(v.get("partido") or [{}])[0].get("token", ""))
        for tema, peso in temas.items():
            t_node = f"T_{tema}"
            G.add_node(t_node, tipo="Tema", label=tema)
            G.add_edge(vid, t_node, weight=peso, rel="ATUA_EM")

    # Salvar
    OUT.mkdir(parents=True, exist_ok=True)

    # temas_materias.json
    (OUT / "temas_materias.json").write_text(
        json.dumps(mat_temas, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # distribuicao_temas.json
    dist = {
        "total": total,
        "cobertura": cobertura,
        "por_tema": dict(tema_count.most_common()),
        "por_tema_tipo": {t: dict(c.most_common(5)) for t, c in tema_tipo.items()},
    }
    (OUT / "distribuicao_temas.json").write_text(
        json.dumps(dist, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # Grafo
    with open(OUT / "G_temas.pkl", "wb") as f:
        pickle.dump(G, f)

    Gc = G.copy()
    for _, d in Gc.nodes(data=True):
        for k, v in list(d.items()):
            if isinstance(v, (list, dict)):
                d[k] = json.dumps(v, ensure_ascii=False)
    nx.write_graphml(Gc, str(OUT / "G_temas.graphml"))

    nos = [{"id": n, **d} for n, d in G.nodes(data=True)]
    arestas = [{"source": u, "target": v, **d} for u, v, d in G.edges(data=True)]
    (OUT / "G_temas.json").write_text(
        json.dumps({"nodes": nos, "edges": arestas}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print(f"\nGrafo Vereador->Tema: {G.number_of_nodes()} nós, {G.number_of_edges()} arestas")
    print(f"Arquivos em: {OUT}")


if __name__ == "__main__":
    main()
