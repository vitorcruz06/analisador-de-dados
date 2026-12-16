#!/usr/bin/env python3
"""Calcula os achados do relatório mensal de SEO a partir dos CSVs do dashboard.

Uso:
    python analisar.py PASTA SEGMENTO MES [--mapeamento ARQUIVO.csv]

Sem argumentos (por exemplo, ao dar dois cliques no arquivo ou clicar em "Run"), o script
pergunta a pasta, o segmento e o mês, e espera um Enter antes de fechar a janela.

Exemplo:
    python analisar.py . core 2026-09
    python analisar.py . core 2026-09 --mapeamento "wpp_nubank_urls_core_blog - paginas.csv"

PASTA contém os CSVs exportados do dashboard. Os nomes devem conter o SEGMENTO
(ex.: "Segmento CORE V3") e o tipo da tabela ("páginas prioritárias",
"blog_ desempenho geral", "blog_ eventos por página", "departamentos").

Saída, em PASTA/resultado/SEGMENTO-MES/ (só dois arquivos):
    registro_SEGMENTO-MES.csv  todos os achados e as páginas zeradas; é a planilha do analista e a que a gerente valida
    resumo_SEGMENTO-MES.csv    campos do resumo executivo e informações da rodada
O relatorio_SEGMENTO-MES.md sai depois, pelo relatorio.py, com o registro validado.

Usa só a biblioteca padrão do Python (3.9 ou superior).
"""
import argparse
import csv
import difflib
import io
import re
import statistics
import sys
import traceback
import unicodedata
from datetime import date
from pathlib import Path
from urllib.parse import unquote

# Atualize a versão sempre que alterar o script ou qualquer limiar abaixo.
# Ela é gravada nas informações da rodada, no resumo.
VERSAO = "2.9 (2026-12-04)"

# ---------------------------------------------------------------- limiares
MIN_IMPRESSOES = 1000        # volume mínimo (mês atual ou anterior) para entrar na análise
MIN_CLIQUES = 30
MIN_EVENTOS = 100
FATOR_IQR = 1.5               # outlier: fora de Q1 - 1,5 x IQR ou Q3 + 1,5 x IQR
MIN_FAMILIA = 8               # páginas mínimas para calcular IQR dentro de um departamento
GAP_QUEDA_CTR = 0.15          # Δ% impressões - Δ% cliques (15 p.p.), com cliques em queda e posição estável
POSICAO_ESTAVEL = 0.5         # variação máxima de posição para considerar "estável"
SALTO_SESSOES_POR_CLIQUE = 2.0  # razão sessões ÷ cliques que dobra ou cai pela metade
VARIACAO_TAXA_EVENTO = 0.30
QUEDA_POSICAO = 1.0           # posições perdidas
MIN_CONTRIBUICAO = 0.005      # abaixo disso o achado só entra nas páginas prioritárias
SEV_ALTA = 0.05               # contribuição ao delta de cliques
SEV_MEDIA = 0.01
LIMIAR_DEPTO_VARIACAO = 0.15
LIMIAR_DEPTO_CONTRIBUICAO = 0.10
MAX_POR_TIPO = 12

# Crescimentos em destaque: páginas que cresceram de forma relevante. As de maior tráfego não ficam de fora:
# elas puxam a média do segmento, então entram no mesmo passo e vêm primeiro (sem bloco próprio).
TOP_PAGINAS = 10              # as N páginas de maior tráfego do mês são verificadas primeiro, no passo geral
CRESC_VARIACAO = 0.25         # Δ% de cliques mínimo
CRESC_GANHO_MIN = 50          # ganho absoluto mínimo de cliques
CRESC_BASE_MIN = 30           # cliques mínimos no mês anterior
ZERADA_IMPRESSOES_RELATORIO = 10000  # quem zerou no mês com isso ou mais de impressões já vem marcado para o relatório
MAX_SEM_CLIQUES_ANTERIOR = 10  # máximo por lado de páginas sem cliques no mês anterior (quem zerou no mês é listado inteiro)
CRESC_DEMANDA = 0.30          # Δ% de impressões que caracteriza ganho de demanda
MAX_CRESC_POR_LADO = 10

# Padrões: grupos com poucas páginas não entram, e cada padrão lista as páginas que o sustentam
MIN_PAGINAS_PADRAO = 5
PAGINAS_REFERENCIA = 5

# Padrões de comportamento (GA4): grupos de páginas por sessões, duração, engajamento e eventos
MIN_SESSOES = 100             # sessões mínimas no mês atual para a página entrar nos grupos
LIMIAR_CLIQUES_COMP = 0.20    # Δ% de cliques que separa "cresce" de "perde"
LIMIAR_SINAL_ENGAJ = 0.10     # Δ% médio de duração e engajamento que separa "engaja mais" de "engaja menos"
LIFT_MIN = 1.5                # característica em comum: o grupo tem 1,5x a participação da base
PARTICIPACAO_MIN = 0.30       # e pelo menos 30% das páginas do grupo
MIN_PAGINAS_ATRIBUTO = 3

# Padrões de busca (GSC). Também usam MIN_PAGINAS_PADRAO (5 páginas ou mais).
PISO_IMPRESSOES_BUSCA = 1000  # impressões mínimas no mês atual para a página entrar nos padrões de busca
FAIXAS_POSICAO = ((1, 3), (4, 10), (11, 20))  # faixas de posição média comparadas entre si
LIMIAR_CTR_FAIXA = 0.50       # CTR até metade da mediana da faixa (2x menor) = abaixo do esperado; só o "abaixo" é reportado
LIMIAR_QUEDA_CAUSA = 0.10     # cliques em queda de 10% ou mais entram nas quedas por causa
MAX_PAGINAS_CTR_FAIXA = 10    # CTR por faixa: só as 10 páginas de maior diferença de cliques até a mediana entram em cada grupo
MIN_PAGINAS_CTR_FAIXA = 3     # CTR por faixa: mínimo de páginas por grupo (nos demais padrões o mínimo é MIN_PAGINAS_PADRAO)

# Formato do conteúdo inferido pelo texto da URL (heurística; a primeira regra que bater vale)
FORMATOS = {
    "o que é / conceito": ("o-que-e", "o-que-sao", "significa", "conceito"),
    "calculadora / simulador": ("calculadora", "simulador", "quanto-rende", "quanto-custa"),
    "comparativo / vale a pena": ("vale-a-pena", "melhor", "-vs-", "-ou-", "comparativo", "diferenca"),
    "golpe / segurança": ("golpe", "fraude", "seguranca", "phishing"),
    "fora do ar / problema": ("fora-do-ar", "nao-funciona", "erro", "sumiu", "bloqueado"),
    "calendário / sazonal": ("calendario", "decimo", "13o", "black-friday", "natal", "carnaval", "feriado"),
    "lista / dicas": ("dicas", "motivos", "formas", "ideias"),
    "como fazer / passo a passo": ("como-", "passo-a-passo", "tutorial"),
}

TABELAS = {
    "prioritarias": ("prioritárias", "prioritarias"),
    "blog": ("desempenho geral",),
    "eventos": ("eventos por p",),
    "departamentos": ("departamentos",),
}

# Colunas lidas. Form Submit e appl.Form não estão aqui de propósito: são ignorados.
# Se o dashboard renomear uma coluna, acrescente o novo nome aqui. O nome é comparado sem
# maiúsculas, acentos nem espaços repetidos ("Usuários" e "usuarios" são o mesmo nome).
METRICAS = {
    "impressions": "impressoes",
    "impressões": "impressoes",
    "url clicks": "cliques",
    "average position especial": "posicao",
    "posição média especial": "posicao",
    "posiçãa média": "posicao",
    "posição média": "posicao",
    "average position": "posicao",
    "total users": "usuarios",
    "usuários": "usuarios",
    "total de usuários": "usuarios",
    "sessions": "sessoes",
    "sessões": "sessoes",
    "average session duration": "duracao",
    "duração média da sessão": "duracao",
    "engagement rate": "engajamento",
    "taxa de engajamento": "engajamento",
    "eventos por usuário": "eventos_usuario",
    "event count per active user": "eventos_usuario",
    "contagem de eventos por usuário ativo": "eventos_usuario",
    "form start": "form_start",
    "início de formulário": "form_start",
    "cliques para o site": "cliques_site",
    "external click": "cliques_site",
    "pagina": "n_paginas",
    "posicao media": "posicao",
}

# Colunas que cada tabela precisa trazer (nome interno de METRICAS). Se faltar uma, o script para
# em vez de seguir sem a métrica.
OBRIGATORIAS = {
    "prioritarias": ("impressoes", "cliques", "posicao", "sessoes", "duracao", "eventos_usuario"),
    "blog": ("impressoes", "cliques", "posicao", "sessoes", "duracao", "engajamento"),
    "eventos": ("form_start", "cliques_site"),
    "departamentos": ("impressoes", "cliques", "sessoes"),
}

# Colunas que existem nos CSVs e são ignoradas de propósito (não geram aviso).
COLUNAS_IGNORADAS = ("Form Submit", "application_form_submit", "appl.Form")

CAUSAS = {
    ("outlier", "queda"): ("Perda de posição ou de CTR; mudança na página ou na SERP",
                           "Comparar posição e CTR da página entre os dois meses e revisar a página"),
    ("outlier", "alta"): ("Ganho de posição, demanda sazonal ou conteúdo atualizado",
                          "Confirmar o que mudou e replicar o padrão em páginas similares"),
    ("queda de CTR", ""): ("Respostas de IA ou outros recursos da SERP podem estar reduzindo o clique; mudança de title ou description",
                           "Comparar o CTR da página por faixa de posição no GSC"),
    ("mudança estrutural", ""): ("GA4 inclui todos os canais: campanha, tráfego do app ou mudança de tracking",
                                 "Repetir a análise com sessões google/organic"),
    ("outlier", "evento queda"): ("Mudança no CTA do post, no mix de canais ou no tracking do evento",
                                  "Revisar o CTA do post e confirmar o tracking do evento"),
    ("outlier", "evento alta"): ("Mudança no CTA do post ou no mix de canais",
                                 "Confirmar o que mudou e replicar o CTA em posts similares"),
    ("outlier", "posição"): ("Perda de posição por concorrência, mudança na SERP ou alteração na página",
                             "Comparar a posição da página no GSC entre os dois meses"),
    ("crescimento", "posição"): ("Ganho de posição por atualização do conteúdo, links internos ou perda de concorrente",
                                 "Identificar o que mudou na página e replicar em páginas similares"),
    ("crescimento", "demanda"): ("Aumento da demanda de busca (sazonalidade ou interesse no tema) com posição estável",
                                 "Confirmar a sazonalidade no histórico e reforçar o conteúdo enquanto a demanda dura"),
    ("crescimento", "ctr"): ("Melhora de title, description ou do resultado na SERP",
                             "Registrar o que mudou no snippet e testar em páginas similares"),
    ("crescimento", "misto"): ("Combinação de posição, demanda e CTR",
                               "Comparar posição, impressões e CTR da página entre os dois meses no GSC"),
    ("padrão", "comportamento"): ("Diferença de intenção do tráfego, de profundidade ou de CTA e links internos entre este grupo e o restante da base",
                                  "Varrer as páginas de referência e comparar formato, estrutura, CTAs e links internos com o restante da base"),
    ("padrão", "busca"): ("Posição, CTR ou demanda em comum entre as páginas do grupo; recursos da SERP, title e description ou sazonalidade do tema",
                          "Abrir as consultas das páginas de referência no GSC, comparar a SERP e classificar as consultas em marca e não-marca"),
    ("padrão", ""): ("A definir a partir das páginas do grupo com maior contribuição",
                     "Listar no GSC as páginas do grupo com maior variação"),
}

COLUNAS_ACHADOS = [
    "segmento", "site ou blog", "tipo", "entidade", "métrica", "valor atual", "valor de referência",
    "variação", "contribuição ao delta", "severidade",
    "causa provável a checar", "ação sugerida", "páginas de referência",
    "comportamento do grupo (GA4)", "em comum pelo script (URL e mapeamento)",
]


# ---------------------------------------------------------------- leitura
VAZIOS = {"", "-", "--", "—", "–", "n/a", "na", "n/d", "nd", "nan", "null", "none", "#n/a", "#div/0!", "#value!", "#ref!"}


def numero(texto, ptbr=False):
    """Converte o texto de uma célula em número (ou None se vazio/inválido).

    Aceita "1234.5", "1.234,5" (pt-BR), "12,5%" (vira 0,125, como as colunas Δ do dashboard),
    "R$ 1.234", sinal "−" (U+2212) e "(123)" negativo. Com `ptbr=True` (arquivo separado por `;`),
    "." é sempre milhar e "," é sempre decimal.
    """
    t = (texto or "").strip().replace(" ", "").replace(" ", "").replace("−", "-")
    if t.lower() in VAZIOS:
        return None
    negativo = t.startswith("(") and t.endswith(")")
    t = t.strip("()")
    percentual = t.endswith("%")
    t = re.sub(r"^([+-]?)(?:R\$|\$)", r"\1", t.rstrip("%"), flags=re.I).lstrip("+")
    if ptbr or ("," in t and "." in t and t.rfind(",") > t.rfind(".")):
        t = t.replace(".", "").replace(",", ".")  # 1.234,5
    elif "," in t:
        t = t.replace(",", "") if t.count(",") > 1 else t.replace(",", ".")  # 1,234,567 ou 12,5
    elif t.count(".") > 1:
        t = t.replace(".", "")  # 1.234.567
    try:
        x = float(t)
    except ValueError:
        return None
    if x != x or x in (float("inf"), float("-inf")):
        return None
    if percentual:
        x /= 100
    return -x if negativo else x


def normalizar_nome(texto):
    """Nome de coluna comparável: sem acento, minúsculo, com espaços e `_` reduzidos a um espaço.

    Variantes do delta ("∆", "delta", "Δ%", "% Δ") viram "δ" e "%" na mesma ordem em que aparecem.
    """
    texto = unicodedata.normalize("NFKD", texto or "")
    texto = "".join(c for c in texto if not unicodedata.combining(c)).lower()
    texto = texto.replace("∆", "δ").replace("Δ", "δ")
    texto = re.sub(r"\bdelta\b", "δ", texto)
    texto = re.sub(r"[\s_]+", " ", texto).strip()
    if re.fullmatch(r"%? ?[?�]|[?�] ?%?", texto):  # Δ perdido numa exportação em Windows-1252
        texto = texto.replace("?", "δ").replace("�", "δ")
    return texto


ALIAS_METRICAS = {normalizar_nome(k): v for k, v in METRICAS.items()}
NOMES_IGNORADOS = {normalizar_nome(k) for k in COLUNAS_IGNORADAS}
CORTE_PARECIDO = 0.88  # semelhança mínima para aceitar um nome de coluna "quase igual" a um conhecido


def reconhecer_coluna(nome, corrigidas=None):
    """Métrica interna de um nome de coluna já normalizado, ou None.

    Se o nome não é conhecido mas é quase igual a um (erro de digitação, plural), usa o parecido
    e registra a correção em `corrigidas`.
    """
    if nome in ALIAS_METRICAS:
        return ALIAS_METRICAS[nome]
    if len(nome) < 5 or nome in NOMES_IGNORADOS:
        return None
    parecido = difflib.get_close_matches(nome, ALIAS_METRICAS, n=1, cutoff=CORTE_PARECIDO)
    if not parecido:
        return None
    if corrigidas is not None:
        corrigidas.append((nome, parecido[0]))
    return ALIAS_METRICAS[parecido[0]]


def ler_csv(caminho):
    """Lê o CSV como lista de linhas de texto, qualquer que seja a exportação. Retorna (linhas, ptbr).

    Descobre sozinho a codificação (UTF-8 com ou sem BOM, UTF-16, Windows-1252) e o separador
    (`,`, `;` ou tab), e descarta linhas totalmente vazias. `ptbr` é True quando o separador é `;`
    (planilha em pt-BR: vírgula decimal e ponto de milhar).
    """
    bruto = Path(caminho).read_bytes()
    if bruto[:2] in (b"\xff\xfe", b"\xfe\xff"):
        texto = bruto.decode("utf-16")
    else:
        try:
            texto = bruto.decode("utf-8-sig")
        except UnicodeDecodeError:
            texto = bruto.decode("cp1252", errors="replace")
    texto = texto.replace("\x00", "")
    amostra = re.sub(r'"[^"]*"', "", "\n".join([l for l in texto.splitlines() if l.strip()][:10]))
    separador = max(",;\t", key=lambda s: (amostra.count(s), s == ","))
    linhas = [l for l in csv.reader(io.StringIO(texto, newline=""), delimiter=separador) if any(c.strip() for c in l)]
    return linhas, separador == ";"


def achar_cabecalho(linhas, conhecido):
    """Índice da linha de cabeçalho: a primeira das 10 primeiras com alguma coluna conhecida (títulos acima são pulados)."""
    for i, linha in enumerate(linhas[:10]):
        if any(conhecido(normalizar_nome(c)) for c in linha[1:] if c.strip()):
            return i
    return 0


def chave_url(url):
    """Chave para cruzar páginas entre tabelas: sem domínio, parâmetros, fragmento, maiúsculas e barra final."""
    u = re.sub(r"^[a-z][a-z0-9+.-]*://[^/]*", "", (url or "").strip(), flags=re.I)
    return "/" + unquote(u.split("#")[0].split("?")[0]).lower().strip("/")


def alinhar_chaves(outro, referencia):
    """Reescreve as chaves de `outro` com as de `referencia` quando só a grafia da URL difere.

    Retorna (dict alinhado, quantas chaves foram ajustadas, chaves sem página correspondente).
    Nenhuma linha é descartada: chave sem par ou repetida mantém a própria grafia.
    """
    indice = {}
    for k in referencia:
        indice.setdefault(chave_url(k), []).append(k)
    alinhado = {k: v for k, v in outro.items() if k in referencia}
    ajustadas, sem_par = 0, []
    for k, v in outro.items():
        if k in referencia:
            continue
        alvos = [a for a in indice.get(chave_url(k), []) if a not in alinhado]
        if alvos:
            ajustadas += 1
            for a in alvos:
                alinhado[a] = v
        else:
            alinhado[k] = v
            if chave_url(k) not in indice:
                sem_par.append(k)
    return alinhado, ajustadas, sem_par


def ler_tabela(caminho, tabela, ignorar=()):
    """Retorna {chave: {metrica: {"atual": x, "anterior": y}}}, as linhas descartadas e as colunas não reconhecidas.

    Para se faltar alguma coluna obrigatória da `tabela` (ver OBRIGATORIAS).
    """
    caminho = Path(caminho)
    linhas, ptbr = ler_csv(caminho)
    if not linhas:
        raise SystemExit(f"{caminho.name}: arquivo vazio.")
    linhas = linhas[achar_cabecalho(linhas, lambda n: n in ALIAS_METRICAS):]
    cabecalho = [normalizar_nome(c) for c in linhas[0]]

    colunas = []  # [metrica, indice_valor, indice_delta, delta_relativo]
    desconhecidas, corrigidas = [], []
    ultima = None
    for i, nome in enumerate(cabecalho):
        if i == 0:
            continue
        if "δ" in nome:
            if ultima is not None:
                ultima[2] = i
                ultima[3] = "%" in nome
            continue
        metrica = reconhecer_coluna(nome, corrigidas)
        if metrica is None and nome and nome not in NOMES_IGNORADOS:
            desconhecidas.append(linhas[0][i].strip())
        ultima = [metrica, i, None, False] if metrica and metrica not in ignorar else None
        if ultima:
            colunas.append(ultima)

    for lido, aceito in corrigidas:
        print(f"Aviso: {caminho.name}: coluna '{lido}' lida como '{aceito}' (nome parecido). Confira; se estiver certo, acrescente-a em METRICAS.")

    lidas = {c[0] for c in colunas}
    faltando = [m for m in OBRIGATORIAS[tabela] if m not in ignorar and m not in lidas]
    if faltando:
        aceitos = lambda m: ", ".join(f"'{k}'" for k, v in METRICAS.items() if v == m)
        raise SystemExit(
            f"{caminho.name}: faltam colunas obrigatórias: " + "; ".join(f"{m} (aceita {aceitos(m)})" for m in faltando)
            + f".\nColunas encontradas: {', '.join(c.strip() for c in linhas[0])}."
            + "\nSe o dashboard renomeou uma coluna, acrescente o novo nome em METRICAS, no início do analisar.py.")

    registros, descartadas = {}, 0
    for linha in linhas[1:]:
        chave = linha[0].strip()
        if chave in ("", "-"):
            descartadas += 1
            continue
        dados = {}
        for metrica, i_val, i_delta, relativo in colunas:
            atual = numero(linha[i_val], ptbr) if i_val < len(linha) else None
            delta = numero(linha[i_delta], ptbr) if i_delta is not None and i_delta < len(linha) else None
            anterior, zerou = None, False
            if atual is not None and delta is not None:
                if metrica == "posicao":  # dashboard usa posição negativa; Δ positivo = melhora
                    atual, anterior = abs(atual), abs(atual - delta)
                elif relativo:
                    anterior = atual / (1 + delta) if delta != -1 else None
                    zerou = delta == -1
                else:
                    anterior = atual - delta
            elif metrica == "posicao" and atual is not None:
                atual = abs(atual)
            dados[metrica] = {"atual": atual, "anterior": anterior}
            if zerou:  # Δ de -100%: o valor foi a zero e o mês anterior não dá para reconstruir
                dados[metrica]["zerou"] = True
        if all(d["atual"] is None for d in dados.values()):
            descartadas += 1
            continue
        registros[chave] = dados
    return registros, descartadas, desconhecidas


ALIAS_SEGMENTO = {"empresas": "pj", "ultravioleta": "uv", "nu croma": "croma"}


def achar_mapeamento(pasta, segmento):
    """Procura o CSV de URLs do blog do segmento: wpp_nubank_urls_<segmento>_blog*.csv ou mapeamento_blog_<segmento>.csv."""
    seg = segmento.lower().strip()
    nomes = {seg, ALIAS_SEGMENTO.get(seg, seg)}
    for arq in sorted(Path(pasta).glob("*.csv")):
        nome = arq.name.lower()
        for n in nomes:
            if nome.startswith(f"wpp_nubank_urls_{n}_blog") or nome == f"mapeamento_blog_{n}.csv":
                return arq
    return None


def ler_mapeamento(caminho):
    """Lê o CSV de URLs do blog. Os nomes das colunas são comparados sem maiúsculas nem acentos; no UV, `cluster` faz o papel de departamento.

    Valores vazios ou "-" viram "" (sem classificação). Para se faltar a coluna `pagina`.
    """
    def limpo(v):
        v = (v or "").strip()
        return "" if v == "-" else v

    linhas, _ = ler_csv(caminho)
    linhas = linhas[achar_cabecalho_mapa(linhas):]
    campos = linhas[0] if linhas else []
    nomes = [normalizar_nome(c) for c in campos]
    if "pagina" not in nomes:
        raise SystemExit(f"{Path(caminho).name}: falta a coluna 'pagina'. Colunas encontradas: {', '.join(campos)}.")
    mapa = {}
    for linha in linhas[1:]:
        reg = {n: limpo(linha[i]) for i, n in enumerate(nomes) if n and i < len(linha)}
        reg["departamento"] = reg.get("departamento") or reg.get("cluster", "")
        if reg.get("pagina"):
            mapa[reg["pagina"]] = reg
    return mapa


def achar_cabecalho_mapa(linhas):
    for i, linha in enumerate(linhas[:10]):
        if "pagina" in [normalizar_nome(c) for c in linha]:
            return i
    return 0


# ---------------------------------------------------------------- cálculo
def valor(d, metrica, campo="atual"):
    return (d.get(metrica) or {}).get(campo)


def variacao(d, metrica):
    atual, anterior = valor(d, metrica), valor(d, metrica, "anterior")
    if atual is None or not anterior:
        return None
    return atual / anterior - 1


def delta_abs(d, metrica):
    atual, anterior = valor(d, metrica), valor(d, metrica, "anterior")
    if atual is None or anterior is None:
        return None
    return atual - anterior


def sem_base_de_cliques(d):
    """Cliques no mês atual e Δ vazio no CSV: não há variação m/m para calcular."""
    atual = valor(d, "cliques")
    return atual is not None and atual > 0 and valor(d, "cliques", "anterior") is None


def pagina_zerou(d):
    """Cliques foram a zero (Δ de -100%). O valor do mês anterior não dá para reconstruir."""
    return bool((d.get("cliques") or {}).get("zerou"))


def sem_cliques_no_mes_anterior(d):
    """Δ de cliques vazio, mas com impressões no mês anterior: a página já existia e não tinha cliques.
    Página sem nenhum dado no mês anterior não entra em lista alguma."""
    return sem_base_de_cliques(d) and valor(d, "impressoes", "anterior") is not None


SITUACAO_ZEROU = "zerou no mês"
SITUACAO_VOLTOU = "sem cliques no mês anterior"


def listar_zeradas(tabela, lado):
    """Páginas zeradas ficam FORA dos achados e das variações. São as que não têm cliques em um dos dois meses:
    zeraram no mês (Δ de -100%) ou não tinham cliques no mês anterior. As de mais impressões vêm primeiro.

    Todas ficam no registro (das sem cliques no mês anterior, só as MAX_SEM_CLIQUES_ANTERIOR). `no_relatorio`
    sugere as que entram no relatório: zeraram no mês com ZERADA_IMPRESSOES_RELATORIO impressões ou mais.
    """
    saida = []
    for situacao, condicao, limite in ((SITUACAO_ZEROU, pagina_zerou, None),
                                       (SITUACAO_VOLTOU, sem_cliques_no_mes_anterior, MAX_SEM_CLIQUES_ANTERIOR)):
        paginas = sorted((c for c, d in tabela.items() if condicao(d)),
                         key=lambda c: -(valor(tabela[c], "impressoes") or 0))
        saida += [{"lado": lado, "pagina": c, "situacao": situacao, "cliques": valor(tabela[c], "cliques") or 0,
                   "impressoes": valor(tabela[c], "impressoes"),
                   "no_relatorio": situacao == SITUACAO_ZEROU
                                   and (valor(tabela[c], "impressoes") or 0) >= ZERADA_IMPRESSOES_RELATORIO}
                  for c in paginas[:limite]]
    return saida


def volume_ok(d):
    for campo in ("atual", "anterior"):
        imp, cli = valor(d, "impressoes", campo), valor(d, "cliques", campo)
        if (imp or 0) >= MIN_IMPRESSOES and (cli or 0) >= MIN_CLIQUES:
            return True
    return False


def total_comparavel(registros, metrica):
    """Totais do mês atual (todas as páginas) e do anterior (só quem tem base)."""
    atual = sum(valor(d, metrica) or 0 for d in registros.values())
    com_base = [d for d in registros.values() if valor(d, metrica, "anterior") is not None]
    base_atual = sum(valor(d, metrica) for d in com_base)
    base_anterior = sum(valor(d, metrica, "anterior") for d in com_base)
    return atual, base_atual, base_anterior


def media_ponderada(registros, metrica, peso, campo):
    num = den = 0
    for d in registros.values():
        v, p = valor(d, metrica, campo), valor(d, peso, campo)
        if v is not None and p:
            num += v * p
            den += p
    return num / den if den else None


def severidade(contribuicao):
    if contribuicao is None:
        return "observação"
    if abs(contribuicao) >= SEV_ALTA:
        return "alta"
    if abs(contribuicao) >= SEV_MEDIA:
        return "média"
    return "observação"


# ---------------------------------------------------------------- formatação
def fmt_num(x, casas=0):
    if x is None:
        return "sem dado"
    texto = f"{x:,.{casas}f}"
    return texto.replace(",", "X").replace(".", ",").replace("X", ".")


def fmt_pct(x):
    return "sem dado" if x is None else f"{x * 100:+,.1f}%".replace(",", "X").replace(".", ",").replace("X", ".")


def fmt_pp(x):
    return "sem dado" if x is None else f"{x * 100:+.1f}".replace(".", ",") + " p.p."


def fmt_mov_posicao(atual, anterior):
    """Posição menor é melhor: descreve o movimento em palavras para evitar ambiguidade de sinal."""
    if atual is None or anterior is None:
        return "sem dado"
    dif = atual - anterior
    if abs(dif) < 0.05:
        return "estável"
    return f"{'piorou' if dif > 0 else 'melhorou'} {abs(dif):.1f} posições".replace(".", ",")


# ---------------------------------------------------------------- achados
class Achados:
    def __init__(self, segmento):
        self.segmento = segmento
        self.linhas = []

    def add(self, bloco, tipo, entidade, metrica, atual, referencia, var, contribuicao,
            evidencia, sentido="", sev=None, paginas="", comportamento="", em_comum=""):
        causa, acao = CAUSAS[(tipo, sentido)]
        # blog: posts, departamentos, territórios e formatos; site: páginas de produto (prioritárias)
        lado = "blog" if "(blog)" in metrica or entidade.startswith(("departamento:", "território:", "formato")) else "site"
        self.linhas.append({
            "segmento": self.segmento, "site ou blog": lado, "tipo": tipo, "entidade": entidade,
            "métrica": metrica, "valor atual": atual, "valor de referência": referencia,
            "variação": var,
            "contribuição ao delta": "sem dado" if contribuicao is None else f"{contribuicao * 100:.1f}%".replace(".", ","),
            "severidade": sev or severidade(contribuicao),
            "nível de evidência": evidencia, "causa provável a checar": causa, "ação sugerida": acao,
            "páginas de referência": paginas,
            "comportamento do grupo (GA4)": comportamento, "em comum pelo script (URL e mapeamento)": em_comum,
            "_ordem": abs(contribuicao or 0),
        })


def contribuicoes(registros, metrica="cliques"):
    deltas = {k: delta_abs(d, metrica) for k, d in registros.items()}
    total = sum(abs(x) for x in deltas.values() if x is not None)
    return {k: (x / total if x is not None and total else None) for k, x in deltas.items()}


def faixa_iqr(valores):
    q1, _, q3 = statistics.quantiles(valores, n=4, method="inclusive")
    iqr = q3 - q1
    return q1 - FATOR_IQR * iqr, q3 + FATOR_IQR * iqr


def achar_outliers(achados, registros, origem, familia=None, bloco=3, so_com_contribuicao=True):
    contrib = contribuicoes(registros)
    grupos = {}
    for chave, d in registros.items():
        if variacao(d, "cliques") is not None and volume_ok(d):
            grupos.setdefault(familia(chave) if familia else "todas", []).append(chave)
    geral = [c for g in grupos.values() for c in g]
    if len(geral) < 4:
        return
    candidatos = []
    for nome, chaves in grupos.items():
        base = chaves if len(chaves) >= MIN_FAMILIA else geral
        baixo, alto = faixa_iqr([variacao(registros[c], "cliques") for c in base])
        for c in chaves:
            v = variacao(registros[c], "cliques")
            if v < baixo or v > alto:
                candidatos.append(c)
    for c in sorted(candidatos, key=lambda k: -abs(contrib[k] or 0))[:MAX_POR_TIPO]:
        if so_com_contribuicao and abs(contrib[c] or 0) < MIN_CONTRIBUICAO:
            continue
        d = registros[c]
        v = variacao(d, "cliques")
        achados.add(bloco, "outlier", c, f"cliques GSC ({origem})", fmt_num(valor(d, "cliques")),
                    fmt_num(valor(d, "cliques", "anterior")), fmt_pct(v), contrib[c], "Medido",
                    "queda" if v < 0 else "alta")


def achar_queda_ctr(achados, registros, origem):
    """Cliques caem bem mais que as impressões com a posição estável: o CTR caiu."""
    contrib = contribuicoes(registros)
    encontrados = []
    for c, d in registros.items():
        vi, vc = variacao(d, "impressoes"), variacao(d, "cliques")
        if vi is None or vc is None or not volume_ok(d) or vc >= 0:
            continue
        pos_ant, pos_atual = valor(d, "posicao", "anterior"), valor(d, "posicao")
        if pos_ant is not None and pos_atual is not None and abs(pos_atual - pos_ant) > POSICAO_ESTAVEL:
            continue
        if vi - vc >= GAP_QUEDA_CTR:
            encontrados.append((c, vi, vc))
    for c, vi, vc in sorted(encontrados, key=lambda t: -abs(contrib[t[0]] or 0))[:MAX_POR_TIPO]:
        d = registros[c]
        ctr = valor(d, "cliques") / valor(d, "impressoes")
        ctr_ant = valor(d, "cliques", "anterior") / valor(d, "impressoes", "anterior")
        achados.add(3, "queda de CTR", c,
                    f"CTR GSC ({origem}); impressões {fmt_pct(vi)}, cliques {fmt_pct(vc)}, posição estável",
                    f"{fmt_num(ctr * 100, 2)}%", f"{fmt_num(ctr_ant * 100, 2)}%", fmt_pct(ctr / ctr_ant - 1),
                    contrib[c], "Medido")


def achar_queda_posicao(achados, registros, origem):
    contrib = contribuicoes(registros)
    for c, d in registros.items():
        atual, anterior = valor(d, "posicao"), valor(d, "posicao", "anterior")
        if atual is None or anterior is None or (valor(d, "cliques") or 0) < MIN_CLIQUES:
            continue
        if atual - anterior >= QUEDA_POSICAO and volume_ok(d):
            achados.add(3, "outlier", c, f"posição média ({origem})", fmt_num(atual, 1),
                        fmt_num(anterior, 1), fmt_mov_posicao(atual, anterior),
                        contrib[c], "Medido", "posição")


def achar_salto_sessoes(achados, registros, origem):
    contrib = contribuicoes(registros, "sessoes")
    encontrados = []
    for c, d in registros.items():
        cli, cli_ant = valor(d, "cliques"), valor(d, "cliques", "anterior")
        ses, ses_ant = valor(d, "sessoes"), valor(d, "sessoes", "anterior")
        if not all([cli, cli_ant, ses, ses_ant]) or cli < MIN_CLIQUES or cli_ant < MIN_CLIQUES:
            continue
        razao = (ses / cli) / (ses_ant / cli_ant)
        if razao >= SALTO_SESSOES_POR_CLIQUE or razao <= 1 / SALTO_SESSOES_POR_CLIQUE:
            encontrados.append((c, ses / cli, ses_ant / cli_ant, razao))
    for c, atual, anterior, razao in sorted(encontrados, key=lambda t: -abs(contrib[t[0]] or 0))[:MAX_POR_TIPO]:
        achados.add(3, "mudança estrutural", c, f"sessões GA4 ÷ cliques GSC ({origem})",
                    fmt_num(atual, 1), fmt_num(anterior, 1), f"{razao:.1f}x".replace(".", ","),
                    contrib[c], "Indício")


def paginas_de_topo(registros):
    """As TOP_PAGINAS páginas de maior tráfego (cliques) do mês atual."""
    return sorted(registros, key=lambda c: -(valor(registros[c], "cliques") or 0))[:TOP_PAGINAS]


def resumo_topo(achados, registros, lado):
    """Passo geral sobre as páginas de maior tráfego: peso no segmento e anomalias já achadas nelas.

    Não gera achado nem bloco. Só diz se o topo tem anomalia; sem anomalia, a análise segue para as demais páginas.
    """
    topo = paginas_de_topo(registros)
    total = sum(valor(d, "cliques") or 0 for d in registros.values())
    if not topo or not total:
        return f"{lado}: sem dado para o passo geral das páginas de maior tráfego."
    cliques = sum(valor(registros[c], "cliques") or 0 for c in topo)
    contrib = contribuicoes(registros)
    peso = sum(contrib[c] or 0 for c in topo)
    anomalias = []
    for l in achados.linhas:
        if l["site ou blog"] == lado and l["entidade"] in topo and l["tipo"] != "padrão":
            item = f"{l['entidade']} ({l['tipo']})"
            if item not in anomalias:
                anomalias.append(item)
    situacao = ("anomalias: " + "; ".join(anomalias) + ". Trate-as primeiro e depois siga para as demais páginas"
                if anomalias else "nenhuma anomalia nelas: a análise segue para as páginas além do topo")
    return (f"{lado}: as {len(topo)} páginas de maior tráfego somam {fmt_num(cliques / total * 100, 1)}% dos cliques e "
            f"{fmt_pct(peso)} de contribuição ao delta de cliques; {situacao}.")


def classificar_crescimento(d):
    """Lê impressões e posição da mesma página para dizer de onde veio o ganho de cliques."""
    pos, pos_ant = valor(d, "posicao"), valor(d, "posicao", "anterior")
    subiu = pos_ant - pos if pos is not None and pos_ant is not None else None  # positivo = melhorou
    vi = variacao(d, "impressoes")
    if subiu is not None and subiu >= POSICAO_ESTAVEL:
        return "posição"
    if vi is not None and vi >= CRESC_DEMANDA and (subiu is None or abs(subiu) < POSICAO_ESTAVEL):
        return "demanda"
    if vi is not None and vi < CRESC_DEMANDA:
        return "ctr"
    return "misto"


ROTULO_CRESCIMENTO = {"posição": "posição", "demanda": "demanda", "ctr": "CTR", "misto": "posição, demanda e CTR combinados"}


def achar_crescimentos(achados, registros, origem):
    maiores = set(paginas_de_topo(registros))
    contrib = contribuicoes(registros)
    ja_em_outliers = {l["entidade"] for l in achados.linhas
                      if l["tipo"] == "outlier" and l["métrica"].startswith("cliques GSC")}
    crescendo = []
    for c, d in registros.items():
        atual, anterior = valor(d, "cliques"), valor(d, "cliques", "anterior")
        if atual is None or anterior is None:  # sem base de comparação: não é crescimento
            continue
        if anterior >= CRESC_BASE_MIN and atual - anterior >= CRESC_GANHO_MIN and atual / anterior - 1 >= CRESC_VARIACAO:
            crescendo.append((c, atual - anterior))
    # as páginas de topo vêm primeiro; o restante completa as vagas, do maior para o menor ganho
    ordenados = sorted(crescendo, key=lambda t: (t[0] not in maiores, -t[1]))
    # quem já é outlier de cliques entra sempre e não ocupa vaga: no registro as duas viram uma linha só
    novos = {c for c, _ in [t for t in ordenados if t[0] not in ja_em_outliers][:MAX_CRESC_POR_LADO]}
    for c, _ in [t for t in ordenados if t[0] in novos or t[0] in ja_em_outliers]:
        d = registros[c]
        classe = classificar_crescimento(d)
        topo = f"; entre as {TOP_PAGINAS} de maior tráfego" if c in maiores else ""
        achados.add(4, "crescimento", c, f"cliques GSC ({origem}), ganho por {ROTULO_CRESCIMENTO[classe]}{topo}",
                    fmt_num(valor(d, "cliques")), fmt_num(valor(d, "cliques", "anterior")),
                    fmt_pct(variacao(d, "cliques")), contrib[c], "Medido", classe, sev="destaque")


def achar_taxas_evento(achados, blog, eventos, origem="blog", metricas=(("form_start", "form start por sessão"), ("cliques_site", "cliques para o site por sessão"))):
    encontrados = []
    for c, ev in eventos.items():
        b = blog.get(c)
        if not b:
            continue
        for metrica, rotulo in metricas:
            n, n_ant = valor(ev, metrica), valor(ev, metrica, "anterior")
            s, s_ant = valor(b, "sessoes"), valor(b, "sessoes", "anterior")
            if not all([n, n_ant, s, s_ant]) or max(n, n_ant) < MIN_EVENTOS:
                continue
            taxa, taxa_ant = n / s, n_ant / s_ant
            v = taxa / taxa_ant - 1
            if abs(v) >= VARIACAO_TAXA_EVENTO:
                encontrados.append((c, rotulo, taxa, taxa_ant, v, abs(n - n_ant)))
    total = sum(e[5] for e in encontrados) or 1
    for c, rotulo, taxa, taxa_ant, v, d_abs in sorted(encontrados, key=lambda t: -t[5])[:MAX_POR_TIPO]:
        achados.add(7, "outlier", c, f"{rotulo} ({origem})", fmt_num(taxa, 3), fmt_num(taxa_ant, 3),
                    fmt_pct(v), d_abs / total, "Medido", "evento queda" if v < 0 else "evento alta")


def achar_padroes_grupos(achados, registros, rotulo, bloco, paginas=None, evidencia="Medido", min_paginas=0):
    """Grupos (departamento, território, formato) que concentram ganho ou perda de cliques.

    `paginas` mapeia cada grupo às suas páginas, da maior para a menor variação de cliques.
    """
    contrib = contribuicoes(registros)
    for g, d in registros.items():
        pags = (paginas or {}).get(g, [])
        if len(pags) < min_paginas:
            continue
        v = variacao(d, "cliques")
        if v is None or (valor(d, "cliques") or 0) < MIN_CLIQUES:
            continue
        if abs(v) >= LIMIAR_DEPTO_VARIACAO or abs(contrib[g] or 0) >= LIMIAR_DEPTO_CONTRIBUICAO:
            referencia = ""
            if pags:
                referencia = f"{len(pags)} páginas no grupo; maiores variações de cliques: {', '.join(pags[:PAGINAS_REFERENCIA])}"
            achados.add(bloco, "padrão", f"{rotulo}: {g}", "cliques GSC", fmt_num(valor(d, "cliques")),
                        fmt_num(valor(d, "cliques", "anterior")), fmt_pct(v), contrib[g], evidencia,
                        paginas=referencia)


def agrupar_por(blog, chave):
    """Soma impressões, cliques e sessões por grupo, só com as páginas que têm base de comparação m/m."""
    grupos = {}
    for pagina, d in blog.items():
        if valor(d, "cliques", "anterior") is None:
            continue
        g = grupos.setdefault(chave(pagina), {m: {"atual": 0, "anterior": 0} for m in ("impressoes", "cliques", "sessoes")})
        for m in g:
            g[m]["atual"] += valor(d, m) or 0
            g[m]["anterior"] += valor(d, m, "anterior") or 0
    return grupos


def paginas_por_grupo(blog, chave):
    """Páginas de cada grupo, da maior para a menor variação absoluta de cliques."""
    grupos = {}
    for pagina, d in blog.items():
        delta = delta_abs(d, "cliques")
        if delta is not None:
            grupos.setdefault(chave(pagina), []).append((abs(delta), pagina))
    return {g: [p for _, p in sorted(itens, reverse=True)] for g, itens in grupos.items()}


def formato_da_url(pagina):
    slug = pagina.lower().strip("/")
    for formato, marcas in FORMATOS.items():
        if any(m in slug for m in marcas):
            return formato
    return "outros formatos"


def extensao_do_slug(pagina):
    palavras = [p for p in pagina.split("?")[0].strip("/").split("/")[-1].split("-") if p]
    if len(palavras) <= 4:
        return "slug curto (até 4 palavras)"
    return "slug médio (5 a 8 palavras)" if len(palavras) <= 8 else "slug longo (9 palavras ou mais)"


def produto_da_url(pagina):
    partes = [p for p in pagina.split("?")[0].strip("/").split("/") if p]
    return partes[1] if len(partes) > 1 else "raiz do segmento"


# ---------------------------------------------------------------- padrões de comportamento
def percentil(valores, p):
    """p = 25, 50 ou 75."""
    if len(valores) < 4:
        return None
    return statistics.quantiles(valores, n=4, method="inclusive")[{25: 0, 50: 1, 75: 2}[p]]


def taxa(d, metrica, campo="atual"):
    sessoes = valor(d, "sessoes", campo)
    return (valor(d, metrica, campo) or 0) / sessoes if sessoes else None


def sinal_engajamento(d):
    """Média das variações de duração da sessão e de taxa de engajamento disponíveis."""
    vs = [v for v in (variacao(d, "duracao"), variacao(d, "engajamento")) if v is not None]
    return sum(vs) / len(vs) if vs else None


def perfil_do_blog(blog, eventos):
    """Junta os eventos do blog (form start e cliques para o site) às métricas de cada página."""
    perfil = {}
    for pagina, d in blog.items():
        novo = dict(d)
        for metrica in ("form_start", "cliques_site"):
            novo[metrica] = (eventos.get(pagina) or {}).get(metrica) or {"atual": 0, "anterior": None}
        perfil[pagina] = novo
    return perfil


def grupos_de_comportamento(perfil, populacao, modo):
    """{nome: (páginas, "perfil" ou "movimento")} para o conjunto de páginas da população."""
    def limiar(metrica, x):
        v = [valor(perfil[p], metrica) for p in populacao if valor(perfil[p], metrica) is not None]
        return percentil(v, x)

    def limiar_taxa(metrica, x):
        v = [t for t in (taxa(perfil[p], metrica) for p in populacao) if t is not None]
        ref = percentil(v, x)
        if ref == 0 and x == 75:  # a maioria das páginas não tem evento: usa só quem tem
            ref = percentil([t for t in v if t > 0], x)
        return ref

    grupos = {}

    def definir(nome, tipo, condicao):
        def seguro(d):
            try:
                return bool(condicao(d))
            except TypeError:  # métrica ausente na página
                return False
        paginas = [p for p in populacao if seguro(perfil[p])]
        if paginas:
            grupos[nome] = (paginas, tipo)

    if modo == "blog":
        dur_alta, dur_baixa = limiar("duracao", 75), limiar("duracao", 25)
        eng_alto, eng_baixo = limiar("engajamento", 75), limiar("engajamento", 25)
        ses_alta = limiar("sessoes", 75)
        fs_alto, cs_alto = limiar_taxa("form_start", 75), limiar_taxa("cliques_site", 75)
        soma = [taxa(perfil[p], "form_start") + taxa(perfil[p], "cliques_site") for p in populacao]
        soma_mediana = percentil(soma, 50)
        if None not in (dur_alta, eng_alto):
            definir("leitura profunda (engajamento e duração no quartil superior)", "perfil",
                    lambda d: valor(d, "engajamento") >= eng_alto and valor(d, "duracao") >= dur_alta)
        if None not in (dur_baixa, eng_baixo):
            definir("visita rápida (engajamento e duração no quartil inferior)", "perfil",
                    lambda d: valor(d, "engajamento") <= eng_baixo and valor(d, "duracao") <= dur_baixa)
        if None not in (fs_alto, cs_alto):
            definir("ponte forte (form start ou cliques para o site por sessão no quartil superior)", "perfil",
                    lambda d: taxa(d, "form_start") >= fs_alto or taxa(d, "cliques_site") >= cs_alto)
        if ses_alta is not None and soma_mediana is not None:
            definir("alto volume e ponte fraca (sessões no quartil superior, eventos por sessão abaixo da mediana)", "perfil",
                    lambda d: valor(d, "sessoes") >= ses_alta
                    and taxa(d, "form_start") + taxa(d, "cliques_site") <= soma_mediana)
    else:
        dur_alta, dur_baixa = limiar("duracao", 75), limiar("duracao", 25)
        ev_alto = limiar("eventos_usuario", 75)
        if dur_alta is not None:
            definir("sessões longas (duração no quartil superior)", "perfil", lambda d: valor(d, "duracao") >= dur_alta)
            definir("sessões curtas (duração no quartil inferior)", "perfil", lambda d: valor(d, "duracao") <= dur_baixa)
        if ev_alto is not None:
            definir("alta interação (eventos por usuário no quartil superior)", "perfil",
                    lambda d: (valor(d, "eventos_usuario") or 0) >= ev_alto)

    def movimento(d):
        v, s = variacao(d, "cliques"), sinal_engajamento(d)
        if v is None or s is None or not volume_ok(d):
            return None
        sobe, cai = v >= LIMIAR_CLIQUES_COMP, v <= -LIMIAR_CLIQUES_COMP
        if sobe and s >= LIMIAR_SINAL_ENGAJ:
            return "cresce e engaja mais"
        if sobe and s <= -LIMIAR_SINAL_ENGAJ:
            return "cresce, mas engaja menos"
        if cai and s >= LIMIAR_SINAL_ENGAJ:
            return "perde cliques, mas engaja mais"
        if cai and s <= -LIMIAR_SINAL_ENGAJ:
            return "perde cliques e engajamento"
        return None

    for nome in ("cresce e engaja mais", "cresce, mas engaja menos", "perde cliques, mas engaja mais",
                 "perde cliques e engajamento"):
        definir(nome, "movimento", lambda d, nome=nome: movimento(d) == nome)
    return grupos


def descrever_comportamento(sub, populacao):
    """Indicadores de GA4 do grupo, com a taxa de eventos comparada à da base."""
    partes = []
    ses = total_comparavel(sub, "sessoes")
    if ses[2]:
        partes.append(f"sessões {fmt_pct(ses[1] / ses[2] - 1)}")
    for metrica, nome in (("duracao", "duração média da sessão"), ("engajamento", "taxa de engajamento")):
        a = media_ponderada(sub, metrica, "sessoes", "atual")
        b = media_ponderada(sub, metrica, "sessoes", "anterior")
        if a is not None and b:
            atual_txt = f"{fmt_num(a, 1)}s" if metrica == "duracao" else f"{fmt_num(a * 100, 1)}%"
            partes.append(f"{nome} {atual_txt} ({fmt_pct(a / b - 1)})")
    a = media_ponderada(sub, "eventos_usuario", "usuarios", "atual")
    b = media_ponderada(sub, "eventos_usuario", "usuarios", "anterior")
    if a is not None and b:
        partes.append(f"eventos por usuário {fmt_num(a, 1)} ({fmt_pct(a / b - 1)})")
    for metrica, nome in (("form_start", "form start por sessão"), ("cliques_site", "cliques para o site por sessão")):
        if not any(metrica in d for d in sub.values()):
            continue
        sessoes = sum(valor(d, "sessoes") or 0 for d in sub.values())
        sessoes_base = sum(valor(d, "sessoes") or 0 for d in populacao.values())
        if sessoes and sessoes_base:
            grupo = sum(valor(d, metrica) or 0 for d in sub.values()) / sessoes
            base = sum(valor(d, metrica) or 0 for d in populacao.values()) / sessoes_base
            partes.append(f"{nome} {fmt_num(grupo * 100, 2)}% (base {fmt_num(base * 100, 2)}%)")
    return "; ".join(partes)


def em_comum(paginas, base, atributos):
    """Características (formato, departamento, produto...) em que o grupo tem mais participação que a base."""
    candidatos = []
    for nome, funcao in atributos.items():
        no_grupo, na_base = {}, {}
        for p in base:
            na_base[funcao(p)] = na_base.get(funcao(p), 0) + 1
        for p in paginas:
            no_grupo[funcao(p)] = no_grupo.get(funcao(p), 0) + 1
        for v, c in no_grupo.items():
            if v in ("outros formatos", "sem classificação") or c < MIN_PAGINAS_ATRIBUTO:
                continue
            part_grupo, part_base = c / len(paginas), na_base[v] / len(base)
            if part_grupo >= PARTICIPACAO_MIN and part_grupo / part_base >= LIFT_MIN:
                candidatos.append((part_grupo / part_base,
                                   f"{nome}: {v} ({part_grupo * 100:.0f}% do grupo, {part_base * 100:.0f}% da base)"))
    return "; ".join(t for _, t in sorted(candidatos, reverse=True)[:3])


def achar_comportamentos(achados, perfil, origem, atributos, modo):
    populacao = [p for p, d in perfil.items()
                 if valor(d, "cliques", "anterior") is not None and valor(d, "sessoes", "anterior") is not None
                 and (valor(d, "sessoes") or 0) >= MIN_SESSOES]
    if len(populacao) < 2 * MIN_PAGINAS_PADRAO:
        return
    contrib = contribuicoes(perfil)
    base = {p: perfil[p] for p in populacao}
    for nome, (paginas, tipo) in grupos_de_comportamento(perfil, populacao, modo).items():
        if len(paginas) < MIN_PAGINAS_PADRAO:
            continue
        sub = {p: perfil[p] for p in paginas}
        _, atual, anterior = total_comparavel(sub, "cliques")
        if not anterior:
            continue
        ordem = (lambda p: -(valor(perfil[p], "sessoes") or 0)) if tipo == "perfil" \
            else (lambda p: -abs(delta_abs(perfil[p], "cliques") or 0))
        destaque = sorted(paginas, key=ordem)[:PAGINAS_REFERENCIA]
        ordenacao = "maior volume de sessões" if tipo == "perfil" else "maiores variações de cliques"
        achados.add(5, "padrão", f"comportamento: {nome}", f"cliques GSC ({origem}); {len(paginas)} páginas",
                    fmt_num(atual), fmt_num(anterior), fmt_pct(atual / anterior - 1),
                    sum(contrib.get(p) or 0 for p in paginas), "Medido", "comportamento",
                    paginas=f"{len(paginas)} páginas no grupo; {ordenacao}: {', '.join(destaque)}",
                    comportamento=descrever_comportamento(sub, base),
                    em_comum=em_comum(paginas, populacao, atributos))


# ---------------------------------------------------------------- padrões de busca
def _entra_na_busca(d):
    """Página com volume para os padrões de busca: fora as sem base de comparação e as zeradas."""
    return (not sem_base_de_cliques(d) and not pagina_zerou(d)
            and (valor(d, "impressoes") or 0) >= PISO_IMPRESSOES_BUSCA)


def _referencias_busca(paginas, registros):
    ordem = sorted(paginas, key=lambda p: -abs(delta_abs(registros[p], "cliques") or valor(registros[p], "impressoes") or 0))
    return f"{len(paginas)} páginas no grupo; maiores variações de cliques ou volume: {', '.join(ordem[:PAGINAS_REFERENCIA])}"


def achar_padroes_ctr_por_faixa(achados, registros, origem, atributos):
    """Páginas com CTR bem abaixo do padrão da própria faixa de posição (metade da mediana ou menos).

    A comparação é com a mediana da faixa no mesmo mês, então a queda geral de CTR (por exemplo, por respostas de IA na SERP)
    já está na mediana: o que aparece é o que fica abaixo do padrão das páginas vizinhas.

    O peso de cada página é a diferença de cliques até a mediana da faixa (impressões x diferença de CTR), e não o delta m/m.
    Cada grupo fica com as MAX_PAGINAS_CTR_FAIXA páginas de maior diferença e precisa ter MIN_PAGINAS_CTR_FAIXA ou mais.
    """
    candidatas = {p: d for p, d in registros.items()
                  if _entra_na_busca(d) and valor(d, "posicao") is not None and valor(d, "cliques") is not None}
    total_cliques = sum(valor(d, "cliques") or 0 for d in registros.values())
    for baixo, alto in FAIXAS_POSICAO:
        faixa = [p for p, d in candidatas.items() if baixo <= valor(d, "posicao") < alto + 1]
        if len(faixa) < 2 * MIN_PAGINAS_PADRAO:
            continue
        ctr = {p: valor(candidatas[p], "cliques") / valor(candidatas[p], "impressoes") for p in faixa}
        mediana = statistics.median(ctr.values())
        if not mediana:
            continue
        diferenca = {p: valor(candidatas[p], "impressoes") * (mediana - ctr[p])
                     for p in faixa if ctr[p] <= mediana * LIMIAR_CTR_FAIXA}
        grupo = sorted(diferenca, key=lambda p: -diferenca[p])[:MAX_PAGINAS_CTR_FAIXA]
        if len(grupo) < MIN_PAGINAS_CTR_FAIXA:
            continue
        sub = {p: candidatas[p] for p in grupo}
        cliques = sum(valor(d, "cliques") for d in sub.values())
        impressoes = sum(valor(d, "impressoes") for d in sub.values())
        ctr_grupo = cliques / impressoes
        peso = sum(diferenca[p] for p in grupo)
        peso_lado = (peso / total_cliques) if total_cliques else None
        achados.add(6, "padrão", f"busca: CTR abaixo do esperado na faixa de posição {baixo} a {alto}",
                    f"CTR GSC ({origem}); as {len(grupo)} páginas de maior diferença (de {len(diferenca)} abaixo do esperado); "
                    f"faltam {fmt_num(peso)} cliques até a mediana da faixa",
                    f"{fmt_num(ctr_grupo * 100, 2)}%", f"mediana da faixa {fmt_num(mediana * 100, 2)}%",
                    fmt_pct(ctr_grupo / mediana - 1), None if peso_lado is None else -peso_lado, "Medido", "busca",
                    paginas=f"{len(grupo)} páginas, da maior para a menor diferença de cliques: {', '.join(grupo)}",
                    em_comum=em_comum(grupo, faixa, atributos))


def causa_da_queda(d):
    """Posição, CTR (com posição estável) ou demanda para uma página cujos cliques caíram; None se não caiu o bastante."""
    vc, vi = variacao(d, "cliques"), variacao(d, "impressoes")
    if vc is None or vc > -LIMIAR_QUEDA_CAUSA:
        return None
    pos, pos_ant = valor(d, "posicao"), valor(d, "posicao", "anterior")
    if pos is not None and pos_ant is not None and pos - pos_ant > POSICAO_ESTAVEL:
        return "posição"
    estavel = pos is None or pos_ant is None or abs(pos - pos_ant) <= POSICAO_ESTAVEL
    if estavel and vi is not None and vi - vc >= GAP_QUEDA_CTR:
        return "CTR"
    if estavel and vi is not None and vi <= -LIMIAR_QUEDA_CAUSA:
        return "demanda"
    return None


ROTULO_CAUSA = {"posição": "posição piorou", "CTR": "queda de CTR com posição estável",
                "demanda": "demanda (impressões em queda, posição estável)"}


def achar_padroes_quedas_por_causa(achados, registros, origem, atributos):
    """Quantas páginas caíram por posição, por CTR com posição estável ou por demanda; grupos de 5 ou mais."""
    contrib = contribuicoes(registros)
    populacao = [p for p, d in registros.items() if _entra_na_busca(d) and variacao(d, "cliques") is not None]
    por_causa = {}
    for p in populacao:
        causa = causa_da_queda(registros[p])
        if causa:
            por_causa.setdefault(causa, []).append(p)
    for causa, grupo in por_causa.items():
        if len(grupo) < MIN_PAGINAS_PADRAO:
            continue
        sub = {p: registros[p] for p in grupo}
        _, atual, anterior = total_comparavel(sub, "cliques")
        achados.add(6, "padrão", f"busca: quedas por {ROTULO_CAUSA[causa]}",
                    f"cliques GSC ({origem}); {len(grupo)} páginas",
                    fmt_num(atual), fmt_num(anterior), fmt_pct(atual / anterior - 1) if anterior else "sem dado",
                    sum(contrib.get(p) or 0 for p in grupo), "Medido", "busca",
                    paginas=_referencias_busca(grupo, registros),
                    em_comum=em_comum(grupo, populacao, atributos))


def achar_padroes_busca(achados, registros, origem, atributos):
    achar_padroes_ctr_por_faixa(achados, registros, origem, atributos)
    achar_padroes_quedas_por_causa(achados, registros, origem, atributos)


# ---------------------------------------------------------------- saída
def ordenar_achados(achados):
    ordem_sev = {"alta": 0, "destaque": 1, "média": 2, "observação": 3}
    return sorted(achados.linhas, key=lambda r: (ordem_sev[r["severidade"]], -r["_ordem"]))


def localizar(pasta, segmento):
    achados = {}
    seg = normalizar_nome(segmento)
    for arquivo in sorted(pasta.glob("*.csv")):
        nome = normalizar_nome(arquivo.name)  # sem acento, caixa, "_" nem espaço duplicado/não separável
        if seg not in nome:
            continue
        for tabela, chaves in TABELAS.items():
            if any(normalizar_nome(k) in nome for k in chaves):
                achados[tabela] = arquivo
    return achados


def perguntar_argumentos():
    """Modo interativo: usado quando o script abre sem argumentos."""
    print("Nenhum argumento informado. Responda as perguntas (Enter aceita o valor entre colchetes).\n")
    aqui = str(Path(__file__).resolve().parent)
    pasta = input(f"Pasta com os CSVs do dashboard [{aqui}]: ").strip().strip('"') or aqui
    segmento = ""
    while not segmento:
        segmento = input("Segmento, como aparece no nome dos CSVs (por exemplo, core): ").strip()
    hoje = date.today()
    ano, mes = (hoje.year, hoje.month - 1) if hoje.month > 1 else (hoje.year - 1, 12)
    padrao_mes = f"{ano}-{mes:02d}"
    mes_ref = input(f"Mês do relatório, AAAA-MM [{padrao_mes}]: ").strip() or padrao_mes
    candidato = achar_mapeamento(pasta, segmento)
    if candidato:
        mapeamento = input(f"CSV de URLs do blog [{candidato.name}]: ").strip().strip('"') or str(candidato)
    else:
        mapeamento = input("CSV de URLs do blog (Enter para pular): ").strip().strip('"')
    print()
    argv = [pasta, segmento, mes_ref]
    return argv + ["--mapeamento", mapeamento] if mapeamento else argv


def main(argv=None):
    ap = argparse.ArgumentParser(description="Calcula os achados do relatório mensal de SEO.")
    ap.add_argument("pasta")
    ap.add_argument("segmento")
    ap.add_argument("mes", help="AAAA-MM")
    ap.add_argument("--max", type=int, default=15, help="máximo de linhas por lado já marcadas para investigar")
    ap.add_argument("--mapeamento", help="CSV de URLs do blog (pagina, departamento, territorio); se omitido, o script procura wpp_nubank_urls_<segmento>_blog*.csv na PASTA")
    args = ap.parse_args(argv)

    pasta = Path(args.pasta)
    arquivos = localizar(pasta, args.segmento)
    faltando = [t for t in TABELAS if t not in arquivos]
    if faltando:
        raise SystemExit(f"Arquivos não encontrados para '{args.segmento}': {', '.join(faltando)}")

    prio, d_prio, x_prio = ler_tabela(arquivos["prioritarias"], "prioritarias")
    blog, d_blog, x_blog = ler_tabela(arquivos["blog"], "blog")
    eventos, d_ev, x_ev = ler_tabela(arquivos["eventos"], "eventos")
    deptos, d_dep, x_dep = ler_tabela(arquivos["departamentos"], "departamentos", ignorar=("posicao",))
    nao_reconhecidas = [f"{t}: {', '.join(x)}" for t, x in
                        (("páginas prioritárias", x_prio), ("blog", x_blog), ("eventos do blog", x_ev), ("departamentos", x_dep)) if x]
    for linha in nao_reconhecidas:
        print(f"Aviso: colunas não reconhecidas e ignoradas ({linha}). Se forem métricas novas, acrescente-as em METRICAS.")
    arq_mapa = Path(args.mapeamento) if args.mapeamento else achar_mapeamento(pasta, args.segmento)
    mapeamento = ler_mapeamento(arq_mapa) if arq_mapa else {}
    if arq_mapa:
        print(f"CSV de URLs do blog: {arq_mapa.name} ({len(mapeamento)} páginas)")

    # cruza as URLs do blog entre as tabelas sem depender de barra final, maiúsculas ou parâmetros
    eventos, aj_ev, sem_par_ev = alinhar_chaves(eventos, blog)
    n_mapa = len(mapeamento)
    mapeamento, aj_mapa, _ = alinhar_chaves(mapeamento, blog)
    sem_linha_mapa = [p for p in blog if p not in mapeamento] if arq_mapa else []

    achados = Achados(args.segmento)
    achar_outliers(achados, prio, "páginas prioritárias", so_com_contribuicao=False)
    achar_queda_ctr(achados, prio, "páginas prioritárias")
    achar_salto_sessoes(achados, prio, "páginas prioritárias")
    achar_queda_posicao(achados, prio, "páginas prioritárias")
    achar_crescimentos(achados, prio, "páginas prioritárias")
    # form start do site: só quando o CSV de prioritárias traz Form Start e sessões, os dois com Δ
    if any(valor(d, "form_start") is not None for d in prio.values()):
        achar_taxas_evento(achados, prio, prio, "páginas prioritárias", (("form_start", "form start por sessão"),))

    familia = (lambda p: (mapeamento.get(p) or {}).get("departamento") or "sem classificação") if mapeamento else None
    achar_outliers(achados, blog, "blog", familia=familia, bloco=3)
    achar_queda_ctr(achados, blog, "blog")
    achar_salto_sessoes(achados, blog, "blog")
    achar_queda_posicao(achados, blog, "blog")
    achar_crescimentos(achados, blog, "blog")
    achar_taxas_evento(achados, blog, eventos)
    def do_mapeamento(campo):
        return lambda p: (mapeamento.get(p) or {}).get(campo, "").strip() or "sem classificação"

    if mapeamento:
        achar_padroes_grupos(achados, deptos, "departamento", 5,
                             paginas=paginas_por_grupo(blog, do_mapeamento("departamento")))
        achar_padroes_grupos(achados, agrupar_por(blog, do_mapeamento("territorio")), "território", 5,
                             paginas=paginas_por_grupo(blog, do_mapeamento("territorio")),
                             min_paginas=MIN_PAGINAS_PADRAO)
    else:
        achar_padroes_grupos(achados, deptos, "departamento", 5)
    por_formato = agrupar_por(blog, formato_da_url)
    por_formato.pop("outros formatos", None)
    achar_padroes_grupos(achados, por_formato, "formato (inferido pela URL)", 5,
                         paginas=paginas_por_grupo(blog, formato_da_url), evidencia="Indício",
                         min_paginas=MIN_PAGINAS_PADRAO)

    # padrões de comportamento: qualquer página do blog (CSV de desempenho geral + eventos) e as prioritárias
    atributos_blog = {"formato (pela URL)": formato_da_url, "extensão do slug": extensao_do_slug}
    if mapeamento:
        atributos_blog["departamento"] = do_mapeamento("departamento")
        atributos_blog["território"] = do_mapeamento("territorio")
    atributos_site = {"produto (pela URL)": produto_da_url, "extensão do slug": extensao_do_slug}
    achar_comportamentos(achados, perfil_do_blog(blog, eventos), "blog", atributos_blog, "blog")
    achar_comportamentos(achados, prio, "páginas prioritárias", atributos_site, "site")

    # padrões de busca (GSC): CTR por faixa de posição e quedas por causa (posição, CTR ou demanda)
    achar_padroes_busca(achados, blog, "blog", atributos_blog)
    achar_padroes_busca(achados, prio, "páginas prioritárias", atributos_site)

    soma_dep = sum(valor(d, "cliques") or 0 for d in deptos.values())
    soma_blog = sum(valor(d, "cliques") or 0 for d in blog.values())
    sem_base = sum(1 for d in blog.values() if valor(d, "cliques", "anterior") is None)
    zeradas = listar_zeradas(prio, "site") + listar_zeradas(blog, "blog")

    # informações da rodada: vão para o resumo, junto dos campos que o analista preenche
    info = [
        ("rodada", f"Segmento {args.segmento}, mês {args.mes}, gerado em {date.today().isoformat()}, script {VERSAO}."),
        ("achados", f"Site (páginas prioritárias) {sum(r['site ou blog'] == 'site' for r in achados.linhas)}, "
                    f"blog {sum(r['site ou blog'] == 'blog' for r in achados.linhas)}."),
        ("páginas zeradas", "Sem cliques em um dos dois meses. No blog: "
                            f"{fmt_num(sum(pagina_zerou(d) for d in blog.values()))} zeraram no mês e "
                            f"{fmt_num(sum(sem_cliques_no_mes_anterior(d) for d in blog.values()))} não tinham cliques no mês anterior. "
                            f"Nas prioritárias: {fmt_num(sum(pagina_zerou(d) for d in prio.values()))} e "
                            f"{fmt_num(sum(sem_cliques_no_mes_anterior(d) for d in prio.values()))}. "
                            f"O registro lista todas as que zeraram no mês e, por lado, as {MAX_SEM_CLIQUES_ANTERIOR} de mais impressões "
                            f"sem cliques no mês anterior. Vêm marcadas para o relatório as que zeraram com "
                            f"{fmt_num(ZERADA_IMPRESSOES_RELATORIO)} impressões ou mais; o analista pode marcar outras."),
        ("leitura dos CSVs", f"Linhas lidas: prioritárias {len(prio)}, blog {len(blog)}, eventos {len(eventos)}, "
                             f"departamentos {len(deptos)}. Descartadas: {d_prio + d_blog + d_ev + d_dep}. "
                             f"Páginas do blog fora das variações: {sem_base}."),
        ("colunas", "Todas reconhecidas, ou ignoradas de propósito (form submit)." if not nao_reconhecidas
                    else "Não reconhecidas e ignoradas: " + "; ".join(nao_reconhecidas) + "."),
        ("cruzamento de URLs", f"{aj_ev} páginas de eventos e {aj_mapa} do CSV de URLs com grafia diferente foram cruzadas; "
                               f"{len(sem_par_ev)} páginas de eventos não existem no desempenho geral."),
        ("conferência", f"Cliques somados dos departamentos {fmt_num(soma_dep)} e das páginas do blog {fmt_num(soma_blog)}."),
        ("maior tráfego", " ".join(resumo_topo(achados, t, lado) for lado, t in (("site", prio), ("blog", blog)))),
        ("CSV de URLs do blog", f"{arq_mapa.name} ({n_mapa} páginas); páginas do blog sem linha nele: {len(sem_linha_mapa)}."
                                if mapeamento else "Não usado: outliers comparados com todo o blog."),
    ]

    destino = pasta / "resultado" / f"{args.segmento}-{args.mes}"
    criar_registro(destino, ordenar_achados(achados), zeradas, info, args.max)


def criar_registro(destino, achados, zeradas, info, maximo=15):
    """Cria o registro de aprofundamento (a planilha do analista) e o resumo, e nada mais.
    Nunca sobrescreve um registro que já existe: o analista pode já ter preenchido."""
    import relatorio  # mesma pasta; só biblioteca padrão
    destino.mkdir(parents=True, exist_ok=True)
    c = relatorio.caminhos(destino)
    if c["registro"].exists():
        print(f"O registro {c['registro'].name} já existe e foi mantido (não é sobrescrito). "
              "Se os dados do mês mudaram, apague-o de propósito para criar outro.")
        return
    relatorio.criar_registro(destino, achados, zeradas, info, maximo)


if __name__ == "__main__":
    for fluxo in (sys.stdout, sys.stderr):  # console do Windows (cp1252) não pode derrubar o script por causa de um caractere
        if hasattr(fluxo, "reconfigure"):
            fluxo.reconfigure(errors="replace")
    interativo = len(sys.argv) == 1
    codigo = 0
    try:
        main(perguntar_argumentos() if interativo else None)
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
