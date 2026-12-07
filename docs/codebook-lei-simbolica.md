# Codebook: lei simbólica vs. substantiva

> Regras para codificar à mão a amostra de validação do classificador de lei
> simbólica. A planilha é `resultados/validacao/amostra_lei_simbolica.csv`.
> Não abra `gabarito_lei_simbolica.csv` antes de terminar: ele tem a previsão
> do classificador e enviesaria a codificação.

## Pergunta

Para cada projeto, responda: **o efeito principal desta lei é declaratório ou
honorífico?**

- `S` (simbólica): a lei nomeia, homenageia, celebra ou declara, sem criar
  obrigação, direito, proibição ou serviço.
- `N` (substantiva): a lei muda o que alguém deve, pode ou recebe.

## Regra de decisão

Aplique os passos na ordem e pare no primeiro que se encaixa:

1. Se o projeto cria obrigação, proibição ou direito para alguém (cidadão,
   empresa ou poder público), codifique `N`.
2. Se o projeto altera ou revoga uma lei, codifique `N`, exceto quando a
   alteração só muda um nome (passo 4).
3. Se o projeto cria programa, política ou serviço com regras de
   funcionamento, codifique `N`.
4. Se o projeto só declara, nomeia ou homenageia, codifique `S`.

## Exemplos

| Ementa (resumida)                                                    | Código | Por quê                                  |
| -------------------------------------------------------------------- | :----: | ---------------------------------------- |
| Institui o Dia Municipal do Frevo no calendário oficial              |   S    | Data comemorativa                        |
| Declara Patrimônio Cultural Imaterial o grupo de maracatu X          |   S    | Declaração                               |
| Denomina Praça Fulano de Tal a praça situada no bairro Y             |   S    | Nome                                     |
| Altera o nome da Rua Bom Jesus da Lapa para Rua Irmã Adélia          |   S    | Alteração que só muda nome (passo 4)     |
| Concede título de cidadão do Recife                                  |   S    | Honraria                                 |
| Declara de utilidade pública a associação X                          |   S    | Declaração                               |
| Institui o Outubro Rosa Pet                                          |   S    | Campanha sem obrigação                   |
| Obriga pet shops a afixar comprovante de capacitação                 |   N    | Obrigação a particular (passo 1)         |
| Assegura acompanhante em consultas ginecológicas                     |   N    | Direito (passo 1)                        |
| Altera a lei de licenciamento de postos de combustível               |   N    | Altera regra (passo 2)                   |
| Revoga a lei que regula o horário de funcionamento de padarias       |   N    | Revogação (passo 2)                      |
| Institui o Código de Defesa do Empreendedor                          |   N    | Política com regras (passo 3)            |

## Casos difíceis

- **Campanha que obriga alguém.** "Institui a campanha X e obriga as escolas a
  realizar atividades" tem obrigação: codifique `N`.
- **Reconhecimento de atividade.** "Reconhece o grafitismo como manifestação
  cultural" sem outras regras é declaração: codifique `S`. Se o mesmo projeto
  também libera ou regula a atividade em espaço público, codifique `N`.
- **Programa vago.** "Institui o programa X" sem regras na ementa: marque
  `duvida = S` e, se puder, leia o texto do projeto antes de decidir.

## Como preencher

| Coluna           | O que escrever                                                     |
| ---------------- | ------------------------------------------------------------------ |
| `cod1_simbolica` | `S` ou `N`, pela primeira pessoa                                   |
| `cod2_simbolica` | `S` ou `N`, pela segunda pessoa, sem ver a coluna anterior         |
| `consenso`       | Só nas discordâncias: `S` ou `N` decidido pelas duas em conjunto   |
| `duvida`         | `S` quando a ementa não basta para decidir                         |
| `obs`            | Livre                                                              |

Codifique pela ementa, que é o que o classificador vê. Consulte o texto
completo só quando marcar dúvida.

Depois de preencher, rode:

```bash
python scripts/validacao_simbolica.py avaliar
```

O script reporta o kappa de Cohen entre as duas pessoas, a precisão por classe,
a sensibilidade estimada e os erros do classificador. Para o artigo, um kappa
acima de 0,8 é concordância forte.
