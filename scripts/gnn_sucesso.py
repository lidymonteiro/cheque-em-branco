#!/usr/bin/env python3
"""ML em grafos: prever, na apresentação, se um PLO de vereador vira lei.

Só entra o que existe no dia em que o projeto é apresentado: texto da ementa,
temas, marcador de lei simbólica (derivado do texto), autores e coautores.
Pareceres de comissão ficam de fora: são o próprio mecanismo da aprovação.

Divisão temporal: treino 2021–2022, teste 2023. 2024 fica de fora (censura:
pouco tempo de tramitação). Validação para early stopping: 20% do treino.

Modelos, todos com a mesma informação do projeto:
  1. Logística: TF-IDF da ementa + temas.
  2. Logística + autor: (1) + 1º autor (one-hot) + taxa de sucesso do autor no
     treino (suavizada).
  3. MLP: texto (SVD 64) + temas, sem grafo.
  4. GNN heterogênea (GraphSAGE via to_hetero) no grafo Matéria–Vereador–Tema:
     mesma entrada do MLP, mais o que chega pelas arestas (autores, coautores,
     temas e os outros projetos deles). GNN − MLP = contribuição do grafo.

MLP e GNN rodam com 5 seeds (média, mín, máx). Logísticas têm IC 95% por
bootstrap no teste.

Saída: resultados/gnn_sucesso.txt
"""
import json
from pathlib import Path

import numpy as np
import pandas as pd
import torch
import torch.nn.functional as F
from scipy.sparse import csr_matrix, hstack
from sklearn.decomposition import TruncatedSVD
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, roc_auc_score
from sklearn.preprocessing import OneHotEncoder
from torch_geometric.data import HeteroData
from torch_geometric.nn import SAGEConv, to_hetero
import torch_geometric.transforms as T

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "dados" / "18-legislatura"
OUT = ROOT / "resultados"

ANOS_TREINO, ANO_TESTE = (2021, 2022), 2023
SEEDS = [42, 7, 123, 2024, 31]
N_BOOT = 1000
HIDDEN, EPOCAS, PACIENCIA = 64, 300, 40


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def montar():
    base = pd.read_csv(OUT / "base_sucesso.csv", dtype={"materia": str})
    base = base[base.ano <= ANO_TESTE].reset_index(drop=True)
    vereadores = load(DATA / "vereadores" / "_index.json")["items"]
    nome_id = {v[k]: v["id"] for v in vereadores for k in ("title", "description") if v.get(k)}
    materias = {str(m["id"]): m for m in load(DATA / "materias" / "_index.json")["items"]}

    base["ementa"] = base.materia.map(lambda i: materias[i].get("description") or "")
    base["autores"] = base.materia.map(lambda i: sorted({
        nome_id[a["title"]] for a in materias[i].get("authorship") or [] if a.get("title") in nome_id}))
    temas = [c for c in base if c.startswith("tema_")] + ["simbolica"]
    treino = base.ano.isin(ANOS_TREINO).to_numpy()
    teste = (base.ano == ANO_TESTE).to_numpy()
    return base, temas, treino, teste


def metricas(y, p, rng=None):
    auc, ap = roc_auc_score(y, p), average_precision_score(y, p)
    if rng is None:
        return auc, ap, None
    idx = np.arange(len(y))
    boots = []
    for _ in range(N_BOOT):
        b = rng.choice(idx, len(idx))
        if y[b].min() != y[b].max():
            boots.append(roc_auc_score(y[b], p[b]))
    return auc, ap, np.percentile(boots, [2.5, 97.5])


def logisticas(base, temas, treino, teste, rng):
    tfidf = TfidfVectorizer(min_df=3, ngram_range=(1, 2), sublinear_tf=True)
    tfidf.fit(base.ementa[treino])
    X_txt = hstack([tfidf.transform(base.ementa), csr_matrix(base[temas].to_numpy(float))]).tocsr()

    # Autor: one-hot do 1º autor e taxa de sucesso no treino, suavizada para a média
    oh = OneHotEncoder(handle_unknown="ignore").fit(base.loc[treino, ["autor"]])
    prior = base.virou_lei[treino].mean()
    g = base[treino].groupby("autor").virou_lei.agg(["sum", "size"])
    taxa = ((g["sum"] + 5 * prior) / (g["size"] + 5)).to_dict()
    taxa_autor = base.autor.map(taxa).fillna(prior).to_numpy()[:, None]
    X_aut = hstack([X_txt, oh.transform(base[["autor"]]), csr_matrix(taxa_autor)]).tocsr()

    y = base.virou_lei.to_numpy()
    # Checagem: temas e marcador simbólico foram desenhados olhando os dados;
    # "só texto" mostra quanto o modelo acha sozinho, só com o treino.
    X_so_texto = tfidf.transform(base.ementa)
    out = {"Só marcador simbólico (regra)": metricas(y[teste], base.simbolica.to_numpy()[teste].astype(float), rng)}
    for nome, X in (("Logística: só texto", X_so_texto), ("Logística: texto + temas", X_txt),
                    ("Logística: + autor", X_aut)):
        m = LogisticRegression(max_iter=5000, C=1.0).fit(X[treino], y[treino])
        out[nome] = metricas(y[teste], m.predict_proba(X[teste])[:, 1], rng)
        if nome == "Logística: só texto":
            coef = sorted(zip(m.coef_[0], tfidf.get_feature_names_out()))
            out["_termos"] = ([t for _, t in coef[-10:]][::-1], [t for _, t in coef[:10]])
    return out, tfidf


def grafo(base, temas, treino, tfidf):
    svd = TruncatedSVD(64, random_state=42).fit(tfidf.transform(base.ementa[treino]))
    x_mat = np.hstack([svd.transform(tfidf.transform(base.ementa)), base[temas].to_numpy(float)])

    vereadores = sorted({a for aut in base.autores for a in aut})
    v_idx = {v: i for i, v in enumerate(vereadores)}
    autoria = [(v_idx[a], i) for i, aut in enumerate(base.autores) for a in aut]
    tema_cols = [c for c in temas if c != "simbolica"]
    tem = [(i, j) for j, c in enumerate(tema_cols) for i in np.flatnonzero(base[c].to_numpy())]

    d = HeteroData()
    d["materia"].x = torch.tensor(x_mat, dtype=torch.float)
    d["vereador"].x = torch.eye(len(vereadores))
    d["tema"].x = torch.eye(len(tema_cols))
    d["vereador", "autora", "materia"].edge_index = torch.tensor(autoria, dtype=torch.long).T
    d["materia", "tem", "tema"].edge_index = torch.tensor(tem, dtype=torch.long).T
    d["materia"].y = torch.tensor(base.virou_lei.to_numpy(), dtype=torch.float)
    return T.ToUndirected()(d)


class SAGE(torch.nn.Module):
    def __init__(self):
        super().__init__()
        self.c1 = SAGEConv((-1, -1), HIDDEN)
        self.c2 = SAGEConv((-1, -1), HIDDEN)
        self.out = torch.nn.Linear(HIDDEN, 1)

    def forward(self, x, edge_index):
        x = F.dropout(F.relu(self.c1(x, edge_index)), 0.3, self.training)
        x = F.relu(self.c2(x, edge_index))
        return self.out(x).squeeze(-1)


class MLP(torch.nn.Module):
    def __init__(self, dim):
        super().__init__()
        self.l1, self.l2 = torch.nn.Linear(dim, HIDDEN), torch.nn.Linear(HIDDEN, HIDDEN)
        self.out = torch.nn.Linear(HIDDEN, 1)

    def forward(self, x):
        x = F.dropout(F.relu(self.l1(x)), 0.3, self.training)
        return self.out(F.relu(self.l2(x))).squeeze(-1)


def treinar(modelo, prever, y, m_treino, m_val, m_teste):
    opt = torch.optim.Adam(modelo.parameters(), lr=0.01, weight_decay=5e-4)
    melhor, estado, espera = -1, None, 0
    for _ in range(EPOCAS):
        modelo.train()
        opt.zero_grad()
        F.binary_cross_entropy_with_logits(prever()[m_treino], y[m_treino]).backward()
        opt.step()
        modelo.eval()
        with torch.no_grad():
            p = prever()
        auc = roc_auc_score(y[m_val].numpy(), p[m_val].numpy())
        if auc > melhor:
            melhor, estado, espera = auc, {k: v.clone() for k, v in modelo.state_dict().items()}, 0
        else:
            espera += 1
            if espera >= PACIENCIA:
                break
    modelo.load_state_dict(estado)
    modelo.eval()
    with torch.no_grad():
        p = torch.sigmoid(prever())[m_teste].numpy()
    return metricas(y[m_teste].numpy(), p)


def neurais(dados, treino, teste):
    y = dados["materia"].y
    out = {"MLP (sem grafo)": [], "GNN heterogênea": []}
    for seed in SEEDS:
        torch.manual_seed(seed)
        rng = np.random.default_rng(seed)
        idx_treino = np.flatnonzero(treino)
        val = rng.choice(idx_treino, len(idx_treino) // 5, replace=False)
        m_val = torch.zeros(len(y), dtype=torch.bool); m_val[val] = True
        m_treino = torch.tensor(treino) & ~m_val
        m_teste = torch.tensor(teste)

        x = dados["materia"].x
        mlp = MLP(x.shape[1])
        out["MLP (sem grafo)"].append(treinar(mlp, lambda: mlp(x), y, m_treino, m_val, m_teste))

        torch.manual_seed(seed)
        gnn = to_hetero(SAGE(), dados.metadata(), aggr="mean")
        with torch.no_grad():
            gnn(dados.x_dict, dados.edge_index_dict)  # inicializa camadas lazy
        prever = lambda: gnn(dados.x_dict, dados.edge_index_dict)["materia"]
        out["GNN heterogênea"].append(treinar(gnn, prever, y, m_treino, m_val, m_teste))
    return out


def main():
    rng = np.random.default_rng(42)
    base, temas, treino, teste = montar()
    L = [f"Treino {ANOS_TREINO}: {treino.sum()} PLOs ({base.virou_lei[treino].mean():.1%} viraram lei) | "
         f"teste {ANO_TESTE}: {teste.sum()} PLOs ({base.virou_lei[teste].mean():.1%})",
         f"Taxa de base no teste (AP do acaso): {base.virou_lei[teste].mean():.3f}", "",
         f"{'Modelo':32s} {'AUC-ROC':>8s}  {'IC 95% / mín–máx':>18s}  {'AP':>6s}"]

    logs, tfidf = logisticas(base, temas, treino, teste, rng)
    mais, menos = logs.pop("_termos")
    for nome, (auc, ap, ic) in logs.items():
        L.append(f"{nome:32s} {auc:8.3f}  {ic[0]:8.3f}–{ic[1]:.3f}  {ap:6.3f}")

    dados = grafo(base, temas, treino, tfidf)
    print(dados)
    for nome, res in neurais(dados, treino, teste).items():
        aucs, aps = [r[0] for r in res], [r[1] for r in res]
        L.append(f"{nome:32s} {np.mean(aucs):8.3f}  {min(aucs):8.3f}–{max(aucs):.3f}  {np.mean(aps):6.3f}")

    L += ["", "Termos que a logística só-texto mais liga a virar lei: " + ", ".join(mais),
          "Termos mais ligados a não virar: " + ", ".join(menos)]
    texto = "\n".join(L)
    print(texto)
    OUT.mkdir(exist_ok=True)
    (OUT / "gnn_sucesso.txt").write_text(texto + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
