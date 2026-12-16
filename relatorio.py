#!/usr/bin/env python3
"""Do achado do script ao relatório: registro estruturado -> texto montado por regra (sem IA).

O texto do corpo (blocos Blog e Site, páginas zeradas, plano de ação) é montado por este script a partir do
registro de aprofundamento. Os números vêm do registro criado pelo analisar.py; o analista só preenche campos fechados e
frases curtas. Assim o estilo é o mesmo em todos os segmentos e a causa do texto é a do registro validado.

Uso:
    python relatorio.py completude PASTA_RESULTADO
        mostra o que falta no registro (ponto de controle 1 da gerente)
    python relatorio.py linha PASTA_RESULTADO --lado site --entidade URL --metrica "..." --atual X --ref Y --variacao -Z% --origem "..."
        acrescenta uma linha manual (página vista no CSV completo e não marcada pelo script)
    python relatorio.py montar PASTA_RESULTADO [--prototipo]
        grava relatorio_<pasta>.md (corpo, páginas zeradas e plano de ação)

Usa só a biblioteca padrão do Python (3.9 ou superior).
"""
import argparse
import csv
import re
import sys
import traceback
from pathlib import Path

# ---------------------------------------------------------------- listas fechadas
CAUSAS = ["posição", "CTR", "demanda", "sazonalidade", "campanha do Nu", "mudança na página", "mudança na SERP",
          "tracking", "concorrência", "intenção de busca", "sem explicação"]
CERTEZA = ["comprovada", "hipótese", "sem explicação"]
MARCA = ["marca", "não-marca", "misto"]
RESPONSAVEIS = ["SEO", "conteúdo", "produto", "desenvolvimento"]
DECISOES = ["investigar", "lista curta", "fora da triagem"]
PESOS = ["alto", "médio", "baixo"]

COLUNAS_FIXAS = ["id", "lado", "tipo", "entidade", "métrica", "valor atual", "valor de referência", "variação",
                 "contribuição ao delta", "severidade", "páginas de referência", "comportamento do grupo (GA4)",
                 "em comum pelo script (URL e mapeamento)", "outros sinais da mesma URL", "também aparece em",
                 "causa provável a checar", "ação sugerida"]
COLUNAS_ANALISTA = ["decisão", "peso_texto", "n1_consultas", "marca_ou_nao_marca", "n2_mercado", "n3_time_nu",
                    "n4_tecnica", "comunidade", "causa_principal", "explicação", "segunda_causa", "o_que_separaria",
                    "certeza", "fonte", "significa", "ação", "responsável", "métrica_do_mês_seguinte", "origem_dos_numeros"]
COLUNAS_REGISTRO = COLUNAS_FIXAS + COLUNAS_ANALISTA

CAMPOS_RESUMO = ["headline", "quem_puxou", "blog_conclusao", "blog_mudou", "blog_porque", "blog_decisao",
                 "site_conclusao", "site_mudou", "site_porque", "site_decisao",
                 "dentro_esperado_blog", "dentro_esperado_site"]

PROIBIDAS = [r"form submit", r"\btop \d+", r"\bprova\b", r"\bcomprova\b", r"\bconfirma\b", r"\bgarante\b",
             r"é causado por", r"foi por causa de", r"despencou", r"explodiu", r"tsunami", r"sangria"]
MAX_PALAVRAS_EXPLICACAO = 40
MAX_PALAVRAS_CAMPO = 60

PESO_PADRAO = {"alta": "alto", "destaque": "médio", "média": "médio", "observação": "baixo"}
PARAGRAFO = chr(10) * 2  # linha em branco entre parágrafos
ZERADA = "página zerada"  # tipo das linhas de página zerada no registro


# ---------------------------------------------------------------- utilidades
def ler_csv(caminho):
    """Lê CSV com vírgula ou ponto e vírgula (o Excel em português salva com ponto e vírgula)."""
    with open(caminho, encoding="utf-8-sig", newline="") as f:
        cabecalho = f.readline()
        f.seek(0)
        delimitador = ";" if cabecalho.count(";") > cabecalho.count(",") else ","
        return list(csv.DictReader(f, delimiter=delimitador))


def ler_registro(caminho):
    """Lê o registro e garante todas as colunas (registros antigos podem não ter as mais novas)."""
    linhas = ler_csv(caminho)
    for l in linhas:
        for c in COLUNAS_REGISTRO:
            l.setdefault(c, "")
    return linhas


def gravar_csv(caminho, colunas, linhas):
    with open(caminho, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=colunas, extrasaction="ignore")
        w.writeheader()
        w.writerows(linhas)


def limpa(texto):
    return re.sub(r"\s+", " ", (texto or "")).strip()


def frase(texto):
    """Garante uma frase com maiúscula inicial e ponto final."""
    t = limpa(texto)
    if not t:
        return ""
    t = t[0].upper() + t[1:]
    return t if t[-1] in ".!?:" else t + "."


def nome_pasta(pasta):
    return Path(pasta).resolve().name


def caminhos(pasta):
    pasta = Path(pasta)
    n = pasta.resolve().name
    return {"registro": pasta / f"registro_{n}.csv", "resumo": pasta / f"resumo_{n}.csv",
            "relatorio": pasta / f"relatorio_{n}.md"}


def direcao(linha):
    if linha["tipo"] == "crescimento" or limpa(linha["variação"]).startswith("+"):
        return "cresceu"
    return "caiu"


def secao(linha):
    if linha["tipo"] == "padrão":
        return "padroes"
    if linha["tipo"] == "mudança estrutural":
        return "quedas"
    return "crescimentos" if direcao(linha) == "cresceu" else "quedas"


# ---------------------------------------------------------------- registro
SEVERIDADE_ORDEM = {"alta": 3, "destaque": 2, "média": 1}
VAGAS_CRESCIMENTO = 5  # das vagas de triagem de cada lado, quantas ficam reservadas para páginas em crescimento
VAGAS_PADRAO = 5  # padrões marcados por lado, os de maior severidade e peso; não ocupam vaga de página


def peso_numerico(texto):
    """Valor absoluto da contribuição ao delta ("-18,3%" -> 18.3); 0 se vazio."""
    t = limpa(texto).replace("−", "-").replace("%", "").replace(".", "").replace(",", ".")
    try:
        return abs(float(t))
    except ValueError:
        return 0.0


def unir_sinais_da_url(do_lado):
    """Uma linha por URL: os sinais da mesma página (outlier, queda de CTR, mudança estrutural...) viram uma análise só.

    Devolve [(achado principal, [outros achados da mesma URL])] na ordem em que cada URL aparece. O principal é o de
    maior severidade (e, em empate, o de maior peso). Padrões não se unem: cada padrão é uma linha.
    """
    grupos, ordem = {}, []
    for i, a in enumerate(do_lado):
        chave = ("padrão", i) if a["tipo"] == "padrão" else ("url", a["entidade"])
        if chave not in grupos:
            grupos[chave] = []
            ordem.append(chave)
        grupos[chave].append(a)
    saida = []
    for chave in ordem:
        grupo = grupos[chave]
        principal = max(grupo, key=lambda a: (SEVERIDADE_ORDEM.get(a["severidade"], 0), peso_numerico(a["contribuição ao delta"])))
        saida.append((principal, [a for a in grupo if a is not principal]))
    return saida


def mesmos_cliques(a, b):
    return (a["métrica"].startswith("cliques GSC") and b["métrica"].startswith("cliques GSC")
            and (a["valor atual"], a["valor de referência"]) == (b["valor atual"], b["valor de referência"]))


def triagem(grupos, maximo):
    """Índices das linhas que já saem como `investigar`.

    Páginas: até `maximo`, primeiro as vagas de crescimento, depois a ordem de severidade. Padrões: até VAGAS_PADRAO, à parte.
    """
    todas = [i for i, (a, _) in enumerate(grupos) if a["severidade"] in SEVERIDADE_ORDEM]
    padroes = [i for i in todas if grupos[i][0]["tipo"] == "padrão"]
    elegiveis = [i for i in todas if i not in padroes]
    crescimento = [i for i in elegiveis if any(x["tipo"] == "crescimento" for x in [grupos[i][0], *grupos[i][1]])]
    reservadas = crescimento[:min(VAGAS_CRESCIMENTO, maximo)]
    demais = [i for i in elegiveis if i not in reservadas]
    return set(reservadas + demais[:max(maximo - len(reservadas), 0)] + padroes[:VAGAS_PADRAO])


def urls_do_texto(texto):
    """URLs (começam com "/") de um texto como "5 páginas no grupo; maiores variações de cliques: /a/, /b/"."""
    return [u.rstrip("/") or "/" for u in re.findall(r"/[^\s,;]*", texto or "")]


def ligar_paginas_e_padroes(linhas):
    """Preenche `também aparece em`: de cada página, os padrões que a trazem entre as páginas de referência; de cada
    padrão, as páginas dele que já têm análise própria. É só apoio ao analista, não vai para o relatório."""
    paginas = {}
    for l in linhas:
        if l["tipo"] != "padrão":
            paginas.setdefault((l["lado"], l["entidade"].rstrip("/") or "/"), l)
    for l in linhas:
        if l["tipo"] == "padrão":
            proprias = [u for u in urls_do_texto(l["páginas de referência"]) if (l["lado"], u) in paginas]
            l["também aparece em"] = ("páginas do grupo com análise própria: " + ", ".join(proprias)) if proprias else ""
    for l in linhas:
        if l["tipo"] == "padrão":
            continue
        chave = l["entidade"].rstrip("/") or "/"
        nomes = [re.sub(r"^busca: ", "", p["entidade"]) for p in linhas
                 if p["tipo"] == "padrão" and p["lado"] == l["lado"] and chave in urls_do_texto(p["páginas de referência"])]
        l["também aparece em"] = ("padrão: " + "; ".join(nomes)) if nomes else ""


def linha_zerada(z):
    """Linha do registro de uma página zerada. Só vai para o relatório com `decisão` = investigar."""
    zerou = z["situacao"] == "zerou no mês"
    linha = {c: "" for c in COLUNAS_REGISTRO}
    linha.update({"lado": z["lado"], "tipo": ZERADA, "entidade": z["pagina"],
                  "métrica": f"{z['situacao']}; {milhar(z['impressoes'])} impressões no mês",
                  "valor atual": milhar(z["cliques"]), "valor de referência": "sem dado" if zerou else "0",
                  "variação": "-100,0%" if zerou else "sem dado",
                  "decisão": "investigar" if z.get("no_relatorio") else "fora da triagem"})
    return linha


def criar_registro(pasta, achados, zeradas=(), info=(), maximo=15):
    """Grava o registro (todos os achados e as páginas zeradas) e o resumo.

    `achados` vem do analisar.py, já ordenado por severidade. Cada URL vira uma linha. Em cada lado, até `maximo`
    páginas de severidade alta, destaque ou média saem como `investigar`, com até VAGAS_CRESCIMENTO delas reservadas
    para páginas em crescimento (vaga sem crescimento volta para as demais), mais até VAGAS_PADRAO padrões; o resto
    sai como `fora da triagem`.
    """
    c = caminhos(pasta)
    if c["registro"].exists():
        raise SystemExit(f"{c['registro'].name} já existe e não será sobrescrito (o analista pode já ter preenchido).")
    linhas = []
    contagem = {"site": 0, "blog": 0}

    def novo_id(lado):
        contagem[lado] += 1
        return f"{lado[0].upper()}{contagem[lado]:02d}"  # S01, S02... e B01, B02...: só um apelido da linha

    for lado in ("site", "blog"):
        grupos = unir_sinais_da_url([x for x in achados if x["site ou blog"] == lado])
        escolhidas = triagem(grupos, maximo)
        for i, (a, outros) in enumerate(grupos):
            linha = {k: a.get(k, "") for k in COLUNAS_FIXAS}
            linha["lado"] = lado
            linha["id"] = novo_id(lado)
            linha["decisão"] = "investigar" if i in escolhidas else "fora da triagem"
            linha["peso_texto"] = PESO_PADRAO.get(a["severidade"], "baixo")
            # outlier e crescimento medem os mesmos cliques: a frase não se repete nos outros sinais
            linha["outros sinais da mesma URL"] = " ".join(o_que_mudou(o) for o in outros if not mesmos_cliques(a, o))
            linhas.append(linha)
    ligar_paginas_e_padroes(linhas)
    for z in zeradas:
        linha = linha_zerada(z)
        linha["id"] = novo_id(z["lado"])
        linhas.append(linha)
    gravar_csv(c["registro"], COLUNAS_REGISTRO, linhas)
    if not c["resumo"].exists():
        with open(c["resumo"], "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["campo", "valor"])
            w.writerows([[k, ""] for k in CAMPOS_RESUMO])
            w.writerows([[f"info: {k}", v] for k, v in info])
    investigar = sum(l.get("decisão") == "investigar" for l in linhas)
    print(f"Registro: {c['registro']} ({len(linhas)} linhas, {investigar} para investigar)")
    print(f"Resumo para preencher: {c['resumo']}")


# ---------------------------------------------------------------- completude
def obrigatorios(linha):
    decisao, peso = linha["decisão"], linha["peso_texto"]
    if linha["tipo"] == ZERADA:  # só a que vai para o relatório precisa dizer o que foi verificado
        if decisao != "investigar":
            return []
        return ["explicação"] + (["responsável", "métrica_do_mês_seguinte"] if limpa(linha["ação"]) else [])
    if decisao == "fora da triagem":
        return []
    if decisao != "investigar":
        return ["explicação"] + (["origem_dos_numeros"] if linha["tipo"] == "manual" else [])  # o motivo
    if peso == "alto":
        base = ["n1_consultas", "marca_ou_nao_marca", "n2_mercado", "n3_time_nu", "causa_principal", "explicação",
                "certeza", "significa", "ação", "responsável", "métrica_do_mês_seguinte"]
    elif peso == "médio":
        base = ["n1_consultas", "marca_ou_nao_marca", "causa_principal", "explicação", "certeza", "ação",
                "responsável", "métrica_do_mês_seguinte"]
    else:
        base = ["explicação"]
    if linha["certeza"] == "hipótese":
        base += ["segunda_causa", "o_que_separaria"]
    if linha["certeza"] == "comprovada":
        base += ["fonte"]
    if linha["tipo"] == "padrão":  # padrões: a leitura do grupo, sem 7 partes
        base = [c for c in base if c not in ("n2_mercado", "n3_time_nu", "significa", "marca_ou_nao_marca")]
    if linha["tipo"] == "manual":  # linha incluída pelo analista: os números são dele, então a origem é obrigatória
        base += ["métrica", "valor atual", "valor de referência", "variação", "origem_dos_numeros"]
    return base


SEM_RETORNO = re.compile(r"sem retorno", re.IGNORECASE)


def avisos(linha):
    """Pontos para o analista reavaliar e a gerente validar. Aparecem na conferência e nunca no relatório."""
    if linha["decisão"] != "investigar":
        return []
    saida = []
    if linha["certeza"] == "sem explicação":
        saida.append("sem explicação para a causa; reavalie")
    if SEM_RETORNO.search(linha.get("n3_time_nu", "")):
        saida.append("sem retorno do time do Nu")
    if linha["tipo"] == "manual" and not limpa(linha["contribuição ao delta"]):
        saida.append("linha manual sem peso calculado")
    if linha["tipo"] == "padrão" and limpa(linha["em comum pelo script (URL e mapeamento)"]):
        saida.append("o que o grupo tem em comum vem da URL; confirme abrindo as páginas")
    return saida


def problemas_da_linha(linha):
    achados = []
    for campo in obrigatorios(linha):
        if not limpa(linha.get(campo)):
            achados.append(f"falta `{campo}`")
    listas = {"decisão": DECISOES, "peso_texto": PESOS, "causa_principal": CAUSAS, "segunda_causa": CAUSAS,
              "certeza": CERTEZA, "marca_ou_nao_marca": MARCA, "responsável": RESPONSAVEIS}
    for campo, opcoes in listas.items():
        v = limpa(linha.get(campo))
        if v and v not in opcoes:
            achados.append(f"`{campo}` = \"{v}\" fora da lista ({', '.join(opcoes)})")
    if linha["decisão"] == "investigar" and linha["peso_texto"] in ("alto", "médio") and not re.search(r"\d|[Cc]onsulta", linha.get("n1_consultas", "")):
        achados.append("`n1_consultas` sem consultas nem números")
    if linha["certeza"] == "sem explicação" and linha["causa_principal"] not in ("", "sem explicação"):
        achados.append("certeza \"sem explicação\" com causa principal preenchida")
    if linha["certeza"] in ("comprovada", "hipótese") and linha["causa_principal"] == "sem explicação":
        achados.append("causa \"sem explicação\" com certeza preenchida")
    if linha["tipo"] == "manual" and limpa(linha.get("variação")) and not re.match(r"^[+\-−]", limpa(linha["variação"])):
        achados.append("`variação` da linha manual deve começar com + ou - (define se é crescimento ou queda)")
    if len(limpa(linha.get("explicação")).split()) > MAX_PALAVRAS_EXPLICACAO:
        achados.append(f"`explicação` com mais de {MAX_PALAVRAS_EXPLICACAO} palavras")
    for campo in COLUNAS_ANALISTA:
        v = limpa(linha.get(campo))
        if len(v.split()) > MAX_PALAVRAS_CAMPO:
            achados.append(f"`{campo}` com mais de {MAX_PALAVRAS_CAMPO} palavras")
        for padrao in PROIBIDAS:
            if re.search(padrao, v, re.IGNORECASE):
                achados.append(f"`{campo}` usa termo proibido ({padrao})")
    return achados


def cmd_linha(args):
    """Acrescenta ao registro uma linha manual: uma página que o analista viu no CSV completo e o script não marcou."""
    c = caminhos(args.pasta)
    if not c["registro"].exists():
        raise SystemExit(f"Não encontrei {c['registro'].name}. Rode `relatorio.py registro` antes.")
    linhas = ler_registro(c["registro"])
    if not re.match(r"^[+\-−]", args.variacao):
        raise SystemExit("A variação deve começar com + ou - (por exemplo, -33,3% ou +12,0%).")
    prefixo = args.lado[0].upper()
    usados = [int(l["id"][1:]) for l in linhas if l["id"].startswith(prefixo) and l["id"][1:].isdigit()]
    nova = {c_: "" for c_ in COLUNAS_REGISTRO}
    nova.update({"id": f"{prefixo}{(max(usados) + 1) if usados else 1:02d}", "lado": args.lado, "tipo": "manual",
                 "entidade": args.entidade, "métrica": args.metrica, "valor atual": args.atual,
                 "valor de referência": args.ref, "variação": args.variacao,
                 "contribuição ao delta": args.contribuicao or "", "severidade": "manual",
                 "decisão": "investigar", "peso_texto": args.peso, "origem_dos_numeros": args.origem})
    linhas.append(nova)
    gravar_csv(c["registro"], COLUNAS_REGISTRO, linhas)
    print(f"Linha {nova['id']} acrescentada ({args.lado}): {args.entidade}. Preencha o resto dos campos na planilha.")


def exigir_registro(c):
    if not c["registro"].exists():
        raise SystemExit(f"Não encontrei {c['registro'].name} em {c['registro'].parent}. Baixe a aba `registro` do Google Sheets como CSV "
                         "(Arquivo > Fazer download > Valores separados por vírgula) e salve nessa pasta com esse nome.")


def cmd_completude(pasta, arquivos=None):
    c = arquivos or caminhos(pasta)  # o conferir.py informa os arquivos quando o analista os renomeou
    exigir_registro(c)
    linhas = ler_registro(c["registro"])
    bloqueios = 0
    print(f"# Completude do registro | {nome_pasta(pasta)}\n")
    for l in linhas:
        p = problemas_da_linha(l)
        if p:
            bloqueios += len(p)
            print(f"- {l['id']} ({l['lado']}, {l['peso_texto']}) {l['entidade'][:70]}: " + "; ".join(p))
    manuais = [l for l in linhas if l["tipo"] == "manual"]
    if manuais:
        print("\nLinhas incluídas pelo analista (os números foram digitados, não vêm do script; confira com a origem informada):")
        for l in manuais:
            print(f"- {l['id']} ({l['lado']}) {l['entidade']}: {l['valor de referência']} para {l['valor atual']} ({l['variação']}). Origem: {limpa(l['origem_dos_numeros']) or 'NÃO INFORMADA'}")
    para_reavaliar = [(l, avisos(l)) for l in linhas if avisos(l)]
    if para_reavaliar:
        print("\nAvisos para reavaliar e validar (não saem no relatório):")
        for l, a in para_reavaliar:
            print(f"- {l['id']} ({l['lado']}) {l['entidade'][:70]}: " + "; ".join(a))
    investigados = {"blog": 0, "site": 0}
    for l in linhas:
        if l["decisão"] == "investigar" and l["tipo"] != ZERADA:
            investigados[l["lado"]] += 1
    print(f"\nItens a investigar: blog {investigados['blog']}, site {investigados['site']}.")
    if abs(investigados["blog"] - investigados["site"]) > 2:
        print("- Equilíbrio: diferença maior que 2 entre blog e site; justifique ou aprofunde o lado mais raso.")
        bloqueios += 1
    if c["resumo"].exists():
        vazios = [r["campo"] for r in ler_csv(c["resumo"]) if not limpa(r["valor"])]
        if vazios:
            print(f"- Resumo: campos vazios: {', '.join(vazios)}")
            bloqueios += len(vazios)
    print("\nPendências: " + (f"{bloqueios}" if bloqueios else "nenhuma. Registro pronto para validação."))
    return 1 if bloqueios else 0


# ---------------------------------------------------------------- texto
def o_que_mudou(l):
    m, atual, ref, var = l["métrica"], l["valor atual"], l["valor de referência"], l["variação"]
    if m.startswith("cliques GSC"):
        verbo = "subiram" if direcao(l) == "cresceu" else "caíram"
        return f"Os cliques {verbo} {var.lstrip('+-−')} ({ref} para {atual})."
    if m.startswith("CTR GSC"):
        detalhe = m.split(";", 1)[1].strip() if ";" in m else ""
        return f"O CTR passou de {ref} para {atual} ({detalhe})." if detalhe else f"O CTR passou de {ref} para {atual}."
    if m.startswith("posição média"):
        return f"A posição média passou de {ref} para {atual} ({var})."
    if "por sessão" in m:
        rotulo = m.split("(")[0].strip()
        return f"A taxa de {rotulo.replace(' por sessão', '')} por sessão passou de {ref} para {atual} ({var}, todos os canais)."
    if m.startswith("sessões GA4"):
        return f"A razão sessões do GA4 (todos os canais) ÷ cliques do GSC passou de {ref} para {atual} ({var})."
    return f"{m}: de {ref} para {atual} ({var})."


ROTULO_TIPO = {"crescimento": "crescimento", "queda de CTR": "queda de CTR com posição estável",
               "mudança estrutural": "mudança estrutural entre GSC e GA4", "outlier": "variação fora do esperado"}


def o_que_mudou_completo(l):
    """O que mudou no sinal principal, mais os outros sinais da mesma página (a análise é conjunta)."""
    outros = limpa(l.get("outros sinais da mesma URL"))
    base = o_que_mudou(l)
    return f"{base} Outros sinais da mesma página: {outros}" if outros else base


def rotulo(l):
    m = l["métrica"]
    if l["tipo"] == "manual":
        return "incluída pelo analista"
    if l["tipo"] == "outlier" and m.startswith("posição média"):
        return "piora de posição"
    if l["tipo"] == "outlier" and "por sessão" in m:
        return "taxa de evento fora do esperado"
    return ROTULO_TIPO.get(l["tipo"], l["tipo"])


def frase_marca(l, alvo):
    v = limpa(l["marca_ou_nao_marca"])
    if not v:
        return ""
    tipo = "marca e de não-marca" if v == "misto" else v
    return f"As consultas que explicam {alvo} são de {tipo}."


def investigacao(l):
    partes = []
    if limpa(l["n1_consultas"]):
        marca = f" {frase_marca(l, 'a variação')}" if limpa(l["marca_ou_nao_marca"]) else ""
        partes.append(f"Consultas da página (GSC): {limpa(l['n1_consultas']).rstrip('.')}.{marca}")
    for campo, rot in (("n2_mercado", "Mercado"), ("n3_time_nu", "Time do Nu"), ("comunidade", "Comunidade"), ("n4_tecnica", "Técnica")):
        if limpa(l[campo]) and not (campo == "n3_time_nu" and SEM_RETORNO.search(l[campo])):
            partes.append(f"{rot}: {limpa(l[campo]).rstrip('.')}.")
    return " ".join(partes)


def por_que(l):
    causa, expl = limpa(l["causa_principal"]), limpa(l["explicação"])
    if l["certeza"] == "comprovada":
        fonte = f" Fonte: {limpa(l['fonte']).rstrip('.')}." if limpa(l["fonte"]) else ""
        return f"{frase(expl)}{fonte}"
    if l["certeza"] == "hipótese":
        seg = f" A segunda explicação possível é {limpa(l['segunda_causa'])}" if limpa(l["segunda_causa"]) else ""
        sep = f"; {limpa(l['o_que_separaria']).rstrip('.')} separaria as duas." if limpa(l["o_que_separaria"]) else "."
        return f"Pode indicar {causa}. {frase(expl)}{seg}{sep if seg else ''}"
    return frase(expl)  # sem explicação: sai só o texto do analista


def o_que_fazer(l):
    resp = limpa(l["responsável"])
    resp = resp[:1].upper() + resp[1:]
    acao = limpa(l["ação"]).rstrip(".")
    metrica = f" Métrica: {limpa(l['métrica_do_mês_seguinte']).rstrip('.')}." if limpa(l["métrica_do_mês_seguinte"]) else ""
    return f"{resp} {acao}.{metrica}" if resp else f"{frase(acao)}{metrica}"


def parte(rotulo_parte, texto):
    """"**Rótulo:** texto", ou nada quando não há texto: o relatório não mostra campo vazio."""
    return f"**{rotulo_parte}:** {texto}" if limpa(texto).strip(".") else ""


def analise_alta(l):
    peso = f"contribuição ao delta de {l['contribuição ao delta']} do lado." if limpa(l["contribuição ao delta"]) else ""
    partes = [f"**{l['entidade']}**" if l["tipo"] == "manual" else f"**{l['entidade']}: {rotulo(l)}**",
              parte("O que mudou", o_que_mudou_completo(l)),
              parte("Quanto pesa", peso),
              parte("O que a investigação encontrou", investigacao(l)),
              parte("Por quê", por_que(l) if limpa(l["certeza"]) else ""),
              parte("O que significa", frase(l["significa"])),
              parte("O que fazer", o_que_fazer(l))]
    return PARAGRAFO.join(p for p in partes if p)


def analise_media(l):
    peso = f" Contribuição ao delta de {l['contribuição ao delta']}." if limpa(l["contribuição ao delta"]) else ""
    descricao = f"**{l['entidade']}.** {o_que_mudou_completo(l)}{peso} {investigacao(l)}".strip()
    partes = [descricao, parte("Por quê", por_que(l) if limpa(l["certeza"]) else ""), parte("O que fazer", o_que_fazer(l))]
    return PARAGRAFO.join(p for p in partes if p)


def analise_baixa(l):
    return f"- **{l['entidade']}:** {o_que_mudou_completo(l)} {frase(l['explicação'])}"


def padrao(l):
    nome = re.sub(r"^busca: ", "", l["entidade"])
    m = limpa(l["métrica"])
    if ";" in m:
        _, resto = m.split(";", 1)
        rotulo_valor = "CTR do grupo" if m.startswith("CTR") else "Cliques do grupo"
        ref = l["valor de referência"]
        ref = f"a {ref}" if ref.startswith("mediana") else ref
        partes = [f"**{nome[0].upper() + nome[1:]}.** {frase(resto)} {rotulo_valor}: {l['valor atual']}, contra {ref} ({l['variação']})."]
    else:
        rotulo_valor = "CTR do grupo (GSC)" if m.startswith("CTR") else "Cliques do grupo (GSC)"
        partes = [f"**{nome[0].upper() + nome[1:]}.** {rotulo_valor}: {l['valor atual']}, contra {l['valor de referência']} ({l['variação']})."]
    if limpa(l["em comum pelo script (URL e mapeamento)"]):
        partes.append(f"Em comum pela URL: {limpa(l['em comum pelo script (URL e mapeamento)'])}.")
    if limpa(l["comportamento do grupo (GA4)"]):
        partes.append(f"Comportamento do grupo (todos os canais): {limpa(l['comportamento do grupo (GA4)'])}.")
    if limpa(l["páginas de referência"]):
        partes.append(f"Páginas: {limpa(l['páginas de referência'])}.")
    if limpa(l["marca_ou_nao_marca"]):
        partes.append(frase_marca(l, "o padrão"))
    blocos = [" ".join(partes)]  # "Por quê" e "O que fazer" ficam em parágrafos próprios, como nas análises de peso alto
    if limpa(l["explicação"]):
        blocos.append(parte("Por quê", por_que(l)))
    if limpa(l["ação"]):
        blocos.append(f"**O que fazer:** {o_que_fazer(l)}")
    return PARAGRAFO.join(blocos)


def renderiza(l):
    if l["tipo"] == "padrão":
        return padrao(l)
    return {"alto": analise_alta, "médio": analise_media}.get(l["peso_texto"], analise_baixa)(l)


def milhar(x):
    try:
        return f"{int(round(float(x))):,}".replace(",", ".")
    except (TypeError, ValueError):
        return limpa(x)


def paginas_zeradas(linhas, lado):
    saida = []
    for l in linhas:
        if l["tipo"] != ZERADA or l["lado"] != lado or l["decisão"] != "investigar":
            continue
        situacao, _, impressoes = limpa(l["métrica"]).partition("; ")
        if situacao == "zerou no mês":
            texto = f"Zerou os cliques no mês ({impressoes})."
        else:
            texto = f"Sem cliques no mês anterior; {l['valor atual']} cliques e {impressoes}."
        saida.append(f"- {l['entidade']}: {texto} {frase(l['explicação'])}".rstrip())
    return saida


def plano(linhas):
    com_acao = [l for l in linhas if l["decisão"] == "investigar" and limpa(l["ação"])]
    escolhidos = []
    for lado in ("site", "blog"):
        escolhidos += [l for l in com_acao if l["lado"] == lado][:4]
    resto = [l for l in com_acao if l not in escolhidos]
    escolhidos = (escolhidos + resto)[:8]
    t = ["| O que fazer | Quem | Análise de origem | Métrica do mês seguinte |", "| --- | --- | --- | --- |"]
    for l in escolhidos:
        resp, metrica = limpa(l["responsável"]), limpa(l["métrica_do_mês_seguinte"])
        t.append(f"| {frase(l['ação'])} | {resp[:1].upper() + resp[1:]} | {l['lado'].capitalize()}: {l['entidade']} | {metrica[:1].upper() + metrica[1:]} |")
    return "\n".join(t) if escolhidos else ""


def montar(pasta, prototipo, modelo=False):
    c = caminhos(pasta)
    exigir_registro(c)
    linhas = ler_registro(c["registro"])
    r = {x["campo"]: x["valor"] for x in ler_csv(c["resumo"])} if c["resumo"].exists() else {}
    seg = nome_pasta(pasta)
    s = [f"# Relatório SEO | {'Exemplo | Mês/Ano' if modelo else seg}", ""]
    if modelo:
        s += ["> Template com **dados fictícios**. Mostra a estrutura, o formato e o tom do relatório de um segmento, no texto exato que o script monta a partir do registro de aprofundamento. Nada aqui é dado real.", ""]
    if prototipo:
        s += ["> PROTÓTIPO: os números vêm do script (Core, outubro/2026). Os campos de investigação, as causas e as ações foram preenchidos com texto de exemplo para demonstrar o fluxo e não são análise real.", ""]
    campo = lambda nome: limpa(r.get(nome))
    s += ["## 1. Resumo executivo", ""]
    abertura = " ".join(x for x in (f"**{campo('headline')}**" if campo("headline") else "", campo("quem_puxou")) if x)
    if abertura:
        s += [abertura, ""]
    for lado, titulo in (("blog", "Blog"), ("site", "Site")):
        decisao = f"Decisão: {campo(lado + '_decisao')}" if campo(lado + "_decisao") else ""
        texto = " ".join(x for x in (campo(lado + "_mudou"), campo(lado + "_porque"), decisao) if x)
        if texto:
            s += [f"**{titulo}.** {texto}", ""]
    for n, (lado, titulo) in enumerate((("blog", "Blog"), ("site", "Site (páginas prioritárias)")), 2):
        s += [f"## {n}. {titulo}", ""]
        if campo(lado + "_conclusao"):
            s += [f"**{campo(lado + '_conclusao')}**", ""]
        do_lado = [l for l in linhas if l["lado"] == lado and l["tipo"] != ZERADA]
        for chave, rot in (("crescimentos", "Crescimentos"), ("quedas", "Quedas e anomalias"), ("padroes", "Padrões")):
            # `lista curta` é só interno (triagem do analista e conferência da coordenadora): não vai para o relatório
            itens = [l for l in do_lado if secao(l) == chave and l["decisão"] == "investigar"]
            if not itens:
                continue  # seção vazia não aparece: nem título, nem frase de "nada encontrado"
            s += [f"### {rot}", ""]
            baixo_investigado = lambda l: l["peso_texto"] == "baixo" and l["tipo"] != "padrão" and l["decisão"] == "investigar"
            baixos = [renderiza(l) for l in itens if baixo_investigado(l)]
            for l in itens:
                if baixo_investigado(l):
                    continue
                s += [renderiza(l), ""]
            if baixos:
                s += baixos + [""]
        zeradas = paginas_zeradas(linhas, lado)
        if zeradas:
            s += ["### Páginas zeradas", ""] + zeradas + [""]
        if campo("dentro_esperado_" + lado):
            s += ["### Dentro do esperado", "", campo("dentro_esperado_" + lado), ""]
    s += ["## 4. Plano de ação", "", plano(linhas), ""]
    c["relatorio"].write_text("\n".join(s), encoding="utf-8")
    print(f"Relatório montado: {c['relatorio']}")
    faltas = sum(len(problemas_da_linha(l)) for l in linhas) + sum(not limpa(r.get(k)) for k in CAMPOS_RESUMO)
    n_avisos = sum(len(avisos(l)) for l in linhas)
    if faltas or n_avisos:
        print(f"Atenção: {faltas} pendência(s) e {n_avisos} aviso(s). Nada disso aparece no relatório; "
              "veja com `relatorio.py completude` antes de entregar.")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Registro estruturado e montagem do relatório.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("completude"); b.add_argument("pasta")
    m = sub.add_parser("montar"); m.add_argument("pasta"); m.add_argument("--prototipo", action="store_true")
    m.add_argument("--modelo", action="store_true", help="gera o template com dados fictícios (título genérico e aviso)")
    li = sub.add_parser("linha", help="acrescenta uma linha manual ao registro")
    li.add_argument("pasta"); li.add_argument("--lado", choices=["site", "blog"], required=True)
    li.add_argument("--entidade", required=True, help="URL da página")
    li.add_argument("--metrica", required=True, help='por exemplo, "cliques GSC (páginas prioritárias)"')
    li.add_argument("--atual", required=True); li.add_argument("--ref", required=True)
    li.add_argument("--variacao", required=True, help="com sinal, por exemplo -33,3%%")
    li.add_argument("--contribuicao", help="opcional")
    li.add_argument("--peso", choices=PESOS, default="médio")
    li.add_argument("--origem", required=True, help='de onde vêm os números, por exemplo "CSV [full] páginas prioritárias"')
    args = ap.parse_args(argv)
    if args.cmd == "completude":
        return cmd_completude(args.pasta)
    elif args.cmd == "linha":
        cmd_linha(args)
    else:
        montar(args.pasta, args.prototipo, args.modelo)
    return 0


def pastas_de_resultado(base=None):
    base = Path(base) if base else Path(__file__).resolve().parent
    return sorted(p for p in (base / "resultado").glob("*") if caminhos(p)["registro"].exists())


def escolher_pasta(base=None, entrada=input):
    pastas = pastas_de_resultado(base)
    if pastas:
        print("Pastas de resultado encontradas:")
        for i, p in enumerate(pastas, 1):
            print(f"  {i}. {p.name}")
        resposta = entrada("\nNúmero da pasta (ou o caminho dela): ").strip().strip('"')
        pasta = str(pastas[int(resposta) - 1]) if resposta.isdigit() and 1 <= int(resposta) <= len(pastas) else resposta
    else:
        print("Não encontrei nenhuma pasta em resultado/ com o registro. Rode o analisar.py antes.")
        pasta = entrada("Caminho da pasta de resultado: ").strip().strip('"')
    if not pasta:
        raise SystemExit("Nenhuma pasta informada.")
    return pasta


def perguntar_argumentos(base=None, entrada=input):
    """Modo interativo: usado quando o script abre com dois cliques, sem argumentos. Pergunta a pasta e o que fazer."""
    print("Nenhum argumento informado. Responda as perguntas.\n")
    pasta = escolher_pasta(base, entrada)
    print("\nO que fazer?\n  1. Conferir se o registro está completo (completude)\n  2. Montar o relatório (montar), só depois de a gerente validar o registro")
    acao = ""
    while acao not in ("1", "2"):
        acao = entrada("Opção [1 ou 2]: ").strip()
    print()
    return ["completude" if acao == "1" else "montar", pasta]


if __name__ == "__main__":
    for fluxo in (sys.stdout, sys.stderr):
        if hasattr(fluxo, "reconfigure"):
            fluxo.reconfigure(errors="replace")
    interativo = len(sys.argv) == 1  # dois cliques no arquivo: a janela fecharia sozinha, então pergunta e espera
    codigo = 0
    try:
        codigo = main(perguntar_argumentos() if interativo else None) or 0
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
