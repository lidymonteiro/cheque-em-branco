#!/usr/bin/env python3
"""Previsão de arestas no grafo bipartido Vereador–Matéria: quem apresentaria
esta matéria?

Por que autoria e não coassinatura: só 20 projetos de lei têm mais de um
vereador como autor em 2021–2024 (5 em 2023–24). Prever coassinatura não tem
dados; prever autoria tem dezenas de milhares de arestas.

Tarefa: para cada matéria nova (2023–2024), ordenar os vereadores em
exercício no ano pela chance de serem autores. Só entra o que existe na
apresentação: texto da ementa e temas (derivados do texto).

Divisão temporal (não RandomLinkSplit, que misturaria futuro no treino):
  - treino: matérias até 2022; 30% delas têm a aresta de autoria tirada do
    grafo e viram supervisão (o modelo não pode ver a resposta pela aresta);
    10% viram validação para early stopping; o resto passa mensagem.
  - teste: matérias de 2023–2024, sem aresta de autoria no grafo. Recebem
    mensagem só pelos temas, que as ligam às matérias antigas e aos autores.

Modelos:
  1. Popularidade: quantas matérias o vereador apresentou até 2022.
  2. Perfil TF-IDF: cosseno entre a ementa e o centróide das matérias do
     vereador até 2022.
  3. kNN TF-IDF: as 20 matérias antigas mais parecidas votam no autor.
  4. Duas torres (MLP): ementa (SVD 64) + temas -> vetor; vereador -> vetor
     aprendido; produto interno. Sem grafo.
  5. GNN heterogênea (GraphSAGE via to_hetero) no grafo Vereador–Matéria–Tema,
     mesma entrada do MLP, decoder de produto interno. GNN − MLP = grafo.
  6. GNN + grafo kNN: (5) mais arestas matéria -> matéria, ligando cada matéria
     às 20 matérias antigas de ementa mais parecida. A mensagem chega ao autor
     em dois saltos (matéria nova <- parecida <- autor), como no kNN de texto.

Métricas por matéria: MRR, Hits@1, Hits@5 (entre ~40 candidatos) e AUC-ROC
sobre todos os pares. Separado para projetos e requerimentos.

Saída: resultados/predicao_autoria.txt
"""
import json
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F
from scipy.sparse import csr_matrix
from sklearn.decomposition import TruncatedSVD
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics import roc_auc_score
from sklearn.preprocessing import normalize
from torch_geometric.data import HeteroData
from torch_geometric.nn import SAGEConv, to_hetero
import torch_geometric.transforms as T

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "dados" / "18-legislatura"
OUT = ROOT / "resultados"

CORTE = "2022"
SEEDS = [42, 7, 123, 2024, 31]
HIDDEN, EPOCAS, PACIENCIA, LR = 64, 300, 30, 0.01
K_VIZINHOS = 20


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def montar():
    vereadores = load(DATA / "vereadores" / "_index.json")["items"]
    nome_id = {v[k]: v["id"] for v in vereadores for k in ("title", "description") if v.get(k)}
    rotulo = {v["id"]: v["title"] for v in vereadores}
    temas = load(ROOT / "grafos" / "temas_materias.json")
    materias = []
    for m in load(DATA / "materias" / "_index.json")["items"]:
        autores = sorted({nome_id[a["title"]] for a in m.get("authorship") or [] if a.get("title") in nome_id})
        if autores:
            materias.append({
                "id": str(m["id"]), "ano": m["date"][:4], "ementa": m.get("description") or "",
                "requerimento": m["title"].startswith("Requerimento"),
                "autores": autores, "temas": [t for t in temas.get(str(m["id"]), []) if t != "outros"],
            })
    return materias, rotulo


def ranking(scores, m_idx, materias, v_idx, ativos):
    """MRR, Hits@1, Hits@5 e AUC, com candidatos = vereadores ativos no ano."""
    rr, h1, h5, ys, ps = [], [], [], [], []
    for linha, i in zip(scores, m_idx):
        m = materias[i]
        cand = ativos[m["ano"]]
        s = linha[cand]
        verdade = np.isin(cand, [v_idx[a] for a in m["autores"]])
        if not verdade.any():
            continue
        ordem = (-s).argsort(kind="stable")
        pos = np.flatnonzero(verdade[ordem])[0] + 1
        rr.append(1 / pos); h1.append(pos <= 1); h5.append(pos <= 5)
        ys.append(verdade); ps.append(s)
    auc = roc_auc_score(np.concatenate(ys), np.concatenate(ps))
    return {"MRR": np.mean(rr), "Hits@1": np.mean(h1), "Hits@5": np.mean(h5), "AUC": auc, "n": len(rr)}


class SAGE(torch.nn.Module):
    def __init__(self):
        super().__init__()
        self.c1 = SAGEConv((-1, -1), HIDDEN)
        self.c2 = SAGEConv((-1, -1), HIDDEN)

    def forward(self, x, edge_index):
        x = F.dropout(F.relu(self.c1(x, edge_index)), 0.3, self.training)
        return self.c2(x, edge_index)


class DuasTorres(torch.nn.Module):
    def __init__(self, dim, n_v):
        super().__init__()
        self.m = torch.nn.Sequential(torch.nn.Linear(dim, HIDDEN), torch.nn.ReLU(),
                                     torch.nn.Dropout(0.3), torch.nn.Linear(HIDDEN, HIDDEN))
        self.v = torch.nn.Embedding(n_v, HIDDEN)

    def forward(self, x_m):
        return {"materia": self.m(x_m), "vereador": self.v.weight}


def arestas_parecidas(X, treino, k, bloco=1000):
    """Liga cada matéria às k matérias do treino de ementa mais parecida
    (cosseno TF-IDF), sem ela mesma. Aresta vai do vizinho antigo para a
    matéria: só o passado manda mensagem, nunca o teste."""
    Xn = normalize(X)
    Xt = Xn[treino]
    origem, destino = [], []
    for ini in range(0, X.shape[0], bloco):
        S = (Xn[ini:ini + bloco] @ Xt.T).tocsr()
        for r in range(S.shape[0]):
            i = ini + r
            a, b = S.indptr[r], S.indptr[r + 1]
            viz, sim = treino[S.indices[a:b]], S.data[a:b]
            ok = viz != i
            viz, sim = viz[ok], sim[ok]
            top = viz[np.argsort(-sim)[:k]]
            origem.extend(top)
            destino.extend([i] * len(top))
    return torch.tensor([origem, destino])


def treinar(modulo, embed, sup, val, n_v, materias, v_idx, ativos, rng):
    """sup/val: arrays (materia_idx, vereador_idx). Amostra negativos uniformes."""
    opt = torch.optim.Adam(modulo.parameters(), lr=LR, weight_decay=5e-4)
    melhor, estado, espera = -1, None, 0
    sup_m, sup_v = torch.tensor(sup[:, 0]), torch.tensor(sup[:, 1])
    val_m = np.unique(val[:, 0])
    for _ in range(EPOCAS):
        modulo.train()
        opt.zero_grad()
        z = embed()
        neg_v = torch.tensor(rng.integers(0, n_v, len(sup_v)))
        pos = (z["materia"][sup_m] * z["vereador"][sup_v]).sum(-1)
        neg = (z["materia"][sup_m] * z["vereador"][neg_v]).sum(-1)
        loss = F.binary_cross_entropy_with_logits(torch.cat([pos, neg]),
                                                  torch.cat([torch.ones_like(pos), torch.zeros_like(neg)]))
        loss.backward()
        opt.step()
        modulo.eval()
        with torch.no_grad():
            z = embed()
            s = (z["materia"][val_m] @ z["vereador"].T).numpy()
        mrr = ranking(s, val_m, materias, v_idx, ativos)["MRR"]
        if mrr > melhor:
            melhor, estado, espera = mrr, {k: v.clone() for k, v in modulo.state_dict().items()}, 0
        else:
            espera += 1
            if espera >= PACIENCIA:
                break
    modulo.load_state_dict(estado)
    modulo.eval()
    with torch.no_grad():
        return embed()


def main():
    materias, rotulo = montar()
    vereadores = sorted({a for m in materias for a in m["autores"]})
    v_idx = {v: i for i, v in enumerate(vereadores)}
    n_v = len(vereadores)
    ano = np.array([m["ano"] for m in materias])
    treino = np.flatnonzero(ano <= CORTE)
    teste = np.flatnonzero(ano > CORTE)
    ativos = defaultdict(set)
    for m in materias:
        ativos[m["ano"]].update(v_idx[a] for a in m["autores"])
    ativos = {a: np.array(sorted(s)) for a, s in ativos.items()}

    # Texto: TF-IDF ajustado só no treino
    tfidf = TfidfVectorizer(min_df=3, ngram_range=(1, 2), sublinear_tf=True, strip_accents="unicode", max_features=50000)
    tfidf.fit([materias[i]["ementa"] for i in treino])
    X = tfidf.transform([m["ementa"] for m in materias])
    temas = sorted({t for m in materias for t in m["temas"]})
    t_idx = {t: i for i, t in enumerate(temas)}

    L = [f"{len(materias)} matérias com vereador autor; {n_v} vereadores; {len(temas)} temas",
         f"Treino (≤{CORTE}): {len(treino)} matérias | teste (2023–24): {len(teste)} "
         f"({sum(materias[i]['requerimento'] for i in teste)} requerimentos)",
         f"Candidatos por matéria: vereadores ativos no ano (média {np.mean([len(ativos[materias[i]['ano']]) for i in teste]):.0f})",
         ""]

    # Matriz de autoria do treino (matéria × vereador)
    linhas, cols = zip(*[(k, v_idx[a]) for k, i in enumerate(treino) for a in materias[i]["autores"]])
    A = csr_matrix((np.ones(len(linhas)), (linhas, cols)), shape=(len(treino), n_v))

    resultados = {}
    # 1. Popularidade
    pop = np.asarray(A.sum(0)).ravel()
    resultados["Popularidade"] = np.tile(pop, (len(teste), 1))
    # 2. Perfil TF-IDF (centróide)
    Xt = normalize(X[treino])
    centro = normalize(A.T @ Xt)
    resultados["Perfil TF-IDF (centróide)"] = (normalize(X[teste]) @ centro.T).toarray()
    # 3. kNN TF-IDF
    sim = normalize(X[teste]) @ Xt.T
    knn = np.zeros((len(teste), n_v))
    for r in range(sim.shape[0]):
        lin = sim.getrow(r)
        if lin.nnz:
            top = lin.indices[np.argsort(-lin.data)[:K_VIZINHOS]]
            knn[r] = np.asarray(A[top].T @ sim[r, top].T.toarray()).ravel()
    resultados[f"kNN TF-IDF (k={K_VIZINHOS})"] = knn + 1e-6 * pop  # desempate por popularidade

    # Features para os modelos neurais
    svd = TruncatedSVD(64, random_state=42).fit(X[treino])
    M_temas = np.zeros((len(materias), len(temas)))
    for i, m in enumerate(materias):
        for t in m["temas"]:
            M_temas[i, t_idx[t]] = 1
    x_m = torch.tensor(np.hstack([svd.transform(X), M_temas]), dtype=torch.float)
    tem = torch.tensor([(i, t_idx[t]) for i, m in enumerate(materias) for t in m["temas"]]).T
    parecidas = arestas_parecidas(X, treino, K_VIZINHOS)
    print(f"Grafo kNN: {parecidas.shape[1]} arestas matéria -> matéria")

    neurais = defaultdict(list)
    for seed in SEEDS:
        rng = np.random.default_rng(seed)
        torch.manual_seed(seed)
        papel = rng.random(len(treino))
        sup_i, val_i, mp_i = treino[papel < 0.3], treino[(papel >= 0.3) & (papel < 0.4)], treino[papel >= 0.4]
        arestas = lambda idx: np.array([(i, v_idx[a]) for i in idx for a in materias[i]["autores"]])
        sup, val, mp = arestas(sup_i), arestas(val_i), arestas(mp_i)

        def dados(arestas_mp, knn=False):
            d = HeteroData()
            d["materia"].x = x_m
            d["vereador"].x = torch.eye(n_v)
            d["tema"].x = torch.eye(len(temas))
            d["vereador", "autora", "materia"].edge_index = torch.tensor(arestas_mp[:, [1, 0]]).T
            d["materia", "tem", "tema"].edge_index = tem
            d = T.ToUndirected()(d)
            if knn:  # direcionada de propósito: passado -> matéria
                d["materia", "parecida", "materia"].edge_index = parecidas
            return d

        # 4. Duas torres
        torres = DuasTorres(x_m.shape[1], n_v)
        z = treinar(torres, lambda: torres(x_m), sup, val, n_v, materias, v_idx, ativos, rng)
        neurais["Duas torres (MLP, sem grafo)"].append((z["materia"][teste] @ z["vereador"].T).detach().numpy())

        # 5 e 6. GNN: treina com mp; no teste, todas as arestas do treino passam mensagem
        for nome, knn in (("GNN heterogênea (GraphSAGE)", False), ("GNN + grafo kNN de matérias", True)):
            torch.manual_seed(seed)
            d_treino = dados(mp, knn)
            gnn = to_hetero(SAGE(), d_treino.metadata(), aggr="mean")
            with torch.no_grad():
                gnn(d_treino.x_dict, d_treino.edge_index_dict)
            treinar(gnn, lambda: gnn(d_treino.x_dict, d_treino.edge_index_dict),
                    sup, val, n_v, materias, v_idx, ativos, rng)
            d_teste = dados(arestas(treino), knn)
            with torch.no_grad():
                z = gnn(d_teste.x_dict, d_teste.edge_index_dict)
            neurais[nome].append((z["materia"][teste] @ z["vereador"].T).detach().numpy())
        print(f"seed {seed} ok")

    grupos = {"Tudo": np.ones(len(teste), bool),
              "Projetos": np.array([not materias[i]["requerimento"] for i in teste]),
              "Requerimentos": np.array([materias[i]["requerimento"] for i in teste])}
    for g, filtro in grupos.items():
        idx = teste[filtro]
        L += [f"== {g} ({filtro.sum()} matérias) ==",
              f"{'Modelo':34s} {'MRR':>13s} {'Hits@1':>13s} {'Hits@5':>13s} {'AUC':>13s}"]
        n_cand = np.mean([len(ativos[materias[i]['ano']]) for i in idx])
        L.append(f"{'Acaso (esperado)':34s} {np.mean([np.mean(1 / np.arange(1, len(ativos[materias[i]['ano']]) + 1)) for i in idx]):13.3f} "
                 f"{1 / n_cand:13.3f} {5 / n_cand:13.3f} {0.5:13.3f}")
        for nome, s in resultados.items():
            r = ranking(s[filtro], idx, materias, v_idx, ativos)
            L.append(f"{nome:34s} " + " ".join(f"{r[k]:13.3f}" for k in ("MRR", "Hits@1", "Hits@5", "AUC")))
        for nome, lista in neurais.items():
            rs = [ranking(s[filtro], idx, materias, v_idx, ativos) for s in lista]
            L.append(f"{nome:34s} " + " ".join(
                f"{np.mean([r[k] for r in rs]):.3f} ({min(r[k] for r in rs):.2f}–{max(r[k] for r in rs):.2f})"
                for k in ("MRR", "Hits@1", "Hits@5", "AUC")))
        L.append("")
    L.append("Neurais: média de 5 seeds (mín–máx).")
    texto = "\n".join(L)
    print(texto)
    (OUT / "predicao_autoria.txt").write_text(texto + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
