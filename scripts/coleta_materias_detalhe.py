#!/usr/bin/env python3
"""Coleta o detalhe (/@@materias/{id}) dos projetos que passam por comissão.

Motivo: as relatorias no perfil do vereador vêm paginadas de 10 em 10 e a
paginação é por querystring, que o cache da API quebra. O detalhe da matéria é
por path (confiável) e traz os pareceres de comissão completos
(committeeOpinion: comissão, "Relatoria de X", conclusão, data) e a tramitação.

Só os tipos com relatoria: PLO, PLE, PDL, Resolução, Emenda à Lei Orgânica,
Lei Complementar e Veto. Retoma de onde parou: pula arquivos já salvos.

Saída: dados/18-legislatura/materias/detalhe/{id}.json
"""
import json
import time
from pathlib import Path

from api import get, save

DATA = Path(__file__).resolve().parent.parent / "dados" / "18-legislatura" / "materias"
OUT = DATA / "detalhe"
TIPOS = {
    "Projeto de Lei Ordinária",
    "Projeto de Lei do Executivo",
    "Projeto de Decreto Legislativo",
    "Projeto de Resolução",
    "Projeto de Emenda à Lei Orgânica",
    "Projeto de Lei Complementar",
    "Veto",
}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    items = json.loads((DATA / "_index.json").read_text(encoding="utf-8"))["items"]
    alvo = [str(m["id"]) for m in items if m.get("title", "").split(" nº")[0] in TIPOS]
    faltam = [i for i in alvo if not (OUT / f"{i}.json").exists()]
    print(f"{len(alvo)} matérias dos tipos com relatoria; faltam {len(faltam)}")

    erros = []
    for n, mid in enumerate(faltam, 1):
        try:
            save(OUT / f"{mid}.json", get(f"/@@materias/{mid}"))
        except Exception as e:
            erros.append(mid)
            print(f"  ERRO {mid}: {e}")
        if n % 100 == 0:
            print(f"  {n}/{len(faltam)}")
        time.sleep(0.3)  # gentil com o servidor
    print(f"Pronto. {len(faltam) - len(erros)} salvas, {len(erros)} erros: {erros[:20]}")


if __name__ == "__main__":
    main()
