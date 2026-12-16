import streamlit as st
import pandas as pd
import numpy as np
import re
import io
import os
import json
from datetime import datetime
from pathlib import Path
import subprocess

st.set_page_config(
    page_title="Gerador de Relatórios de SEO",
    page_icon="📈",
    layout="wide"
)

# Pastas de persistência local
PASTA_CONFIGS = Path("./config_clientes")
PASTA_CONFIGS.mkdir(exist_ok=True)
PASTA_RESULTADOS = Path("./resultado")
PASTA_RESULTADOS.mkdir(exist_ok=True)

# Listas universais
OPCOES_CAUSAS = ["-- Selecione a causa --", "posição", "CTR", "demanda", "sazonalidade", "campanha de mídia / produto", 
                 "mudança na página", "mudança na SERP", "tracking", "concorrência", "intenção de busca", "sem explicação"]
OPCOES_CERTEZAS = ["-- Selecione a certeza --", "comprovada", "hipótese", "sem explicação"]
OPCOES_MARCAS = ["-- Selecione --", "marca", "não-marca", "misto"]
OPCOES_RESPONSAVEIS = ["-- Selecione o responsável --", "SEO", "conteúdo", "produto", "desenvolvimento"]
OPCOES_PESOS = ["-- Selecione o peso --", "alto", "médio", "baixo"]
DECISOES = ["investigar", "lista curta", "fora da triagem"]

PROIBIDAS = [r"form submit", r"\btop \d+", r"\bprova\b", r"\bcomprova\b", r"\bconfirma\b", 
             r"\bgarante\b", r"é causado por", r"foi por causa de", r"despencou", r"explodiu", r"tsunami", r"sangria"]

COLUNAS_REGISTRO = [
    "id", "lado", "tipo", "entidade", "métrica", "valor atual", "valor de referência", "variação",
    "contribuição ao delta", "severidade", "páginas de referência", "comportamento do grupo (GA4)",
    "em comum pelo script (URL e mapeamento)", "outros sinais da mesma URL", "também aparece em",
    "causa provável a checar", "ação sugerida", "decisão", "peso_texto", "n1_consultas", "marca_ou_nao_marca",
    "n2_mercado", "n3_time_nu", "n4_tecnica", "comunidade", "causa_principal", "explicação", "segunda_causa",
    "o_que_separaria", "certeza", "fonte", "significa", "ação", "responsável", "métrica_do_mês_seguinte", "origem_dos_numeros"
]

def checar_termos_proibidos(texto):
    if not texto: return []
    encontrados = []
    for p in PROIBIDAS:
        if re.search(p, str(texto), re.IGNORECASE):
            encontrados.append(p.replace(r"\b", "").replace(r"\d+", "N"))
    return encontrados

def limpar_url(u):
    if not isinstance(u, str): return "/"
    u = u.strip()
    u = re.sub(r"^[a-zA-Z]+://[^/]+", "", u)
    u = u.split("?")[0].split("#")[0].strip()
    if not u.startswith("/"): u = "/" + u
    if len(u) > 1 and u.endswith("/"): u = u[:-1]
    return u.lower()

def extrair_slug(url):
    if not url or url == "/": return "/"
    partes = [p for p in url.strip("/").split("/") if p]
    if not partes: return url
    return "/" + partes[-1]

def categorizar_url(url, regras):
    url_lower = url.lower()
    for r in regras:
        termo = r.get("termo", "").strip().lower()
        cat = r.get("categoria", "").strip()
        if termo and termo in url_lower:
            return cat
    return "Geral / Outros"

def ler_csv_flexivel(arquivo):
    conteudo = arquivo.getvalue()
    texto = None
    for enc in ["utf-8-sig", "utf-8", "latin1", "cp1252"]:
        try:
            texto = conteudo.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if texto is None:
        texto = conteudo.decode("latin1", errors="replace")
    
    linhas = [l for l in texto.splitlines() if l.strip() and not l.strip().startswith("#")]
    amostra = "\n".join(linhas[:10])
    sep = ";" if amostra.count(";") > amostra.count(",") else ","
    
    idx_header = 0
    for i, l in enumerate(linhas[:15]):
        l_lower = l.lower()
        if any(c in l_lower for c in ["página", "pagina", "page", "caminho", "top pages"]):
            idx_header = i
            break
            
    df = pd.read_csv(io.StringIO("\n".join(linhas[idx_header:])), sep=sep)
    return df

def extrair_numero(val):
    if pd.isna(val): return 0.0
    if isinstance(val, (int, float)): return float(val)
    s = str(val).strip().replace(" ", "").replace("−", "-").replace("%", "").replace("R$", "")
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."): s = s.replace(".", "").replace(",", ".")
        else: s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return float(s)
    except:
        return 0.0

def processar_gsc_ga4_direto(df_gsc, df_ga4, cliente, mes_ano, regras_agrupamento):
    cols_gsc = {c.lower(): c for c in df_gsc.columns}
    col_url_gsc = next((cols_gsc[c] for c in cols_gsc if any(x in c for x in ["página", "pagina", "page", "top pages"])), df_gsc.columns[0])
    
    cols_cliques = [cols_gsc[c] for c in cols_gsc if "clique" in c or "click" in c]
    cols_impr = [cols_gsc[c] for c in cols_gsc if "impr" in c]
    cols_pos = [cols_gsc[c] for c in cols_gsc if "posi" in c or "position" in c]

    gsc_clean = pd.DataFrame()
    gsc_clean["url"] = df_gsc[col_url_gsc].apply(limpar_url)
    
    gsc_clean["cliques_atual"] = df_gsc[cols_cliques[0]].apply(extrair_numero) if len(cols_cliques) > 0 else 0
    gsc_clean["cliques_ant"] = df_gsc[cols_cliques[1]].apply(extrair_numero) if len(cols_cliques) > 1 else gsc_clean["cliques_atual"]
    
    gsc_clean["impr_atual"] = df_gsc[cols_impr[0]].apply(extrair_numero) if len(cols_impr) > 0 else 0
    gsc_clean["impr_ant"] = df_gsc[cols_impr[1]].apply(extrair_numero) if len(cols_impr) > 1 else gsc_clean["impr_atual"]

    gsc_clean["pos_atual"] = df_gsc[cols_pos[0]].apply(extrair_numero) if len(cols_pos) > 0 else 0
    gsc_clean["pos_ant"] = df_gsc[cols_pos[1]].apply(extrair_numero) if len(cols_pos) > 1 else gsc_clean["pos_atual"]

    gsc_clean = gsc_clean.groupby("url").agg({
        "cliques_atual": "sum", "cliques_ant": "sum",
        "impr_atual": "sum", "impr_ant": "sum",
        "pos_atual": "mean", "pos_ant": "mean"
    }).reset_index()

    cols_ga4 = {c.lower(): c for c in df_ga4.columns}
    col_url_ga4 = next((cols_ga4[c] for c in cols_ga4 if any(x in c for x in ["caminho", "page", "página", "tela"])), df_ga4.columns[0])
    cols_sess = [cols_ga4[c] for c in cols_ga4 if "sess" in c]

    ga4_clean = pd.DataFrame()
    ga4_clean["url"] = df_ga4[col_url_ga4].apply(limpar_url)
    ga4_clean["sessoes_atual"] = df_ga4[cols_sess[0]].apply(extrair_numero) if len(cols_sess) > 0 else 0
    ga4_clean["sessoes_ant"] = df_ga4[cols_sess[1]].apply(extrair_numero) if len(cols_sess) > 1 else ga4_clean["sessoes_atual"]

    ga4_clean = ga4_clean.groupby("url").agg({"sessoes_atual": "sum", "sessoes_ant": "sum"}).reset_index()

    df_merged = pd.merge(gsc_clean, ga4_clean, on="url", how="left").fillna(0)

    achados = []
    delta_total_cliques = abs(df_merged["cliques_atual"] - df_merged["cliques_ant"]).sum() or 1.0

    for _, r in df_merged.iterrows():
        url = r["url"]
        if url in ["/", ""]: continue
        
        ca, cant = r["cliques_atual"], r["cliques_ant"]
        ia, iant = r["impr_atual"], r["impr_ant"]
        pa, pant = r["pos_atual"], r["pos_ant"]

        var_cli = ((ca - cant) / cant) if cant > 0 else (1.0 if ca > 0 else 0.0)
        var_imp = ((ia - iant) / iant) if iant > 0 else 0.0
        delta_cli = ca - cant
        contrib = abs(delta_cli) / delta_total_cliques

        categoria_detectada = categorizar_url(url, regras_agrupamento)

        # 1. Página Zerada
        if cant >= 30 and ca == 0:
            achados.append({
                "lado": categoria_detectada, "tipo": "🚨 Página Zerada", "entidade": url,
                "métrica": f"zerou no mês; {int(ia)} impressões", "valor atual": "0",
                "valor de referência": f"{int(cant)}", "variação": "-100,0%",
                "contribuição ao delta": f"{contrib*100:.1f}%", "severidade": "alta",
                "decisão": "investigar", "peso_texto": ""
            })
            continue

        # 2. Perda de Posição
        if (pa - pant) >= 1.0 and cant >= 30:
            achados.append({
                "lado": categoria_detectada, "tipo": "📉 Perda de Posição", "entidade": url,
                "métrica": f"posição média GSC (piorou {abs(pa-pant):.1f} posições)", 
                "valor atual": f"{pa:.1f}", "valor de referência": f"{pant:.1f}", 
                "variação": f"piorou {abs(pa-pant):.1f}",
                "contribuição ao delta": f"{contrib*100:.1f}%", "severidade": "alta" if contrib >= 0.03 else "média",
                "decisão": "investigar", "peso_texto": ""
            })

        # 3. Queda de CTR
        elif ca < cant and abs(pa - pant) <= 0.6 and (var_imp - var_cli) >= 0.15 and ia >= 500:
            ctr_a = ca / ia if ia > 0 else 0
            ctr_ant = cant / iant if iant > 0 else 0
            achados.append({
                "lado": categoria_detectada, "tipo": "👁️ Queda de CTR (Snippets/SERP)", "entidade": url,
                "métrica": f"CTR GSC; impressões {var_imp*100:+.1f}%, cliques {var_cli*100:+.1f}%, posição estável",
                "valor atual": f"{ctr_a*100:.2f}%", "valor de referência": f"{ctr_ant*100:.2f}%",
                "variação": f"{(ctr_a/ctr_ant - 1)*100:+.1f}%" if ctr_ant > 0 else "0%",
                "contribuição ao delta": f"{contrib*100:.1f}%", "severidade": "alta" if contrib >= 0.03 else "média",
                "decisão": "investigar", "peso_texto": ""
            })

        # 4. Queda de Demanda
        elif ca < cant and abs(pa - pant) <= 0.6 and var_imp <= -0.20 and cant >= 50:
            achados.append({
                "lado": categoria_detectada, "tipo": "❄️ Queda de Demanda (Sazonalidade)", "entidade": url,
                "métrica": f"impressões GSC ({var_imp*100:+.1f}%), posição estável",
                "valor atual": f"{int(ca)}", "valor de referência": f"{int(cant)}",
                "variação": f"{var_cli*100:+.1f}%",
                "contribuição ao delta": f"{contrib*100:.1f}%", "severidade": "média",
                "decisão": "investigar", "peso_texto": ""
            })

        # 5. Crescimento em Destaque
        elif var_cli >= 0.25 and delta_cli >= 50:
            achados.append({
                "lado": categoria_detectada, "tipo": "🚀 Crescimento em Destaque", "entidade": url,
                "métrica": "cliques GSC", "valor atual": f"{int(ca)}",
                "valor de referência": f"{int(cant)}", "variação": f"{var_cli*100:+.1f}%",
                "contribuição ao delta": f"{contrib*100:.1f}%", "severidade": "destaque",
                "decisão": "investigar", "peso_texto": ""
            })

        # 6. Queda Atípica de Cliques
        elif var_cli <= -0.25 and abs(delta_cli) >= 50:
            achados.append({
                "lado": categoria_detectada, "tipo": "⚠️ Queda Atípica de Cliques", "entidade": url,
                "métrica": "cliques GSC", "valor atual": f"{int(ca)}",
                "valor de referência": f"{int(cant)}", "variação": f"{var_cli*100:+.1f}%",
                "contribuição ao delta": f"{contrib*100:.1f}%", "severidade": "alta" if contrib >= 0.03 else "média",
                "decisão": "investigar", "peso_texto": ""
            })

    df_final = pd.DataFrame(achados)
    if df_final.empty:
        st.warning("Nenhuma anomalia grave encontrada com os filtros estatísticos padrão.")
        df_final = pd.DataFrame(columns=COLUNAS_REGISTRO)
    else:
        df_final = df_final.sort_values(by="severidade", ascending=False)
        ids = [f"{i+1:02d}" for i in range(len(df_final))]
        df_final["id"] = ids
        
        for c in COLUNAS_REGISTRO:
            if c not in df_final.columns:
                df_final[c] = ""
        df_final = df_final[COLUNAS_REGISTRO]

    return df_final

def auditar_analises_agrupada(df):
    pendencias_agrupadas = {
        "Falta Causa Principal": [],
        "Falta Grau de Certeza": [],
        "Hipótese Incompleta (falta 2ª causa ou separador)": [],
        "Comprovada Incompleta (falta citar a fonte)": [],
        "Falta Explicação do Porquê": [],
        "Explicação Excedeu 40 Palavras": [],
        "Uso de Termos Proibidos": [],
        "Falta Ação Prática": [],
        "Falta Responsável Definido": []
    }
    
    itens_investigar = df[df["decisão"] == "investigar"]
    total_bloqueios = 0

    if itens_investigar.empty:
        return {"Nenhum Item": ["Nenhum item marcado como 'investigar'"]}, 1

    for _, r in itens_investigar.iterrows():
        rotulo_item = f"`{extrair_slug(r['entidade'])}`"

        causa = str(r["causa_principal"]).strip()
        certeza = str(r["certeza"]).strip()

        if not causa or causa.startswith("--"):
            pendencias_agrupadas["Falta Causa Principal"].append(rotulo_item)
            total_bloqueios += 1
        if not certeza or certeza.startswith("--"):
            pendencias_agrupadas["Falta Grau de Certeza"].append(rotulo_item)
            total_bloqueios += 1
        elif certeza == "hipótese":
            if not str(r["segunda_causa"]).strip() or str(r["segunda_causa"]).startswith("--") or not str(r["o_que_separaria"]).strip():
                pendencias_agrupadas["Hipótese Incompleta (falta 2ª causa ou separador)"].append(rotulo_item)
                total_bloqueios += 1
        elif certeza == "comprovada":
            if not str(r["fonte"]).strip():
                pendencias_agrupadas["Comprovada Incompleta (falta citar a fonte)"].append(rotulo_item)
                total_bloqueios += 1

        expl = str(r["explicação"]).strip()
        if not expl:
            pendencias_agrupadas["Falta Explicação do Porquê"].append(rotulo_item)
            total_bloqueios += 1
        else:
            palavras = len(expl.split())
            if palavras > 40:
                pendencias_agrupadas["Explicação Excedeu 40 Palavras"].append(f"{rotulo_item} ({palavras} palavras)")
                total_bloqueios += 1

        termos_achados = checar_termos_proibidos(expl)
        if termos_achados:
            pendencias_agrupadas["Uso de Termos Proibidos"].append(f"{rotulo_item} [termo: {', '.join(termos_achados)}]")
            total_bloqueios += 1

        acao = str(r["ação"]).strip()
        resp = str(r["responsável"]).strip()
        if not acao:
            pendencias_agrupadas["Falta Ação Prática"].append(rotulo_item)
            total_bloqueios += 1
        if not resp or resp.startswith("--"):
            pendencias_agrupadas["Falta Responsável Definido"].append(rotulo_item)
            total_bloqueios += 1

    resultado_final = {k: v for k, v in pendencias_agrupadas.items() if v}
    return resultado_final, total_bloqueios

# Inicialização de Estado Persistente
if "dados_carregados" not in st.session_state:
    st.session_state.dados_carregados = False
if "df_registro" not in st.session_state:
    st.session_state.df_registro = None
if "pasta_resultado" not in st.session_state:
    st.session_state.pasta_resultado = Path("./resultado/temp")
if "status_aprovacao" not in st.session_state:
    st.session_state.status_aprovacao = "Pendente"
if "parecer_coordenacao" not in st.session_state:
    st.session_state.parecer_coordenacao = ""
if "nome_coordenadora" not in st.session_state:
    st.session_state.nome_coordenadora = ""
if "cliente_ativo" not in st.session_state:
    st.session_state.cliente_ativo = "cliente-a"
if "mes_ativo" not in st.session_state:
    st.session_state.mes_ativo = "2026-10"
if "regras_df" not in st.session_state:
    st.session_state.regras_df = pd.DataFrame(columns=["termo", "categoria"])

# --- BARRA LATERAL ---
with st.sidebar:
    st.title("📈 SEO Reporting Tool")
    st.markdown("Automação de relatórios mensais multi-cliente")
    st.divider()
    
    cliente = st.text_input("Identificador do Cliente", value=st.session_state.cliente_ativo, key="input_cliente").lower().strip()
    mes_ano = st.text_input("Mês de Referência (AAAA-MM)", value=st.session_state.mes_ativo, key="input_mes").strip()
    st.session_state.cliente_ativo = cliente
    st.session_state.mes_ativo = mes_ano

    st.divider()
    
    # 📂 HISTÓRICO DE PROJETOS SALVOS (RASCUNHOS)
    st.markdown("### 📂 Projetos Salvos")
    projetos_salvos = [p.name for p in PASTA_RESULTADOS.glob("*") if p.is_dir() and (p / f"registro_{p.name}.csv").exists()]
    
    if projetos_salvos:
        projeto_selecionado = st.selectbox("Continuar análise anterior:", ["-- Selecione --"] + projetos_salvos)
        if st.button("Abrir Projeto", use_container_width=True):
            if projeto_selecionado != "-- Selecione --":
                pasta_proj = PASTA_RESULTADOS / projeto_selecionado
                csv_path = pasta_proj / f"registro_{projeto_selecionado}.csv"
                
                # 1. Carrega DataFrame principal de investigações
                st.session_state.df_registro = pd.read_csv(csv_path, dtype=str).fillna("")
                st.session_state.pasta_resultado = pasta_proj
                st.session_state.dados_carregados = True

                # 2. Carrega Metadados (Cliente e Mês)
                meta_file = pasta_proj / "meta.json"
                if meta_file.exists():
                    with open(meta_file, "r", encoding="utf-8") as f:
                        meta = json.load(f)
                        st.session_state.cliente_ativo = meta.get("cliente", cliente)
                        st.session_state.mes_ativo = meta.get("mes_ano", mes_ano)

                # 3. Carrega Regras de Agrupamento usadas neste projeto
                regras_file = pasta_proj / "regras.json"
                if regras_file.exists():
                    with open(regras_file, "r", encoding="utf-8") as f:
                        st.session_state.regras_df = pd.DataFrame(json.load(f))
                
                # 4. Carrega Status da Coordenação
                aprov_file = pasta_proj / "aprovacao.json"
                if aprov_file.exists():
                    with open(aprov_file, "r", encoding="utf-8") as f:
                        dados_aprov = json.load(f)
                        st.session_state.status_aprovacao = dados_aprov.get("status", "Pendente")
                        st.session_state.parecer_coordenacao = dados_aprov.get("parecer", "")
                        st.session_state.nome_coordenadora = dados_aprov.get("coordenadora", "")
                
                st.success(f"Projeto '{projeto_selecionado}' carregado com todas as configurações!")
                st.rerun()
    else:
        st.caption("Nenhum projeto salvo ainda.")

    st.divider()
    if st.session_state.dados_carregados:
        cor_status = "🟢" if st.session_state.status_aprovacao == "Aprovado" else "🟡"
        st.markdown(f"**Status da Coordenação:** {cor_status} {st.session_state.status_aprovacao}")
    else:
        st.info("Status: Aguardando carga")

# --- ABAS PRINCIPAIS ---
aba_upload, aba_investigacao, aba_resumo, aba_coordenacao, aba_exportar = st.tabs([
    "1. 📥 Carga de Dados & Regras", 
    "2. 🔍 Triagem & Investigação", 
    "3. 📝 Resumo Executivo", 
    "4. 🛡️ Validação da Coordenação",
    "5. 🚀 Exportação & Relatório"
])

# ==============================================================================
# ABA 1: UPLOAD DE DADOS & REGRAS
# ==============================================================================
with aba_upload:
    st.header("1. Configurar Agrupamentos de URLs (Tabela de Categorias)")
    st.markdown("Cadastre as categorias clicando no **`+`** na tabela. Ex: `blog` $\\rightarrow$ `Blog` | `lubrificantes` $\\rightarrow$ `Lubrificantes`.")
    
    # Se a tabela ainda estiver vazia, tenta buscar a do cliente
    caminho_regras_cliente = PASTA_CONFIGS / f"regras_{cliente}.json"
    if st.session_state.regras_df.empty and caminho_regras_cliente.exists():
        with open(caminho_regras_cliente, "r", encoding="utf-8") as f:
            st.session_state.regras_df = pd.DataFrame(json.load(f))

    df_regras_editavel = st.data_editor(
        st.session_state.regras_df,
        num_rows="dynamic",
        use_container_width=True,
        key="editor_regras_tabela",
        column_config={
            "termo": st.column_config.TextColumn("Trecho na URL (Ex: blog, produtos, postos)", required=True),
            "categoria": st.column_config.TextColumn("Nome da Categoria (Ex: Blog, Postos)", required=True)
        }
    )
    
    col_reg1, col_reg2 = st.columns([1, 2])
    with col_reg1:
        if st.button("💾 Salvar Regras deste Cliente", use_container_width=True):
            regras_lista = []
            for _, r in df_regras_editavel.iterrows():
                t = str(r.get("termo", "")).strip().lower()
                c = str(r.get("categoria", "")).strip()
                if t and c and t != "none" and c != "none":
                    regras_lista.append({"termo": t, "categoria": c})
            
            with open(caminho_regras_cliente, "w", encoding="utf-8") as f:
                json.dump(regras_lista, f, ensure_ascii=False, indent=2)
            st.session_state.regras_df = pd.DataFrame(regras_lista)
            st.success(f"Regras de '{cliente}' salvas com sucesso!")

    st.divider()
    st.header("2. Upload dos Arquivos")
    arquivos = st.file_uploader("Arraste seus CSVs aqui (Search Console e GA4)", type=["csv"], accept_multiple_files=True)

    if st.button("🚀 Processar Análise Estatística", type="primary"):
        if not arquivos or len(arquivos) < 2:
            st.error("Por favor, suba pelo menos os 2 arquivos: Search Console (Páginas) e GA4 (Páginas e Telas).")
        else:
            with st.spinner("Processando dados e agrupando páginas pelas suas regras..."):
                pasta_res = PASTA_RESULTADOS / f"{cliente}-{mes_ano}"
                pasta_res.mkdir(parents=True, exist_ok=True)
                st.session_state.pasta_resultado = pasta_res

                regras_ativas = []
                for _, row in df_regras_editavel.iterrows():
                    t = str(row.get("termo", "")).strip().lower()
                    c = str(row.get("categoria", "")).strip()
                    if t and c and t != "none" and c != "none":
                        regras_ativas.append({"termo": t, "categoria": c})

                # Salva as regras e metadados dentro da pasta deste projeto
                with open(pasta_res / "regras.json", "w", encoding="utf-8") as f:
                    json.dump(regras_ativas, f, ensure_ascii=False, indent=2)
                with open(pasta_res / "meta.json", "w", encoding="utf-8") as f:
                    json.dump({"cliente": cliente, "mes_ano": mes_ano}, f, ensure_ascii=False, indent=2)
                
                # Também atualiza as regras gerais do cliente
                with open(caminho_regras_cliente, "w", encoding="utf-8") as f:
                    json.dump(regras_ativas, f, ensure_ascii=False, indent=2)

                nomes_arquivos = [a.name.lower() for a in arquivos]
                eh_modo_legado = any("priorit" in n for n in nomes_arquivos) and any("desempenho" in n for n in nomes_arquivos)

                if eh_modo_legado:
                    pasta_temp = Path(f"./dados_upload/{cliente}-{mes_ano}")
                    pasta_temp.mkdir(parents=True, exist_ok=True)
                    for arq in arquivos:
                        with open(pasta_temp / arq.name, "wb") as f:
                            f.write(arq.getbuffer())

                    cmd = ["python", "analisar.py", str(pasta_temp), cliente, mes_ano]
                    resultado = subprocess.run(cmd, capture_output=True, text=True)
                    csv_registro = pasta_temp / "resultado" / f"{cliente}-{mes_ano}" / f"registro_{cliente}-{mes_ano}.csv"

                    if csv_registro.exists():
                        st.session_state.df_registro = pd.read_csv(csv_registro, dtype=str).fillna("")
                        st.session_state.dados_carregados = True
                        st.success("Análises calculadas com sucesso pelo analisar.py!")
                    else:
                        st.error("Erro ao rodar analisar.py:")
                        st.code(resultado.stderr or resultado.stdout)
                else:
                    arq_ga4, arq_gsc = None, None
                    for a in arquivos:
                        nome = a.name.lower()
                        if "tela" in nome or "screen" in nome:
                            arq_ga4 = a
                        elif "página" in nome or "pagina" in nome or "page" in nome:
                            arq_gsc = a

                    if not arq_gsc or not arq_ga4:
                        arq_gsc, arq_ga4 = arquivos[0], arquivos[1]

                    df_gsc = ler_csv_flexivel(arq_gsc)
                    df_ga4 = ler_csv_flexivel(arq_ga4)

                    df_final = processar_gsc_ga4_direto(df_gsc, df_ga4, cliente, mes_ano, regras_ativas)
                    st.session_state.df_registro = df_final
                    st.session_state.dados_carregados = True
                    st.session_state.status_aprovacao = "Pendente"

                    csv_path = pasta_res / f"registro_{cliente}-{mes_ano}.csv"
                    df_final.to_csv(csv_path, index=False, encoding="utf-8-sig")

                    st.success(f"Sucesso! {len(df_final)} diagnósticos identificados. Vá para a aba 'Triagem & Investigação'.")

# ==============================================================================
# ABA 2: TRIAGEM & INVESTIGAÇÃO
# ==============================================================================
with aba_investigacao:
    if not st.session_state.dados_carregados or st.session_state.df_registro is None:
        st.warning("Carregue os arquivos na Aba 1 ou abra um projeto salvo na barra lateral.")
    else:
        df = st.session_state.df_registro

        col_f1, col_f2, col_f3 = st.columns(3)
        with col_f1:
            categorias_disponiveis = ["Todas"] + sorted([c for c in df["lado"].unique() if c])
            filtro_lado = st.selectbox("Filtrar por Categoria / Segmento", categorias_disponiveis)
        with col_f2:
            filtro_decisao = st.selectbox("Filtrar por Decisão", ["investigar", "Todos", "lista curta", "fora da triagem"])
        with col_f3:
            tipos_disponiveis = ["Todos"] + [t for t in df["tipo"].unique() if t]
            filtro_tipo = st.selectbox("Diagnóstico Identificado", tipos_disponiveis)

        df_filtrado = df.copy()
        if filtro_lado != "Todas":
            df_filtrado = df_filtrado[df_filtrado["lado"] == filtro_lado]
        if filtro_decisao != "Todos":
            df_filtrado = df_filtrado[df_filtrado["decisão"] == filtro_decisao]
        if filtro_tipo != "Todos":
            df_filtrado = df_filtrado[df_filtrado["tipo"] == filtro_tipo]

        st.divider()
        col_lista, col_detalhe = st.columns([1, 1.3])

        with col_lista:
            st.subheader(f"Achados ({len(df_filtrado)})")
            
            # Formato limpo com Slug e Categoria
            opcoes = [f"{r['tipo']} | {extrair_slug(r['entidade'])} ({r['lado']})" for _, r in df_filtrado.iterrows()]
            
            if not opcoes:
                st.info("Nenhum item com esses filtros.")
                item_selecionado = None
            else:
                escolha = st.radio("Selecione para investigar:", opcoes, label_visibility="collapsed")
                idx_selecionado = opcoes.index(escolha)
                item_selecionado = df_filtrado.iloc[idx_selecionado]

        with col_detalhe:
            if item_selecionado is not None:
                slug_atual = extrair_slug(item_selecionado["entidade"])
                st.subheader(f"Investigação: {slug_atual}")

                st.caption("📋 **URL Completa (clique no ícone à direita para copiar):**")
                st.code(item_selecionado["entidade"], language="text")

                with st.expander("📊 Diagnóstico Automático e Métricas", expanded=True):
                    st.markdown(f"**Categoria:** `{item_selecionado['lado']}` | **Diagnóstico:** `{item_selecionado['tipo']}`")
                    m1, m2, m3 = st.columns(3)
                    m1.metric("Valor Atual", item_selecionado["valor atual"])
                    m2.metric("Valor Anterior", item_selecionado["valor de referência"], delta=item_selecionado["variação"])
                    m3.metric("Contribuição ao Delta", item_selecionado["contribuição ao delta"])
                    st.caption(f"**Métrica avaliada:** {item_selecionado['métrica']}")

                st.markdown("#### Validação Humana do Analista (Em Branco)")
                real_idx = df[df["entidade"] == item_selecionado["entidade"]].index[0]

                def idx_ou_zero(lista, valor):
                    return lista.index(valor) if valor in lista else 0

                c_dec, c_peso = st.columns(2)
                with c_dec:
                    val_dec = item_selecionado["decisão"] or "investigar"
                    nova_decisao = st.selectbox("Decisão", DECISOES, index=DECISOES.index(val_dec) if val_dec in DECISOES else 0, key=f"dec_{real_idx}")
                with c_peso:
                    nova_peso = st.selectbox("Peso no Relatório", OPCOES_PESOS, index=idx_ou_zero(OPCOES_PESOS, item_selecionado["peso_texto"]), key=f"peso_{real_idx}")

                c_causa, c_certeza = st.columns(2)
                with c_causa:
                    nova_causa = st.selectbox("Causa Real Confirmada", OPCOES_CAUSAS, index=idx_ou_zero(OPCOES_CAUSAS, item_selecionado["causa_principal"]), key=f"causa_{real_idx}")
                with c_certeza:
                    nova_certeza = st.selectbox("Grau de Certeza", OPCOES_CERTEZAS, index=idx_ou_zero(OPCOES_CERTEZAS, item_selecionado["certeza"]), key=f"cert_{real_idx}")

                nova_segunda_causa = item_selecionado["segunda_causa"]
                novo_o_que_separaria = item_selecionado["o_que_separaria"]
                nova_fonte = item_selecionado["fonte"]

                if nova_certeza == "hipótese":
                    c_s1, c_s2 = st.columns(2)
                    with c_s1:
                        nova_segunda_causa = st.selectbox("Segunda Causa Provável", OPCOES_CAUSAS, index=idx_ou_zero(OPCOES_CAUSAS, item_selecionado["segunda_causa"]), key=f"seg_{real_idx}")
                    with c_s2:
                        novo_o_que_separaria = st.text_input("O que separaria as duas causas?", value=item_selecionado["o_que_separaria"], key=f"sep_{real_idx}", placeholder="Ex: Comparação de volume no Google Trends")
                elif nova_certeza == "comprovada":
                    nova_fonte = st.text_input("Fonte da Confirmação (Obrigatória)", value=item_selecionado["fonte"], key=f"fonte_{real_idx}", placeholder="Ex: Confirmação do cliente / time de mídia (12/10)")

                st.markdown("**Explicação (Máx. 40 palavras):**")
                nova_explicacao = st.text_area("Frase curta explicando o motivo real", value=item_selecionado["explicação"], key=f"exp_{real_idx}", height=80, label_visibility="collapsed", placeholder="Digite a explicação da causa aqui...")
                
                num_palavras = len(nova_explicacao.strip().split()) if nova_explicacao.strip() else 0
                termos_encontrados = checar_termos_proibidos(nova_explicacao)

                col_c1, col_c2 = st.columns([1, 2])
                with col_c1:
                    if num_palavras > 40:
                        st.error(f"⚠️ {num_palavras}/40 palavras!")
                    else:
                        st.caption(f"📝 {num_palavras}/40 palavras")
                with col_c2:
                    if termos_encontrados:
                        st.error(f"🚫 Termo Proibido: {', '.join(termos_encontrados)}")

                nova_consulta = st.text_input("N1: Consultas no GSC (quais termos concentraram a variação)", value=item_selecionado["n1_consultas"], key=f"n1_{real_idx}", placeholder="Ex: 3 consultas somam 80% da queda")
                nova_marca = st.selectbox("Tipo de Consulta", OPCOES_MARCAS, index=idx_ou_zero(OPCOES_MARCAS, item_selecionado["marca_ou_nao_marca"]), key=f"marca_{real_idx}")
                
                c_a1, c_a2, c_a3 = st.columns(3)
                with c_a1:
                    nova_acao = st.text_input("Ação Prática (comece com verbo)", value=item_selecionado["ação"], key=f"acao_{real_idx}", placeholder="Ex: revisa title e description")
                with c_a2:
                    novo_resp = st.selectbox("Responsável", OPCOES_RESPONSAVEIS, index=idx_ou_zero(OPCOES_RESPONSAVEIS, item_selecionado["responsável"]), key=f"resp_{real_idx}")
                with c_a3:
                    nova_metrica_prox = st.text_input("Métrica Mês Seguinte", value=item_selecionado["métrica_do_mês_seguinte"], key=f"metr_{real_idx}", placeholder="Ex: CTR da página")

                if st.button("💾 Salvar Linha & Progresso", type="primary", use_container_width=True):
                    df.at[real_idx, "decisão"] = nova_decisao
                    df.at[real_idx, "peso_texto"] = "" if nova_peso.startswith("--") else nova_peso
                    df.at[real_idx, "causa_principal"] = "" if nova_causa.startswith("--") else nova_causa
                    df.at[real_idx, "certeza"] = "" if nova_certeza.startswith("--") else nova_certeza
                    df.at[real_idx, "segunda_causa"] = "" if str(nova_segunda_causa).startswith("--") else nova_segunda_causa
                    df.at[real_idx, "o_que_separaria"] = novo_o_que_separaria
                    df.at[real_idx, "fonte"] = nova_fonte
                    df.at[real_idx, "explicação"] = nova_explicacao
                    df.at[real_idx, "n1_consultas"] = nova_consulta
                    df.at[real_idx, "marca_ou_nao_marca"] = "" if nova_marca.startswith("--") else nova_marca
                    df.at[real_idx, "ação"] = nova_acao
                    df.at[real_idx, "responsável"] = "" if novo_resp.startswith("--") else novo_resp
                    df.at[real_idx, "métrica_do_mês_seguinte"] = nova_metrica_prox

                    st.session_state.df_registro = df
                    pasta_res = st.session_state.pasta_resultado
                    csv_path = pasta_res / f"registro_{pasta_res.name}.csv"
                    df.to_csv(csv_path, index=False, encoding="utf-8-sig")
                    st.success(f"Alterações de {slug_atual} salvas com sucesso!")

# ==============================================================================
# ABA 3: RESUMO EXECUTIVO
# ==============================================================================
with aba_resumo:
    st.header("Campos do Resumo Executivo")
    st.markdown("Preencha a narrativa geral do mês que abre o relatório:")
    
    # Tenta restaurar valores do resumo salvos se existirem
    resumo_salvo = {}
    if st.session_state.dados_carregados:
        arq_resumo = st.session_state.pasta_resultado / f"resumo_{st.session_state.pasta_resultado.name}.csv"
        if arq_resumo.exists():
            df_res_lido = pd.read_csv(arq_resumo)
            resumo_salvo = dict(zip(df_res_lido["campo"], df_res_lido["valor"].fillna("")))

    col_r1, col_r2 = st.columns(2)
    with col_r1:
        headline = st.text_input("Headline (O número principal do mês)", value=resumo_salvo.get("headline", ""), placeholder="Cliques caíram 8,4%, puxados por produtos.")
        quem_puxou = st.text_area("Quem Puxou", value=resumo_salvo.get("quem_puxou", ""), placeholder="A área de produtos explica a maior parte da queda: -11.500 cliques...")
        blog_mudou = st.text_area("Segmento Principal: O que mudou", value=resumo_salvo.get("blog_mudou", ""), placeholder="Os cliques caíram 11,5%...")
        blog_porque = st.text_area("Segmento Principal: Por quê", value=resumo_salvo.get("blog_porque", ""), placeholder="A demanda do tema caiu no Google Trends...")
        blog_decisao = st.text_input("Segmento Principal: Ação", value=resumo_salvo.get("blog_decisao", ""), placeholder="conteúdo atualiza os posts sazonais.")
    
    with col_r2:
        st.caption("Outros Segmentos / Páginas Institucionais")
        site_mudou = st.text_area("Demais áreas: O que mudou", value=resumo_salvo.get("site_mudou", ""), placeholder="Cliques subiram 2%...")
        site_porque = st.text_area("Demais áreas: Por quê", value=resumo_salvo.get("site_porque", ""), placeholder="Melhora de posicionamento nos produtos...")
        site_decisao = st.text_input("Demais áreas: Ação", value=resumo_salvo.get("site_decisao", ""), placeholder="produto otimiza a landing page.")
        dentro_blog = st.text_input("Dentro do esperado (Área 1)", value=resumo_salvo.get("dentro_esperado_blog", ""), placeholder="Demais categorias variaram dentro de ±5%.")
        dentro_site = st.text_input("Dentro do esperado (Área 2)", value=resumo_salvo.get("dentro_esperado_site", ""), placeholder="Demais páginas prioritárias ficaram estáveis.")

# ==============================================================================
# ABA 4: VALIDAÇÃO DA COORDENAÇÃO (AGRUPADA)
# ==============================================================================
with aba_coordenacao:
    st.header("🛡️ Ponto de Controle: Validação da Coordenação")
    st.markdown("Nesta aba a coordenação audita as investigações do analista de forma agrupada e rápida.")

    if not st.session_state.dados_carregados or st.session_state.df_registro is None:
        st.warning("Nenhum dado carregado.")
    else:
        df = st.session_state.df_registro
        pendencias_agrupadas, total_bloqueios = auditar_analises_agrupada(df)

        c_m1, c_m2, c_m3 = st.columns(3)
        c_m1.metric("Itens no Relatório", len(df[df["decisão"] == "investigar"]))
        c_m2.metric("Pendências Totais", total_bloqueios, delta=f"-{total_bloqueios}" if total_bloqueios else "0", delta_color="inverse")
        status_cor = "🟢 Aprovado" if st.session_state.status_aprovacao == "Aprovado" else "🟡 Pendente"
        c_m3.metric("Status da Coordenação", status_cor)

        st.divider()

        st.subheader("1. Diagnóstico das Pendências (Agrupado)")
        if total_bloqueios == 0:
            st.success("✅ **Nenhuma pendência crítica encontrada!** Todas as linhas a investigar estão completas, sem termos proibidos e dentro do limite de palavras.")
        else:
            st.error(f"⚠️ Foram encontradas pendências distribuídas em **{len(pendencias_agrupadas)} categorias**:")
            for motivo, itens in pendencias_agrupadas.items():
                with st.expander(f"❌ **{motivo}** ({len(itens)} páginas afetadas)"):
                    st.markdown(", ".join(itens))

        st.divider()

        st.subheader("2. Resumo Executivo das Páginas Investigadas")
        df_revisao = df[df["decisão"] == "investigar"].copy()
        df_revisao["slug"] = df_revisao["entidade"].apply(extrair_slug)
        tabela_visual = df_revisao[["slug", "lado", "tipo", "causa_principal", "certeza", "explicação", "ação", "responsável"]]
        st.dataframe(tabela_visual, use_container_width=True)

        st.divider()

        st.subheader("3. Parecer e Aprovação da Coordenação")
        col_ap1, col_ap2 = st.columns([1, 1.5])
        
        with col_ap1:
            nome_coord = st.text_input("Nome da Coordenadora / Gerente", value=st.session_state.nome_coordenadora, placeholder="Ex: Juliana Reche")
            decisao_aprovacao = st.radio("Veredito da Coordenação:", ["Pendente", "Aprovado para Apresentação", "Devolver para Ajustes"], index=1 if st.session_state.status_aprovacao == "Aprovado" else 0)

        with col_ap2:
            parecer_texto = st.text_area("Parecer / Apontamentos para o Analista", value=st.session_state.parecer_coordenacao, placeholder="Deixe aqui as orientações ou observações para o analista...")

        if st.button("💾 Gravar Validação da Coordenação", type="primary", use_container_width=True):
            status_final = "Aprovado" if decisao_aprovacao == "Aprovado para Apresentação" else ("Devolvido" if decisao_aprovacao == "Devolver para Ajustes" else "Pendente")
            st.session_state.status_aprovacao = status_final
            st.session_state.parecer_coordenacao = parecer_texto
            st.session_state.nome_coordenadora = nome_coord

            pasta_res = st.session_state.pasta_resultado
            dados_salvar = {
                "status": status_final,
                "coordenadora": nome_coord,
                "data_validacao": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "parecer": parecer_texto
            }
            with open(pasta_res / "aprovacao.json", "w", encoding="utf-8") as f:
                json.dump(dados_salvar, f, ensure_ascii=False, indent=2)

            st.success(f"Validação gravada com sucesso! Status do Projeto: {status_final.upper()}.")

# ==============================================================================
# ABA 5: EXPORTAÇÃO & RELATÓRIO
# ==============================================================================
with aba_exportar:
    st.header("Auditoria Final & Geração do Relatório")
    
    if not st.session_state.dados_carregados or st.session_state.df_registro is None:
        st.warning("Nenhum dado carregado.")
    else:
        pasta_res = st.session_state.pasta_resultado
        csv_path = pasta_res / f"registro_{pasta_res.name}.csv"
        
        if st.session_state.status_aprovacao == "Aprovado":
            st.success(f"🟢 **Relatório Validado e Aprovado por {st.session_state.nome_coordenadora}!** Liberado para geração e envio ao cliente.")
        else:
            st.warning("⚠️ **Aviso de Governança:** Este relatório ainda NÃO foi aprovado pela coordenação na Aba 4.")

        c_exp1, c_exp2 = st.columns(2)
        with c_exp1:
            buffer_excel = io.BytesIO()
            with pd.ExcelWriter(buffer_excel, engine="openpyxl") as writer:
                st.session_state.df_registro.to_excel(writer, index=False)
            st.download_button(
                "📥 Baixar Planilha de Registro (Excel)", 
                data=buffer_excel.getvalue(), 
                file_name=f"registro_{pasta_res.name}.xlsx", 
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                use_container_width=True
            )

        with c_exp2:
            if st.button("🔨 Montar Relatório Final (.md)", type="primary", use_container_width=True):
                resumo_path = pasta_res / f"resumo_{pasta_res.name}.csv"
                pd.DataFrame([
                    {"campo": "headline", "valor": headline},
                    {"campo": "quem_puxou", "valor": quem_puxou},
                    {"campo": "blog_mudou", "valor": blog_mudou},
                    {"campo": "blog_porque", "valor": blog_porque},
                    {"campo": "blog_decisao", "valor": blog_decisao},
                    {"campo": "site_mudou", "valor": site_mudou},
                    {"campo": "site_porque", "valor": site_porque},
                    {"campo": "site_decisao", "valor": site_decisao},
                    {"campo": "dentro_esperado_blog", "valor": dentro_blog},
                    {"campo": "dentro_esperado_site", "valor": dentro_site},
                ]).to_csv(resumo_path, index=False, encoding="utf-8-sig")

                st.session_state.df_registro.to_csv(csv_path, index=False, encoding="utf-8-sig")

                cmd_montar = ["python", "relatorio.py", "montar", str(pasta_res)]
                res_montar = subprocess.run(cmd_montar, capture_output=True, text=True)

                md_path = pasta_res / f"relatorio_{pasta_res.name}.md"
                if md_path.exists():
                    conteudo_md = md_path.read_text(encoding="utf-8")
                    st.success("Relatório gerado com sucesso!")
                    st.download_button(
                        "📄 Baixar Relatório Formatado (.md)", 
                        data=conteudo_md, 
                        file_name=f"relatorio_{pasta_res.name}.md", 
                        mime="text/markdown"
                    )
                    st.markdown("### Pré-visualização do Relatório:")
                    st.markdown(conteudo_md)
                else:
                    st.error("Erro ao montar o relatório:")
                    st.code(res_montar.stderr or res_montar.stdout)