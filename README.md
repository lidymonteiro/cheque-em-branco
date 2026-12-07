# Cheque em Branco: Raio-X da Câmara de Vereadores do Recife

Módulo de **jurimetria e grafos** da plataforma cívica *Cheque em Branco*, cujo objetivo é
permitir que a população acompanhe como os vereadores que elegeu de fato atuaram e votaram.

Esta parte coleta e analisa os **dados abertos da 18ª Legislatura** da Câmara Municipal do
Recife (eleição 15/11/2020, mandato de 01/01/2021 a 31/12/2024) e explora o uso de
**aprendizagem de máquina com grafos** sobre eles.

## Fonte dos dados

API JSON pública da Câmara (`https://e-processo.recife.pe.leg.br`), sem autenticação.
A documentação oficial de cada endpoint está em [`docs/api/`](docs/api/) (arquivos `.odt`).

> **Bug de cache da API**: endpoints por *querystring* (`@@materias`, `@@normas`) têm um
> cache do servidor que ignora os parâmetros `ano`/`tipo` (chave = `path + page`, TTL ~20 s).
> A coleta desses endpoints é *cache-aware* (espera o TTL + valida o `description`). Endpoints
> por *path* são confiáveis. Detalhes em [`docs/plano-grafos.md`](docs/plano-grafos.md).

## Setup

```bash
git clone https://github.com/lidymonteiro/cheque-em-branco.git
cd cheque-em-branco

python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

## Como rodar a coleta

```bash
python scripts/coleta_vereadores.py       # 49 vereadores + perfis completos
python scripts/coleta_sessoes.py          # 871 sessões + votação + presença
python scripts/coleta_materias.py         # 53.775 matérias (cache-aware, ~20 min)
python scripts/coleta_normas.py           # 842 normas (cache-aware)
python scripts/coleta_normas_detalhe.py   # detalhe das normas (vínculo matéria->lei)
python scripts/coleta_comissoes.py        # 18 comissões (composição histórica)
python scripts/coleta_materias_detalhe.py # detalhe de 1.986 matérias (pareceres de comissão)
python scripts/medir_eixos.py             # medições de viabilidade (lê só arquivos locais)
```

- [`scripts/api.py`](scripts/api.py) :  cliente HTTP compartilhado (`requests` com retry/timeout).
- Os coletores de sessões, normas-detalhe e matérias-detalhe são **resumíveis** (pulam arquivos já salvos).
- O perfil do vereador traz só as 10 primeiras relatorias (paginação por querystring, afetada
  pelo bug de cache). Por isso os pareceres vêm do detalhe de cada matéria (`committeeOpinion`),
  que é por path: de 335 para 2.801 pareceres com relator identificado.
- Os nomes de campo são **os originais da API** (compatibilidade). PDFs: só os links.

## Estrutura dos dados

```
dados/18-legislatura/
├── _meta.json                 # proveniência da coleta
├── legislatura.json
├── vereadores/   _index.json + {id}.json
├── sessoes/      _index.json + {id}.json, {id}_votacao.json, {id}_presenca.json
├── materias/     _index.json + detalhe/{id}.json   # pareceres de comissão
├── normas/       _index.json + detalhe/{id}.json
└── comissoes/    _index.json + {id}.json
```

| Dataset                                             | Volume    |
| --------------------------------------------------- | --------- |
| Vereadores                                          | 49 perfis |
| Sessões (+votação+presença)                     | 871       |
| Matérias (todos os tipos)                          | 53.775    |
| Normas (lista + detalhe)                            | 842       |
| Comissões (com períodos)                          | 18        |
| Pareceres de comissão (detalhe de 1.986 matérias) | 2.801     |

## Como rodar as análises

Depois da coleta, na ordem (cada script lê as saídas dos anteriores):

```bash
# grafos -> grafos/
python scripts/classificar_temas.py       # temas por dicionário de termos (15 temas)
python scripts/monta_grafos.py            # nove grafos: networkx (pickle), GraphML e JSON
python scripts/comunidades.py             # Louvain e Leiden x partidos (ARI/NMI, permutação)
python scripts/node2vec_autoria.py        # embeddings no grafo Vereador–Matéria–Tema

# análises e modelos -> resultados/
python scripts/metricas_descritivas.py    # densidade, agrupamento, homofilia partidária
python scripts/relatorias.py              # concentração das relatorias, PageRank, HITS
python scripts/diagnostico_sucesso.py     # GEE do sucesso legislativo + base_sucesso.csv
python scripts/gnn_sucesso.py             # Tarefa 1: aprovação (GraphSAGE x MLP x logística)
python scripts/predicao_autoria.py        # Tarefa 2: previsão de arestas de autoria
python scripts/predicao_coautoria.py      # Tarefa 3: novas coautorias
python scripts/recomendacao.py exportar   # projetos parecidos e vereadores por tema
python scripts/figuras_artigo.py          # figuras de rede (resultados/figuras/)
```

- Divisão temporal em todas as tarefas (treino no passado, teste no futuro); redes neurais com
  5 sementes fixas.
- Validação manual do marcador de lei simbólica: `python scripts/validacao_simbolica.py amostra`
  gera a planilha cega para dois codificadores; `... avaliar` calcula o kappa de Cohen. Critérios
  em [`docs/codebook-lei-simbolica.md`](docs/codebook-lei-simbolica.md).

## Principais resultados

- **O que vira lei é simbólico**: 52% dos projetos de lei ordinária (PLOs) simbólicos de vereador
  viraram lei (257 de 498), contra 6% dos substantivos (50 de 795).
- **O parecer decide**: nenhum PLO de vereador com parecer contrário virou lei (218 projetos);
  40% dos que tiveram só pareceres favoráveis viraram (694).
- **O grafo não melhora a previsão de aprovação**: GraphSAGE heterogêneo com AUC 0,88, contra 0,89
  do mesmo modelo sem arestas e 0,90 da regressão logística sobre o texto.
- **O texto acha o autor**: na previsão de autoria, o kNN sobre TF-IDF acerta o autor de primeira
  em 48% das matérias novas, contra 28% da melhor GNN.
- **Partido pesa sobretudo no voto**: pares do mesmo partido concordam em 88,7% das votações
  divergentes, contra 77,6% entre partidos; as comunidades da rede não reproduzem os partidos.

As saídas completas de cada análise estão em [`resultados/`](resultados/).

## Painel interativo

A rede de coautoria pode ser explorada em
[https://inspiradanacomputacao.com/rede-coautoria-vereadores/](https://inspiradanacomputacao.com/rede-coautoria-vereadores/): colorir por comunidade ou
partido, filtrar pelo peso das conexões e consultar os parceiros de cada vereador.

## Documentação

- [`docs/plano-grafos.md`](docs/plano-grafos.md) : modelo de grafo, eixos, plano de ML.
- [`docs/analise-exploratoria.md`](docs/analise-exploratoria.md) : resumo técnico da base e do potencial de ML.
- [`docs/codebook-lei-simbolica.md`](docs/codebook-lei-simbolica.md) : critérios do marcador de lei simbólica.
- [`docs/api/`](docs/api/) : documentação oficial dos endpoints.

## Status

Coleta, grafos, análises descritivas e as três tarefas de aprendizado em grafos concluídas.
Próximos passos: validação manual do marcador de lei simbólica e classificação de base e oposição
por vereador.
