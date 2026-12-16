#!/usr/bin/env python3
"""Conferências da gerente: o registro, o doc entregue contra o que o script gerou, e um relatório contra o outro.

Sem argumentos (dois cliques no arquivo ou "Run"), mostra um menu, imprime o resultado na tela, sem criar arquivos,
e espera um Enter antes de fechar a janela.
No menu, os arquivos podem ter qualquer nome: o registro, o resumo e o relatório são reconhecidos pelo conteúdo.
Com mais de um candidato, o menu pergunta qual; arquivo fora de resultado/ pode ser arrastado para a janela.

Uso:
    python conferir.py conferir GERADO.md ENTREGUE.md --fontes ARQUIVO [ARQUIVO ...] [--saida conferencia.md]
        1. trechos do doc entregue que mudaram ou são novos em relação ao gerado pelo script;
        2. números do doc entregue que não existem nas fontes (registro, achados, resumo);
        3. termos proibidos (form submit, top N, causa afirmada com "prova"/"confirma"...);
        4. estrutura (blocos, ordem, subseções, GA4 com "todos os canais").
    python conferir.py comparar RELATORIO.md RELATORIO.md [...] [--saida comparacao.md]
        compara os relatórios de segmentos: checagens binárias (estrutura, partes, plano, placeholders) e desvios de
        quantidade em relação à mediana (número de análises, palavras por lado, cautela).

Não julga se uma causa está certa. Isso é a validação do registro de aprofundamento, feita pela gerente.
Usa só a biblioteca padrão do Python (3.9 ou superior).
"""
import argparse
import difflib
import re
import statistics
import sys
import traceback
from pathlib import Path

import relatorio
from relatorio import PROIBIDAS

SECOES = ["resumo executivo", "blog", "site", "plano de ação"]
SUBSECOES = ["crescimentos", "quedas e anomalias", "padrões", "páginas zeradas", "dentro do esperado"]
ROTULOS_ALTO = ["o que mudou", "quanto pesa", "o que a investigação encontrou", "por quê", "o que significa", "o que fazer"]
CAUTELA = r"pode indicar|é consistente com|sugere|pode explicar|uma explicação possível|os dados não permitem"
NUMERO = re.compile(r"(?:(?<![\w/#.])[-−+](?P<s>\d[\d.]*(?:,\d+)?%?))|(?:(?<![\w/#.\-−+])(?P<u>\d[\d.]*(?:,\d+)?%?))")


def limpa(t):
    return re.sub(r"\s+", " ", t or "").strip()


def ler(caminho):
    return Path(caminho).read_text(encoding="utf-8-sig")


# ---------------------------------------------------------------- arquivos (o nome é livre; vale o conteúdo)
DESCRICAO = {"registro": "registro (CSV)", "resumo": "resumo (CSV)", "relatorio": "relatório (.md)"}


def tipo_do_arquivo(caminho):
    """"registro", "resumo", "relatorio" ou None, olhando só a primeira linha com texto."""
    caminho = Path(caminho)
    sufixo = caminho.suffix.lower()
    if sufixo not in (".csv", ".md"):
        return None
    try:
        with open(caminho, encoding="utf-8-sig") as f:
            primeira = next((l.strip() for l in f if l.strip()), "")
    except (OSError, UnicodeDecodeError):
        return None
    if sufixo == ".md":
        titulo = primeira.replace("\\", "").replace("*", "").lower()  # o Google Docs pode escapar ou negritar o título
        return "relatorio" if titulo.startswith("# relatório seo") else None
    colunas = {c.strip().strip('"').lower() for c in re.split(r"[;,]", primeira)}
    if {"id", "lado", "tipo", "entidade", "valor atual"} <= colunas:
        return "registro"
    return "resumo" if {"campo", "valor"} <= colunas else None


def arquivos_do_tipo(pasta, tipo):
    return sorted(p for p in Path(pasta).glob("*") if p.is_file() and tipo_do_arquivo(p) == tipo)


def limpa_caminho(texto):
    """Caminho arrastado para a janela: vem entre aspas e, no PowerShell, com "& " na frente."""
    return re.sub(r"^&\s*", "", texto.strip()).strip().strip("\"'")


def pedir_arquivo(pergunta, entrada, tipo=None, opcional=False):
    texto = limpa_caminho(entrada(pergunta))
    if not texto and opcional:
        return None
    if not Path(texto).is_file():
        raise SystemExit(f"Não encontrei o arquivo: {texto or '(nada informado)'}")
    if tipo and tipo_do_arquivo(texto) != tipo:
        raise SystemExit(f"O arquivo {Path(texto).name} não parece ser um {DESCRICAO[tipo]}.")
    return Path(texto)


def escolher_arquivo(candidatos, rotulo, entrada):
    """O único candidato, ou o que a pessoa escolher quando há mais de um."""
    if len(candidatos) == 1:
        print(f"{rotulo}: {candidatos[0].name}")
        return candidatos[0]
    print(f"Há mais de um arquivo que pode ser o {rotulo.lower()}:")
    for i, p in enumerate(candidatos, 1):
        print(f"  {i}. {p.name}")
    resposta = ""
    while not (resposta.isdigit() and 1 <= int(resposta) <= len(candidatos)):
        resposta = entrada(f"Qual deles? [1 a {len(candidatos)}]: ").strip()
    return candidatos[int(resposta) - 1]


def pastas_com(base, tipo):
    base = Path(base) if base else Path(__file__).resolve().parent
    return sorted(p for p in (base / "resultado").glob("*") if p.is_dir() and arquivos_do_tipo(p, tipo))


def escolher_origem(base, tipo, entrada):
    """(pasta, arquivo). `arquivo` só vem preenchido quando a pessoa arrastou o arquivo em vez de escolher a pasta."""
    pastas = pastas_com(base, tipo)
    if pastas:
        print("Pastas de resultado encontradas:")
        for i, p in enumerate(pastas, 1):
            print(f"  {i}. {p.name}")
        pergunta = f"\nNúmero da pasta (ou arraste o {DESCRICAO[tipo]} ou a pasta para esta janela): "
    else:
        print(f"Não encontrei {DESCRICAO[tipo]} em resultado/.")
        pergunta = f"Arraste o {DESCRICAO[tipo]} ou a pasta dele para esta janela: "
    resposta = limpa_caminho(entrada(pergunta))
    if not resposta:
        raise SystemExit("Nada informado.")
    if resposta.isdigit() and 1 <= int(resposta) <= len(pastas):
        return pastas[int(resposta) - 1], None
    caminho = Path(resposta)
    if caminho.is_dir():
        if not arquivos_do_tipo(caminho, tipo):
            raise SystemExit(f"Não encontrei {DESCRICAO[tipo]} na pasta {caminho}.")
        return caminho, None
    if not caminho.is_file():
        raise SystemExit(f"Não encontrei: {resposta}")
    if tipo_do_arquivo(caminho) != tipo:
        raise SystemExit(f"O arquivo {caminho.name} não parece ser um {DESCRICAO[tipo]}.")
    return caminho.parent, caminho


def achar_resumo(pasta, arrastado, entrada):
    """Resumo que acompanha o registro; None se não houver. Para registro arrastado, não adivinha: pergunta."""
    if arrastado:
        return pedir_arquivo("Arraste o resumo (CSV) para esta janela, ou Enter para seguir sem ele: ",
                             entrada, "resumo", opcional=True)
    candidatos = arquivos_do_tipo(pasta, "resumo")
    if not candidatos:
        print("Resumo: não encontrado na pasta; a conferência segue sem ele.")
        return None
    return escolher_arquivo(candidatos, "Resumo", entrada)


# ---------------------------------------------------------------- análise do texto
def normaliza_secao(titulo):
    t = re.sub(r"^\d+\.\s*", "", titulo.strip().lower())
    t = re.sub(r"\s*\(.*\)$", "", t)
    return t


def parse(md):
    """{(h2, h3): [blocos]} na ordem do texto, mais a ordem dos títulos."""
    blocos, ordem = {}, []
    h2 = h3 = ""
    atual = []

    def fecha():
        if atual:
            blocos.setdefault((h2, h3), []).append("\n".join(atual))
            atual.clear()

    for linha in md.splitlines():
        if linha.startswith("## "):
            fecha(); h2, h3 = normaliza_secao(linha[3:]), ""
            ordem.append((2, h2))
        elif linha.startswith("### "):
            fecha(); h3 = normaliza_secao(linha[4:])
            ordem.append((3, h3))
        elif linha.startswith("# "):
            fecha()
        elif not linha.strip():
            fecha()
        else:
            atual.append(linha)
    fecha()
    return blocos, ordem


def eh_titulo_alto(b):
    return bool(re.fullmatch(r"\*\*[^*]+\*\*", b.strip()))


def abre_com_rotulo(b):
    return any(b.strip().lower().startswith(f"**{r}:**") for r in ROTULOS_ALTO)


def analises_do_lado(blocos, lado):
    """Lista de analises: cada uma é o texto completo (alto = título + partes; médio = parágrafo; baixo = linha)."""
    itens = []
    for sub in ("crescimentos", "quedas e anomalias"):
        corrente = None
        for b in blocos.get((lado, sub), []):
            if b.strip().startswith("Sem achados relevantes"):
                continue
            if b.lstrip().startswith("- "):
                if corrente:
                    itens.append(corrente); corrente = None
                itens += [{"nivel": "baixo", "texto": l} for l in b.splitlines() if l.strip()]
            elif eh_titulo_alto(b):
                if corrente:
                    itens.append(corrente)
                corrente = {"nivel": "alto", "texto": b}
            elif abre_com_rotulo(b) and corrente:
                corrente["texto"] += "\n\n" + b
            else:
                if corrente:
                    itens.append(corrente)
                corrente = {"nivel": "médio", "texto": b}
        if corrente:
            itens.append(corrente)
    return itens


def metricas(md):
    blocos, ordem = parse(md)
    h2s = [n for nivel, n in ordem if nivel == 2 and n in SECOES]
    m = {"estrutura": h2s == SECOES}
    for lado in ("blog", "site"):
        subs = [n for nivel, n in ordem if nivel == 3]
    m["subsecoes"] = {}
    for lado in ("blog", "site"):
        subs, dentro = [], False
        for nivel, n in ordem:
            if nivel == 2:
                dentro = n == lado
            elif nivel == 3 and dentro:
                subs.append(n)
        ordem_esperada = iter(SUBSECOES)  # seção sem conteúdo fica de fora; as que aparecem seguem a ordem
        m["subsecoes"][lado] = all(x in ordem_esperada for x in subs)
    m["placeholders"] = len(re.findall(r"\[preencher", md))
    m["proibidas"] = sum(len(re.findall(p, md, re.IGNORECASE)) for p in PROIBIDAS)
    m["ga4_ok"] = ("GA4" not in md) or ("todos os canais" in md.lower())
    m["palavras"] = len(md.split())
    for lado in ("blog", "site"):
        itens = analises_do_lado(blocos, lado)
        altos = [i for i in itens if i["nivel"] == "alto"]
        incompletos = [i for i in altos if not all(f"**{r}:**" in i["texto"].lower() for r in ROTULOS_ALTO if r != "quanto pesa")]
        com_peso = [i for i in itens if i["nivel"] in ("alto", "médio")]
        m[f"analises_{lado}"] = len(itens)
        m[f"altos_{lado}"] = len(altos)
        m[f"altos_incompletos_{lado}"] = len(incompletos)
        m[f"n1_{lado}"] = (sum("onsulta" in i["texto"] for i in com_peso) / len(com_peso)) if com_peso else None
        m[f"marca_{lado}"] = (sum("marca" in i["texto"].lower() for i in com_peso) / len(com_peso)) if com_peso else None
        corpo = " ".join(" ".join(v) for (h2, _), v in blocos.items() if h2 == lado)
        m[f"palavras_{lado}"] = len(corpo.split())
        pads = [b for b in blocos.get((lado, "padrões"), []) if not b.startswith("Sem achados") and not abre_com_rotulo(b)]
        m[f"padroes_{lado}"] = len(pads)
        m[f"cautela_{lado}"] = len(re.findall(CAUTELA, corpo, re.IGNORECASE))
    plano = [l for l in "\n".join(blocos.get(("plano de ação", ""), [])).splitlines() if l.startswith("|")]
    m["plano_linhas"] = max(len(plano) - 2, 0)
    m["plano_colunas"] = len(plano[0].strip("|").split("|")) if plano else 0
    return m


# ---------------------------------------------------------------- conferir
NOMES_SECAO = {"resumo executivo": "Resumo executivo", "blog": "Blog", "site": "Site", "plano de ação": "Plano de ação"}


def motivos(md, m):
    """Por que cada checagem de estrutura falhou: {chave: texto}. Só é usado nas que falharam."""
    blocos, ordem = parse(md)
    h2s = [n for nivel, n in ordem if nivel == 2 and n in SECOES]
    faltam = [NOMES_SECAO[s] for s in SECOES if s not in h2s]
    repetidos = [NOMES_SECAO[s] for s in SECOES if h2s.count(s) > 1]
    estrutura = []
    if faltam:
        estrutura.append("não encontrei o título de nível 2 (##) de: " + ", ".join(faltam))
    if repetidos:
        estrutura.append("título repetido: " + ", ".join(repetidos))
    if not estrutura:
        estrutura.append("fora de ordem; no documento está " + ", ".join(NOMES_SECAO[s] for s in h2s))

    r = {"estrutura": "; ".join(estrutura)}
    for lado in ("blog", "site"):
        subs, dentro = [], False
        for nivel, n in ordem:
            if nivel == 2:
                dentro = n == lado
            elif nivel == 3 and dentro:
                subs.append(n)
        estranhas = [s for s in subs if s not in SUBSECOES]
        r[lado] = ("subseção não prevista: " + ", ".join(estranhas)) if estranhas else (
            "fora de ordem ou repetida; no documento está " + ", ".join(subs))

    if ("plano de ação", "") not in blocos and "Plano de ação" in faltam:
        r["plano"] = "não há o bloco Plano de ação"
    elif m["plano_linhas"] == 0:
        r["plano"] = "o plano está sem nenhuma ação na tabela"
    else:
        r["plano"] = f"o plano tem {m['plano_linhas']} ações"
    r["ga4"] = "o documento cita GA4, mas não diz \"todos os canais\""
    r["placeholders"] = f"{m['placeholders']} campo(s) \"[preencher]\""
    incompletos = []
    for lado in ("blog", "site"):
        for i in analises_do_lado(blocos, lado):
            faltando = [x for x in ROTULOS_ALTO if x != "quanto pesa" and f"**{x}:**" not in i["texto"].lower()]
            if i["nivel"] == "alto" and faltando:
                titulo = i["texto"].splitlines()[0].strip("* ")[:60]
                incompletos.append(f"{lado}, \"{titulo}\": falta {', '.join(faltando)}")
    r["partes"] = f"{len(incompletos)} análise(s) incompleta(s)" + "".join(chr(10) + "  - " + x for x in incompletos)
    return r


def numeros(texto):
    achados = set()
    for m in NUMERO.finditer(texto):
        achados.add((m.group("s") or m.group("u")).rstrip(".,"))
    return achados


def numero_banal(n):
    puro = n.rstrip("%")
    if "%" in n or "," in puro or "." in puro:
        return False
    return puro.isdigit() and (int(puro) <= 31 or puro in ("2025", "2026", "2027"))


def blocos_simples(md):
    saida = []
    for b in re.split(r"\n\s*\n", md):
        for linha in b.splitlines():
            if linha.strip():
                saida.append(limpa(linha))
    return saida


def conferir(gerado_md, entregue_md, fontes, saida=None):
    out = ["# Conferência do documento entregue", ""]
    bloqueios = 0

    # 1. trechos alterados em relação ao gerado
    g, e = blocos_simples(gerado_md), blocos_simples(entregue_md)
    gset = set(g)
    alterados, novos = [], []
    for b in e:
        if b in gset or b.startswith("#"):
            continue
        parecido = difflib.get_close_matches(b, g, n=1, cutoff=0.6)
        (alterados if parecido else novos).append((b, parecido[0] if parecido else ""))
    eset = set(e)
    removidos = [b for b in g if b not in eset and not difflib.get_close_matches(b, e, n=1, cutoff=0.6) and not b.startswith("#")]
    out += ["## 1. O que mudou em relação ao texto gerado pelo script", ""]
    if not (alterados or novos or removidos):
        out += ["Nenhuma diferença: o documento entregue é igual ao gerado.", ""]
    for b, ref in alterados:
        out += [f"- **Alterado:** \"{b[:220]}\"", f"  - gerado: \"{ref[:220]}\""]
    for b, _ in novos:
        out += [f"- **Novo (não está no gerado):** \"{b[:220]}\""]
    for b in removidos:
        out += [f"- **Removido:** \"{b[:220]}\""]
    out.append("")

    # 2. números sem origem
    base = set()
    for f in fontes:
        base |= numeros(ler(f))
    base |= numeros(gerado_md)
    sem_origem = []
    for linha in e:
        for n in numeros(linha):
            if n not in base and not numero_banal(n):
                sem_origem.append((n, linha))
    out += ["## 2. Números sem origem nas fontes", ""]
    if not sem_origem:
        out += ["Todos os números do documento existem no registro, nos achados, no resumo ou no texto gerado.", ""]
    for n, linha in sem_origem:
        bloqueios += 1
        out.append(f"- **{n}**: \"{linha[:200]}\"")
    out.append("")

    # 3. termos proibidos
    out += ["## 3. Termos proibidos", ""]
    achou = False
    for linha in e:
        for p in PROIBIDAS:
            if re.search(p, linha, re.IGNORECASE):
                achou = True
                bloqueios += 1
                out.append(f"- `{p}` em: \"{linha[:200]}\"")
    if not achou:
        out.append("Nenhum.")
    out.append("")

    # 4. estrutura
    m = metricas(entregue_md)
    out += ["## 4. Estrutura", ""]
    por_que = motivos(entregue_md, m)
    checagens = [("4 blocos na ordem (resumo, blog, site, plano)", m["estrutura"], "estrutura"),
                 ("subseções do blog na ordem", m["subsecoes"]["blog"], "blog"),
                 ("subseções do site na ordem", m["subsecoes"]["site"], "site"),
                 ("GA4 citado como \"todos os canais\"", m["ga4_ok"], "ga4"),
                 ("sem campos \"[preencher]\"", m["placeholders"] == 0, "placeholders"),
                 ("plano com 1 a 8 ações", 0 < m["plano_linhas"] <= 8, "plano"),
                 ("análises de peso alto com as partes obrigatórias",
                  m["altos_incompletos_blog"] + m["altos_incompletos_site"] == 0, "partes")]
    for rotulo, ok, chave in checagens:
        out.append(f"- OK: {rotulo}" if ok else f"- **FALHOU**: {rotulo}. Motivo: {por_que[chave]}")
        bloqueios += 0 if ok else 1
    out += ["", f"## Resultado: {bloqueios} bloqueio(s); {len(alterados) + len(novos) + len(removidos)} trecho(s) para você revisar."]
    texto = "\n".join(out) + "\n"
    if saida:
        Path(saida).write_text(texto, encoding="utf-8")
    print(texto)
    return 1 if bloqueios else 0


# ---------------------------------------------------------------- comparar
def comparar(caminhos, saida=None):
    nomes = [Path(c).stem for c in caminhos]
    ms = [metricas(ler(c)) for c in caminhos]
    out = ["# Comparação entre relatórios", ""]
    linhas = [("Palavras no total", "palavras"), ("Palavras no blog", "palavras_blog"), ("Palavras no site", "palavras_site"),
              ("Análises no blog", "analises_blog"), ("Análises no site", "analises_site"),
              ("Análises de peso alto no blog", "altos_blog"), ("Análises de peso alto no site", "altos_site"),
              ("Padrões no blog", "padroes_blog"), ("Padrões no site", "padroes_site"),
              ("Frases com cautela no blog", "cautela_blog"), ("Frases com cautela no site", "cautela_site"),
              ("Ações no plano", "plano_linhas")]

    def fmt(v):
        return "-" if v is None else (f"{v:.0%}" if isinstance(v, float) and v <= 1 else str(v))

    out += ["## Quantidades", "", "| Métrica | " + " | ".join(nomes) + " | Mediana |", "| --- | " + " | ".join("---" for _ in nomes) + " | --- |"]
    desvios = []
    for rotulo, chave in linhas:
        valores = [m[chave] for m in ms]
        med = statistics.median(valores)
        out.append(f"| {rotulo} | " + " | ".join(str(v) for v in valores) + f" | {med:g} |")
        if len(ms) >= 3 and med:
            for n, v in zip(nomes, valores):
                if abs(v - med) / med > 0.5:
                    desvios.append(f"**{n}**: {rotulo.lower()} = {v}, mediana {med:g} ({(v - med) / med:+.0%}).")
    for rotulo, chave in (("Análises (peso alto/médio) com consultas da página, blog", "n1_blog"), ("... site", "n1_site"),
                          ("Análises (peso alto/médio) que dizem marca ou não-marca, blog", "marca_blog"), ("... site", "marca_site")):
        out.append(f"| {rotulo} | " + " | ".join(fmt(m[chave]) for m in ms) + " | |")
    out.append("")

    out += ["## Checagens binárias", "", "| Checagem | " + " | ".join(nomes) + " |", "| --- | " + " | ".join("---" for _ in nomes) + " |"]
    binarias = [("4 blocos na ordem", lambda m: m["estrutura"]), ("subseções do blog", lambda m: m["subsecoes"]["blog"]),
                ("subseções do site", lambda m: m["subsecoes"]["site"]),
                ("GA4 como \"todos os canais\"", lambda m: m["ga4_ok"]), ("sem campos \"[preencher]\"", lambda m: m["placeholders"] == 0),
                ("sem termos proibidos", lambda m: m["proibidas"] == 0),
                ("plano com 1 a 8 ações e 4 colunas", lambda m: 0 < m["plano_linhas"] <= 8 and m["plano_colunas"] == 4),
                ("peso alto com as partes obrigatórias", lambda m: m["altos_incompletos_blog"] + m["altos_incompletos_site"] == 0),
                ("blog e site com número de análises parecido (até 2)", lambda m: abs(m["analises_blog"] - m["analises_site"]) <= 2),
                ("consultas da página em todas as análises de peso", lambda m: (m["n1_blog"] in (None, 1.0)) and (m["n1_site"] in (None, 1.0)))]
    for rotulo, f in binarias:
        res = [bool(f(m)) for m in ms]
        out.append(f"| {rotulo} | " + " | ".join("OK" if r else "**falhou**" for r in res) + " |")
        for n, r in zip(nomes, res):
            if not r:
                desvios.append(f"**{n}**: falhou em \"{rotulo}\".")
    out += ["", "## Quem saiu do padrão", ""]
    out += [f"- {d}" for d in desvios] if desvios else ["Nenhum desvio: os relatórios seguem o mesmo padrão."]
    if len(ms) < 3:
        out += ["", "Com menos de 3 relatórios não há mediana confiável; os desvios de quantidade não foram calculados."]
    texto = "\n".join(out) + "\n"
    if saida:
        Path(saida).write_text(texto, encoding="utf-8")
    print(texto)
    return 1 if desvios else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Conferências da gerente.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("conferir"); a.add_argument("gerado"); a.add_argument("entregue")
    a.add_argument("--fontes", nargs="*", default=[]); a.add_argument("--saida")
    b = sub.add_parser("comparar"); b.add_argument("relatorios", nargs="+"); b.add_argument("--saida")
    args = ap.parse_args(argv)
    if args.cmd == "conferir":
        return conferir(ler(args.gerado), ler(args.entregue), args.fontes, args.saida)
    return comparar(args.relatorios, args.saida)


def menu(base=None, entrada=input):
    """Modo interativo: lê o mesmo registro do analista e só imprime na tela."""
    print("O que conferir?\n"
          "  1. O registro do analista (ponto de controle 1, antes de montar o relatório)\n"
          "  2. O Google Doc entregue contra o relatório gerado (ponto de controle 2)\n"
          "  3. Os relatórios dos segmentos entre si")
    opcao = ""
    while opcao not in ("1", "2", "3"):
        opcao = entrada("Opção [1, 2 ou 3]: ").strip()
    print()
    if opcao == "3":
        return menu_comparar(base, entrada)
    if opcao == "1":
        pasta, arrastado = escolher_origem(base, "registro", entrada)
        print()
        registro = arrastado or escolher_arquivo(arquivos_do_tipo(pasta, "registro"), "Registro", entrada)
        resumo = achar_resumo(pasta, arrastado, entrada)
        print()
        return relatorio.cmd_completude(pasta, {"registro": registro, "resumo": resumo or pasta / "(sem resumo)"})
    pasta, arrastado = escolher_origem(base, "relatorio", entrada)
    print()
    gerado = arrastado or escolher_arquivo(arquivos_do_tipo(pasta, "relatorio"), "Relatório gerado pelo script", entrada)
    entregue = pedir_arquivo("Arquivo do Google Doc baixado como Markdown (arraste o arquivo para esta janela): ", entrada)
    if entregue.resolve() == gerado.resolve():
        raise SystemExit("O Doc entregue e o relatório gerado são o mesmo arquivo.")
    fontes = []
    registros = arquivos_do_tipo(pasta, "registro")
    if registros and not arrastado:
        fontes.append(escolher_arquivo(registros, "Registro", entrada))
    else:
        registro = pedir_arquivo("Arraste o registro (CSV) para esta janela, ou Enter para seguir sem ele: ",
                                 entrada, "registro", opcional=True)
        fontes += [registro] if registro else []
    resumo = achar_resumo(pasta, arrastado, entrada)
    fontes += [resumo] if resumo else []
    print()
    return conferir(ler(gerado), ler(entregue), [str(f) for f in fontes])


def menu_comparar(base, entrada):
    prontos = [r for p in pastas_com(base, "relatorio") for r in arquivos_do_tipo(p, "relatorio")]
    for i, p in enumerate(prontos, 1):
        print(f"  {i}. {p.parent.name}/{p.name}")
    escolhidos = []
    if prontos:
        escolha = entrada("\nNúmeros a comparar, separados por vírgula (Enter para só arrastar arquivos): ")
        escolhidos = [prontos[int(x) - 1] for x in re.findall(r"\d+", escolha) if 1 <= int(x) <= len(prontos)]
    while True:
        extra = pedir_arquivo("Arraste outro relatório (.md), ou Enter para comparar: ", entrada, "relatorio", opcional=True)
        if not extra:
            break
        escolhidos.append(extra)
    if len(escolhidos) < 2:
        raise SystemExit("Escolha pelo menos 2 relatórios.")
    print()
    return comparar([str(p) for p in escolhidos])

if __name__ == "__main__":
    for fluxo in (sys.stdout, sys.stderr):
        if hasattr(fluxo, "reconfigure"):
            fluxo.reconfigure(errors="replace")
    interativo = len(sys.argv) == 1  # dois cliques no arquivo: a janela fecharia sozinha, então pergunta e espera
    codigo = 0
    try:
        codigo = (menu() if interativo else main()) or 0
    except SystemExit as erro:
        if isinstance(erro.code, str):
            print(erro.code)
        codigo = erro.code if isinstance(erro.code, int) else (1 if erro.code else 0)
    except Exception:
        traceback.print_exc()
        codigo = 1
    if interativo:
        input("\nPressione Enter para fechar...")
    sys.exit(codigo)
