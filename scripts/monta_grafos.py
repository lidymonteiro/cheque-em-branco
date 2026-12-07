#!/usr/bin/env python3
"""Constrói os grafos da 18ª Legislatura (Recife, 2021–2024).

Lê os JSONs coletados em dados/18-legislatura/ e gera:
  - Grafos networkx (pickle)
  - GraphML para Gephi
  - JSON de nós/arestas para consumo geral

Grafos construídos (ver docs/plano-grafos.md):
  G1  Co-votação (Vereador–Vereador, 172 contestadas)
  G3  Co-autoria (Vereador–Vereador, peso = coassinaturas)
  G4  Bipartido autoria (Vereador × Matéria)
  G5  Co-comissão (Vereador–Vereador via comissão/período 18ª leg.)
  G6  Relatoria: montado por scripts/relatorias.py (não aqui)
  G8  Genealogia de normas (Norma -> Norma: altera/revoga)
  G9  Matéria -> Norma (sucesso legislativo)
  Co-ausência (Vereador–Vereador, faltas simultâneas)

Uso:
  python scripts/monta_grafos.py          # constrói tudo
  python scripts/monta_grafos.py --only G3 G1  # só alguns
"""
import json
import glob
import pickle
import argparse
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path

import networkx as nx

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "dados" / "18-legislatura"
OUT = ROOT / "grafos"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_if_exists(path):
    p = DATA / path
    return load_json(p) if p.exists() else None


def vereadores_index():
    """Retorna dict id(int) -> {title, description, partido, mandato, votos, cod_autor}."""
    raw = load_if_exists("vereadores/_index.json") or {"items": []}
    return {v["id"]: v for v in raw["items"]}


def vereador_detalhe(vid):
    p = DATA / f"vereadores/{vid}.json"
    return load_json(p) if p.exists() else None


def nome_para_id(vereadores):
    """Mapa nome -> id do vereador (para reconciliar autoria, que vem por nome)."""
    mapa = {}
    for vid, v in vereadores.items():
        for campo in ("title", "description"):
            nome = v.get(campo)
            if nome:
                mapa[nome] = vid
    return mapa


def autores_ids(item, nome_id):
    """IDs de vereadores que são autores de uma matéria. Ignora autores não-vereadores."""
    ids = []
    for a in item.get("authorship") or []:
        vid = nome_id.get(a.get("title"))
        if vid is not None:
            ids.append(vid)
    return ids


def sessoes_votacao_files():
    return sorted(glob.glob(str(DATA / "sessoes" / "*_votacao.json")))


def sessoes_presenca_files():
    return sorted(glob.glob(str(DATA / "sessoes" / "*_presenca.json")))


def normas_detalhe_files():
    return sorted(glob.glob(str(DATA / "normas" / "detalhe" / "*.json")))


def comissoes_files():
    return sorted(glob.glob(str(DATA / "comissoes" / "[0-9]*.json")))


def add_vereador_attrs(G, vereadores):
    """Adiciona atributos básicos aos nós de vereador."""
    for vid in G.nodes:
        v = vereadores.get(vid, {})
        G.nodes[vid]["label"] = v.get("title", str(vid))
        partidos = v.get("partido", [])
        G.nodes[vid]["partido"] = partidos[0]["token"] if partidos else ""
        G.nodes[vid]["mandato"] = v.get("mandato", "")
        G.nodes[vid]["votos"] = v.get("votos", 0)


def salvar(G, nome, label=""):
    """Salva grafo em pickle, GraphML e JSON de nós/arestas."""
    OUT.mkdir(parents=True, exist_ok=True)
    base = OUT / nome

    with open(base.with_suffix(".pkl"), "wb") as f:
        pickle.dump(G, f)

    # GraphML precisa de tipos primitivos
    Gc = G.copy()
    for _, d in Gc.nodes(data=True):
        for k, v in list(d.items()):
            if isinstance(v, (list, dict)):
                d[k] = json.dumps(v, ensure_ascii=False)
    for _, _, d in Gc.edges(data=True):
        for k, v in list(d.items()):
            if isinstance(v, (list, dict)):
                d[k] = json.dumps(v, ensure_ascii=False)
    nx.write_graphml(Gc, str(base.with_suffix(".graphml")))

    # JSON leve
    nos = []
    for n, d in G.nodes(data=True):
        nos.append({"id": n, **d})
    arestas = []
    for u, v, d in G.edges(data=True):
        arestas.append({"source": u, "target": v, **d})
    j = {"nodes": nos, "edges": arestas}
    base.with_suffix(".json").write_text(
        json.dumps(j, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    n, m = G.number_of_nodes(), G.number_of_edges()
    info = f"  {nome}: {n} nós, {m} arestas"
    if label:
        info += f" ({label})"
    print(info)


def resumo(G, nome):
    """Imprime resumo rápido de um grafo."""
    n, m = G.number_of_nodes(), G.number_of_edges()
    if n > 1 and not G.is_directed():
        dens = nx.density(G)
        print(f"  densidade: {dens:.4f}")
    if m > 0 and not G.is_directed():
        pesos = [d.get("weight", 1) for _, _, d in G.edges(data=True)]
        print(f"  peso min/max/med: {min(pesos)}/{max(pesos)}/{sum(pesos)/len(pesos):.1f}")


# ---------------------------------------------------------------------------
# Construtores de grafo
# ---------------------------------------------------------------------------

def build_G3_coautoria(vereadores, nome_id, materias):
    """G3: Co-autoria (Vereador–Vereador, peso = nº de coassinaturas)."""
    G = nx.Graph(name="G3_coautoria")
    pares = Counter()
    for item in materias.get("items", []):
        ids = autores_ids(item, nome_id)
        if len(ids) >= 2:
            for a, b in combinations(sorted(ids), 2):
                pares[(a, b)] += 1
    for (a, b), w in pares.items():
        G.add_edge(a, b, weight=w)
    add_vereador_attrs(G, vereadores)
    return G


def build_G4_bipartido_autoria(vereadores, nome_id, materias):
    """G4: Bipartido Vereador × Matéria (arestas AUTOR_DE)."""
    G = nx.Graph(name="G4_bipartido_autoria")
    for item in materias.get("items", []):
        mid = item["id"]
        ids = autores_ids(item, nome_id)
        if not ids:
            continue
        m_node = f"M_{mid}"
        G.add_node(m_node, bipartite=1, tipo="Materia",
                   label=item.get("title", "")[:80],
                   date=item.get("date", ""))
        first_author_name = (item.get("authorship") or [{}])[0].get("title", "")
        for i, vid in enumerate(ids):
            G.add_node(vid, bipartite=0, tipo="Vereador")
            G.add_edge(vid, m_node, primeiro_autor=(i == 0))
    for vid in [n for n, d in G.nodes(data=True) if d.get("bipartite") == 0]:
        v = vereadores.get(vid, {})
        G.nodes[vid]["label"] = v.get("title", str(vid))
        partidos = v.get("partido", [])
        G.nodes[vid]["partido"] = partidos[0]["token"] if partidos else ""
    return G


def build_G5_cocomissao(vereadores):
    """G5: Co-comissão (Vereador–Vereador via comissão, períodos da 18ª legislatura)."""
    G = nx.Graph(name="G5_cocomissao")
    pares = Counter()
    for f in comissoes_files():
        com = load_json(f)
        cid = com["id"]
        for periodo in com.get("periodos", []):
            if periodo.get("end", "") < "2021-01-01":
                continue
            if periodo.get("start", "") > "2024-12-31":
                continue
            membros = []
            for m in periodo.get("items", []):
                try:
                    vid = int(m["id"])
                except (ValueError, KeyError):
                    continue
                membros.append(vid)
                G.add_node(vid)
            for a, b in combinations(sorted(membros), 2):
                pares[(a, b)] += 1
    for (a, b), w in pares.items():
        G.add_edge(a, b, weight=w)
    add_vereador_attrs(G, vereadores)
    return G


def build_G1_covotacao(vereadores):
    """G1: Co-votação (concordância nas nominais contestadas)."""
    G = nx.Graph(name="G1_covotacao")
    concordancia = Counter()
    discordancia = Counter()
    for f in sessoes_votacao_files():
        sessao = load_json(f)
        for item in sessao.get("items", []):
            # Não filtra por tipo_votacao == "Nominal": 18 votações contestadas
            # têm voto individual registrado sem essa marcação na API.
            for bloco in item.get("votos", []):
                cont = bloco.get("contrario", [])
                abst = bloco.get("abstencao", [])
                if not cont and not abst:
                    continue
                votos = {}
                for v in bloco.get("favoravel", []):
                    try:
                        votos[int(v["id"])] = "Sim"
                    except (ValueError, KeyError):
                        pass
                for v in cont:
                    try:
                        votos[int(v["id"])] = "Nao"
                    except (ValueError, KeyError):
                        pass
                for v in abst:
                    try:
                        votos[int(v["id"])] = "Abst"
                    except (ValueError, KeyError):
                        pass
                votantes = sorted(votos.keys())
                for a, b in combinations(votantes, 2):
                    if votos[a] == votos[b]:
                        concordancia[(a, b)] += 1
                    else:
                        discordancia[(a, b)] += 1
    todos = set(concordancia.keys()) | set(discordancia.keys())
    for a, b in todos:
        c = concordancia[(a, b)]
        d = discordancia[(a, b)]
        total = c + d
        agreement = c / total if total else 0
        G.add_edge(a, b, weight=agreement, concordancias=c, discordancias=d, total=total)
    add_vereador_attrs(G, vereadores)
    return G


def build_coausencia(vereadores):
    """Co-ausência: Vereador–Vereador, peso = nº de sessões faltadas juntos."""
    G = nx.Graph(name="coausencia")
    pares = Counter()
    for f in sessoes_presenca_files():
        d = load_json(f)
        ausentes = set()
        for momento in ("ordemDia", "chamadaRegimental"):
            for bloco in d.get(momento) or []:
                for v in bloco.get("ausentes") or []:
                    if isinstance(v, dict) and v.get("id"):
                        try:
                            ausentes.add(int(v["id"]))
                        except ValueError:
                            ausentes.add(v["id"])
            if ausentes:
                break
        if len(ausentes) >= 2:
            for a, b in combinations(sorted(ausentes), 2):
                pares[(a, b)] += 1
    for (a, b), w in pares.items():
        G.add_edge(a, b, weight=w)
    add_vereador_attrs(G, vereadores)
    return G


def build_G9_materia_norma(nome_id, materias):
    """G9: Matéria -> Norma (sucesso legislativo)."""
    G = nx.DiGraph(name="G9_materia_norma")
    for f in normas_detalhe_files():
        norma = load_json(f)
        nid = norma["id"]
        n_node = f"N_{nid}"
        G.add_node(n_node, tipo="Norma",
                   label=norma.get("title", "")[:80],
                   data=norma.get("data_norma", ""))
        for mat in norma.get("materia") or []:
            mat_id = mat.get("@id", "").rstrip("/").split("/")[-1]
            if not mat_id:
                continue
            m_node = f"M_{mat_id}"
            G.add_node(m_node, tipo="Materia",
                       label=mat.get("description", "")[:80])
            G.add_edge(m_node, n_node, rel="VIROU_LEI")
            for a in mat.get("autoria") or []:
                nome = a.get("title")
                vid = nome_id.get(nome)
                if vid is not None:
                    G.add_node(vid, tipo="Vereador", label=nome)
                    G.add_edge(vid, m_node, rel="AUTOR_DE",
                               primeiro_autor=a.get("primeiro_autor", False))
    return G


def build_G8_genealogia_normas():
    """G8: Genealogia de normas (Norma -> Norma: altera/revoga)."""
    G = nx.DiGraph(name="G8_genealogia_normas")
    for f in normas_detalhe_files():
        norma = load_json(f)
        nid = norma["id"]
        n_node = f"N_{nid}"
        G.add_node(n_node, label=norma.get("title", "")[:80],
                   data=norma.get("data_norma", ""))
        for ref in norma.get("normas_vinculadas") or []:
            ref_id = ref.get("id") or ref.get("@id", "").rstrip("/").split("/")[-1]
            if not ref_id:
                continue
            ref_node = f"N_{ref_id}"
            G.add_node(ref_node)
            tipo_vinculo = ref.get("tipo_vinculo", ref.get("title", "vincula"))
            G.add_edge(n_node, ref_node, tipo_vinculo=tipo_vinculo)
        for ref in norma.get("normas_referidas_por_esta") or []:
            ref_id = ref.get("id") or ref.get("@id", "").rstrip("/").split("/")[-1]
            if ref_id:
                ref_node = f"N_{ref_id}"
                G.add_node(ref_node)
                G.add_edge(n_node, ref_node, tipo_vinculo="refere")
        for ref in norma.get("normas_que_referem_esta") or []:
            ref_id = ref.get("id") or ref.get("@id", "").rstrip("/").split("/")[-1]
            if ref_id:
                ref_node = f"N_{ref_id}"
                G.add_node(ref_node)
                G.add_edge(ref_node, n_node, tipo_vinculo="referida_por")
    return G


def build_features(vereadores, nome_id, materias):
    """Calcula features de nó para cada vereador. Retorna dict vid -> features."""
    feats = {}
    # Autorias por vereador
    autorias = Counter()
    for item in materias.get("items", []):
        for vid in autores_ids(item, nome_id):
            autorias[vid] += 1

    # Presença
    total_sessoes = 0
    presencas = Counter()
    for f in sessoes_presenca_files():
        d = load_json(f)
        presentes = set()
        for momento in ("ordemDia", "chamadaRegimental"):
            for bloco in d.get(momento) or []:
                for v in bloco.get("presentes") or []:
                    if isinstance(v, dict) and v.get("id"):
                        try:
                            presentes.add(int(v["id"]))
                        except ValueError:
                            pass
            if presentes:
                break
        if presentes:
            total_sessoes += 1
            for vid in presentes:
                presencas[vid] += 1

    # Leis emplacadas
    leis = Counter()
    for f in normas_detalhe_files():
        norma = load_json(f)
        for mat in norma.get("materia") or []:
            for a in mat.get("autoria") or []:
                vid = nome_id.get(a.get("title"))
                if vid is not None:
                    leis[vid] += 1

    # Relatorias
    relatorias = Counter()
    for vid in vereadores:
        det = vereador_detalhe(vid)
        if det:
            rels_raw = det.get("relatorias") or []
            rels = rels_raw.get("items", []) if isinstance(rels_raw, dict) else rels_raw
            relatorias[vid] = len(rels)

    # Filiações (trocas de partido)
    trocas = {}
    for vid in vereadores:
        det = vereador_detalhe(vid)
        if det:
            fils = det.get("filiacoes") or []
            trocas[vid] = max(0, len(fils) - 1)

    for vid, v in vereadores.items():
        partidos = v.get("partido", [])
        feats[vid] = {
            "id": vid,
            "nome": v.get("title", ""),
            "partido": partidos[0]["token"] if partidos else "",
            "mandato": v.get("mandato", ""),
            "votos": v.get("votos", 0),
            "autorias": autorias[vid],
            "relatorias": relatorias.get(vid, 0),
            "leis": leis[vid],
            "taxa_presenca": presencas[vid] / total_sessoes if total_sessoes else 0,
            "sessoes_presente": presencas[vid],
            "total_sessoes_com_presenca": total_sessoes,
            "trocas_partido": trocas.get(vid, 0),
        }
    return feats


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

BUILDERS = {
    "G3": ("Co-autoria", lambda v, n, m: build_G3_coautoria(v, n, m)),
    "G4": ("Bipartido autoria", lambda v, n, m: build_G4_bipartido_autoria(v, n, m)),
    "G5": ("Co-comissão", lambda v, n, m: build_G5_cocomissao(v)),
    "G1": ("Co-votação", lambda v, n, m: build_G1_covotacao(v)),
    # G6 (relatoria) é montado por relatorias.py, a partir do detalhe das matérias:
    # o perfil do vereador só traz a 1ª página (10) de relatorias.
    "G8": ("Genealogia normas", lambda v, n, m: build_G8_genealogia_normas()),
    "G9": ("Matéria->Norma", lambda v, n, m: build_G9_materia_norma(n, m)),
    "coausencia": ("Co-ausência", lambda v, n, m: build_coausencia(v)),
}


def main():
    parser = argparse.ArgumentParser(description="Monta grafos da 18ª Legislatura")
    parser.add_argument("--only", nargs="+", choices=list(BUILDERS.keys()),
                        help="Construir apenas estes grafos")
    args = parser.parse_args()

    print("Carregando dados base...")
    vereadores = vereadores_index()
    nome_id = nome_para_id(vereadores)
    materias = load_if_exists("materias/_index.json") or {"items": []}
    print(f"  {len(vereadores)} vereadores, {len(materias['items'])} matérias")

    to_build = args.only or list(BUILDERS.keys())

    print(f"\nConstruindo {len(to_build)} grafos...\n")
    for key in to_build:
        label, builder = BUILDERS[key]
        print(f"[{key}] {label}")
        G = builder(vereadores, nome_id, materias)
        salvar(G, key, label)
        resumo(G, key)
        print()

    # Features de nó
    print("[features] Calculando features de vereador...")
    feats = build_features(vereadores, nome_id, materias)
    OUT.mkdir(parents=True, exist_ok=True)
    feat_path = OUT / "features_vereador.json"
    feat_path.write_text(
        json.dumps(list(feats.values()), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"  {len(feats)} vereadores -> {feat_path}")
    print("\nPronto. Arquivos em:", OUT)


if __name__ == "__main__":
    main()
