import re
from io import BytesIO
from pathlib import Path
from typing import Dict, List, Tuple

import pandas as pd
import plotly.express as px
import streamlit as st

try:
    import pdfplumber
except ImportError:
    pdfplumber = None

st.set_page_config(
    page_title="Dashboard Prévia ICMS",
    page_icon="📊",
    layout="wide",
)

# =========================
# Paleta e regras visuais
# =========================
COR_CREDOR = "#16A34A"   # Verde - saldo credor
COR_PAGAR = "#DC2626"    # Vermelho - ICMS a pagar
COR_NEUTRO = "#6B7280"   # Cinza - zerado/neutro

COLOR_STATUS = {
    "Saldo credor": COR_CREDOR,
    "ICMS a pagar": COR_PAGAR,
    "Zerado": COR_NEUTRO,
}

COLOR_CREDITO_DEBITO = {
    "Crédito ICMS": COR_CREDOR,
    "Débito ICMS": COR_PAGAR,
}


# =========================
# Utilitários de formatação
# =========================

def br_to_float(value: str) -> float:
    """Converte valores no padrão brasileiro para float.
    Aceita exemplos: 'R$ 1.234,56', '-R$ 1.234,56', 'R$ -', '-'.
    """
    if value is None:
        return 0.0
    s = str(value).strip()
    if not s or s in {"-", "R$ -", "R$-"}:
        return 0.0
    negative = s.startswith("-") or "-R$" in s
    s = s.replace("R$", "").replace("-", "")
    s = re.sub(r"\s+", "", s)
    s = s.replace(".", "").replace(",", ".")
    try:
        n = float(s)
    except ValueError:
        return 0.0
    return -n if negative else n


def money(value: float) -> str:
    s = f"R$ {abs(value):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"-{s}" if value < 0 else s


def pct(value: float) -> str:
    return f"{value:.2%}".replace(".", ",")


def normalize_text(text: str) -> str:
    # Corrige falhas comuns de extração: R$ 1 2.405,51 -> R$ 12.405,51
    text = re.sub(r"(?<=\d)\s+(?=\d{1,3}[\.,])", "", text)
    text = re.sub(r"(?<=R\$\s)(\d)\s+(?=\d)", r"\1", text)
    return text


def extract_text_from_pdf(pdf_source) -> str:
    if pdfplumber is None:
        st.error("Instale o pdfplumber: pip install pdfplumber")
        return ""
    with pdfplumber.open(pdf_source) as pdf:
        return normalize_text("\n".join(page.extract_text() or "" for page in pdf.pages))


def get_pdf_filename(pdf_source) -> str:
    if hasattr(pdf_source, "name"):
        return Path(str(pdf_source.name)).name
    return Path(str(pdf_source)).name


def localizar_pdfs_do_repositorio() -> List[Path]:
    """Localiza automaticamente PDFs salvos junto com o app no GitHub/Streamlit Cloud."""
    pasta_app = Path(__file__).parent
    padroes = ["*.pdf", "*.PDF"]
    arquivos = []
    for padrao in padroes:
        arquivos.extend(pasta_app.glob(padrao))
    return sorted(set(arquivos), key=lambda x: x.name.upper())


def extract_company_name(text: str, filename: str) -> str:
    m = re.search(r"PREVIA ICMS\s*-\s*(.+)", text, re.IGNORECASE)
    if m:
        return m.group(1).strip().upper()
    return filename.replace(".pdf", "").upper()


def get_section(text: str, start: str, end: str) -> str:
    pattern = rf"{re.escape(start)}(.*?){re.escape(end)}"
    m = re.search(pattern, text, re.IGNORECASE | re.DOTALL)
    return m.group(1) if m else ""


def parse_money_tokens(line: str) -> List[float]:
    tokens = re.findall(r"-?R\$\s*-|-?R\$\s*[\d\.\s]+,\d{2}", line)
    return [br_to_float(t) for t in tokens]


def parse_section_table(section_text: str, tipo: str) -> pd.DataFrame:
    rows = []
    for raw_line in section_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.upper().startswith("CFOP") or line.upper().startswith("R$"):
            continue
        if not re.match(r"^(\d{4}|TOTAL)\b", line, flags=re.IGNORECASE):
            continue
        cfop = "TOTAL" if line.upper().startswith("TOTAL") else re.match(r"^(\d{4})", line).group(1)
        vals = parse_money_tokens(line)
        while len(vals) < 3:
            vals.append(0.0)
        rows.append({
            "Tipo": tipo,
            "CFOP": cfop,
            "Valor Contábil": vals[0],
            "BC ICMS": vals[1],
            "ICMS": vals[2],
        })
    return pd.DataFrame(rows)


def first_money_after(label: str, text: str) -> float:
    # Captura o primeiro valor monetário após a palavra. Útil para DÉBITO 5005 R$...
    m = re.search(rf"{label}[^\n]*?(-?R\$\s*-|-?R\$\s*[\d\.\s]+,\d{{2}})", text, re.IGNORECASE)
    return br_to_float(m.group(1)) if m else 0.0


def parse_summary(text: str) -> Dict[str, float]:
    resumo = get_section(text, "RESUMO APURAÇÃO", "") if False else text.split("RESUMO APURAÇÃO", 1)[-1]
    debito = first_money_after(r"D[ÉE]BITO", resumo)
    credito = first_money_after(r"CR[ÉE]DITO", resumo)
    saldo_credor = first_money_after(r"SALDO CREDOR", resumo)
    apuracao = first_money_after(r"APURA[ÇC][ÃA]O FINAL", resumo)
    return {
        "Débito ICMS": debito,
        "Crédito ICMS": credito,
        "Saldo Credor Anterior": saldo_credor,
        "Apuração Final": apuracao,
    }


def parse_pdf(pdf_source) -> Tuple[Dict, pd.DataFrame, pd.DataFrame]:
    text = extract_text_from_pdf(pdf_source)
    filename = get_pdf_filename(pdf_source)
    empresa = extract_company_name(text, filename)

    compra_txt = get_section(text, "RELATÓRIO DE COMPRA", "RELATÓRIO DE VENDA")
    venda_txt = get_section(text, "RELATÓRIO DE VENDA", "RESUMO APURAÇÃO")

    compras = parse_section_table(compra_txt, "Compra")
    vendas = parse_section_table(venda_txt, "Venda")
    summary = parse_summary(text)

    total_compra = compras.loc[compras["CFOP"].eq("TOTAL"), "Valor Contábil"].sum()
    total_venda = vendas.loc[vendas["CFOP"].eq("TOTAL"), "Valor Contábil"].sum()
    credito_compra = compras.loc[compras["CFOP"].eq("TOTAL"), "ICMS"].sum()
    debito_venda = vendas.loc[vendas["CFOP"].eq("TOTAL"), "ICMS"].sum()

    # Prioriza resumo quando existir, pois a apuração pode incluir saldo anterior, crédito outorgado ou ST.
    debito = summary["Débito ICMS"] or debito_venda
    credito = summary["Crédito ICMS"] or credito_compra
    apuracao = summary["Apuração Final"]
    status = "ICMS a pagar" if apuracao > 0 else "Saldo credor" if apuracao < 0 else "Zerado"

    header = {
        "Empresa": empresa,
        "Arquivo": filename,
        "Compras": total_compra,
        "Vendas": total_venda,
        "Crédito ICMS": credito,
        "Débito ICMS": debito,
        "Saldo Credor Anterior": summary["Saldo Credor Anterior"],
        "Apuração Final": apuracao,
        "Status": status,
    }
    compras["Empresa"] = empresa
    vendas["Empresa"] = empresa
    return header, compras, vendas


def make_analysis(df: pd.DataFrame) -> List[str]:
    lines = []

    total_pagar = df.loc[df["Apuração Final"] > 0, "Apuração Final"].sum()
    total_credito = abs(df.loc[df["Apuração Final"] < 0, "Apuração Final"].sum())
    total_vendas = df["Vendas"].sum()
    total_compras = df["Compras"].sum()

    empresas_pagar = df[df["Apuração Final"] > 0].sort_values("Apuração Final", ascending=False)
    empresas_credor = df[df["Apuração Final"] < 0].copy()
    empresas_credor["Saldo Credor Disponível"] = empresas_credor["Apuração Final"].abs()
    empresas_credor = empresas_credor.sort_values("Saldo Credor Disponível", ascending=False)
    empresas_zeradas = df[df["Apuração Final"] == 0].sort_values("Empresa")

    qtd_empresas = len(df)
    qtd_pagar = len(empresas_pagar)
    qtd_credor = len(empresas_credor)
    qtd_zerado = len(empresas_zeradas)

    lines.append(
        f"Foram analisadas **{qtd_empresas} empresa(s)**: **{qtd_pagar}** com ICMS a pagar, "
        f"**{qtd_credor}** com saldo credor e **{qtd_zerado}** zerada(s)."
    )

    if total_pagar > 0:
        lista_pagar = "; ".join(
            f"**{row['Empresa']}** ({money(row['Apuração Final'])})"
            for _, row in empresas_pagar.iterrows()
        )
        lines.append(f"**ICMS a pagar:** o total previsto é de **{money(total_pagar)}**. Empresas que vão pagar: {lista_pagar}.")
    else:
        lines.append("**ICMS a pagar:** não há empresa com imposto previsto para recolhimento nos PDFs analisados.")

    if total_credito > 0:
        lista_credor = "; ".join(
            f"**{row['Empresa']}** ({money(row['Saldo Credor Disponível'])})"
            for _, row in empresas_credor.iterrows()
        )
        lines.append(f"**Saldo credor:** o total identificado é de **{money(total_credito)}**. Empresas que não vão pagar e ficarão com crédito: {lista_credor}.")
    else:
        lines.append("**Saldo credor:** nenhuma empresa apresentou saldo credor nos PDFs analisados.")

    if qtd_zerado:
        lista_zeradas = "; ".join(f"**{row['Empresa']}**" for _, row in empresas_zeradas.iterrows())
        lines.append(f"**Empresas zeradas:** {lista_zeradas}.")

    if total_compras and total_vendas:
        relacao_cv = total_compras / total_vendas
        lines.append(
            f"A relação entre **Compras Geral** e **Vendas Geral** no período é de **{pct(relacao_cv)}**. "
            "Quanto menor essa relação, menor tende a ser a geração de crédito de ICMS pelas entradas, aumentando a chance de imposto a pagar."
        )

    # Simulação gerencial de compensação entre empresas/filiais por emissão de notas.
    # A lógica abaixo não altera a apuração; apenas indica onde existe crédito suficiente para neutralizar débitos.
    if total_pagar > 0 and total_credito > 0:
        pagamentos_restantes = [
            {"Empresa": row["Empresa"], "Valor": float(row["Apuração Final"])}
            for _, row in empresas_pagar.iterrows()
        ]
        creditos_disponiveis = [
            {"Empresa": row["Empresa"], "Valor": float(row["Saldo Credor Disponível"])}
            for _, row in empresas_credor.iterrows()
        ]

        movimentos = []
        for devedor in pagamentos_restantes:
            necessidade = devedor["Valor"]
            for credor in creditos_disponiveis:
                if necessidade <= 0:
                    break
                if credor["Valor"] <= 0:
                    continue
                aporte = min(necessidade, credor["Valor"])
                movimentos.append((credor["Empresa"], devedor["Empresa"], aporte))
                credor["Valor"] -= aporte
                necessidade -= aporte
            devedor["Valor Pós Simulação"] = necessidade

        total_coberto = sum(m[2] for m in movimentos)
        saldo_ainda_pagar = sum(max(0, item.get("Valor Pós Simulação", item["Valor"])) for item in pagamentos_restantes)
        credito_sobrando = sum(max(0, item["Valor"]) for item in creditos_disponiveis)

        if movimentos:
            detalhe_mov = "; ".join(
                f"**{origem}** poderia aportar até **{money(valor)}** para **{destino}**"
                for origem, destino, valor in movimentos
            )
            lines.append(
                f"**Simulação entre filiais:** existe potencial de aproveitamento de crédito de **{money(total_coberto)}** por meio de emissão de notas entre empresas/filiais com saldo credor e empresas/filiais com ICMS a pagar. "
                f"Sugestão gerencial: {detalhe_mov}."
            )

        if saldo_ainda_pagar <= 0:
            lines.append(
                f"Após essa simulação, o crédito disponível seria suficiente para que nenhuma filial analisada fique com ICMS a pagar. Ainda restaria crédito estimado de **{money(credito_sobrando)}**."
            )
        else:
            lines.append(
                f"Mesmo após a simulação de aporte de créditos, ainda restaria ICMS a pagar estimado de **{money(saldo_ainda_pagar)}**."
            )
    elif total_pagar > 0 and total_credito == 0:
        lines.append(
            "**Simulação entre filiais:** não há saldo credor identificado nos PDFs analisados para possível aporte via emissão de notas."
        )
    elif total_pagar == 0 and total_credito > 0:
        lines.append(
            "**Simulação entre filiais:** como nenhuma empresa apresentou ICMS a pagar, não há necessidade de aporte de crédito entre filiais neste momento."
        )
    else:
        lines.append(
            "**Simulação entre filiais:** não há ICMS a pagar nem saldo credor relevante nos PDFs analisados."
        )

    lines.append(
        "**Atenção fiscal:** essa sugestão é uma leitura gerencial para planejamento. Antes de emitir notas entre empresas/filiais, valide com a contabilidade se a operação possui lastro real, CFOP adequado, tributação correta, regras estaduais aplicáveis e documentação fiscal suficiente."
    )

    lines.append(
        "Use este painel como prévia gerencial. Antes do recolhimento, confira se todas as notas de compra foram escrituradas e se existem ajustes fiscais, saldo anterior, crédito outorgado, ST ou lançamentos manuais fora do PDF."
    )
    return lines

def destacar_linha_status(row):
    status = row.get("Status", "")
    if status == "Saldo credor":
        return ["background-color: #DCFCE7; color: #166534; font-weight: 600"] * len(row)
    if status == "ICMS a pagar":
        return ["background-color: #FEE2E2; color: #991B1B; font-weight: 600"] * len(row)
    return ["background-color: #F3F4F6; color: #374151"] * len(row)


# =========================
# Interface
# =========================

st.markdown(
    """
    <style>
        .block-container {
            padding-top: 2rem;
        }
        .capa-icms {
            background: linear-gradient(135deg, #7F1D1D 0%, #DC2626 45%, #111827 100%);
            padding: 48px 42px;
            border-radius: 28px;
            color: white;
            box-shadow: 0 18px 45px rgba(17, 24, 39, 0.25);
            margin-bottom: 24px;
            border: 1px solid rgba(255,255,255,0.18);
        }
        .capa-tag {
            display: inline-block;
            padding: 8px 14px;
            border-radius: 999px;
            background: rgba(255,255,255,0.16);
            border: 1px solid rgba(255,255,255,0.28);
            font-weight: 700;
            letter-spacing: 0.04em;
            margin-bottom: 18px;
        }
        .capa-icms h1 {
            font-size: 3.2rem;
            line-height: 1.02;
            margin: 0 0 18px 0;
            font-weight: 900;
        }
        .capa-icms h2 {
            font-size: 1.55rem;
            line-height: 1.35;
            margin: 0 0 16px 0;
            font-weight: 750;
        }
        .capa-icms p {
            font-size: 1.12rem;
            line-height: 1.55;
            margin: 0;
            max-width: 900px;
            color: rgba(255,255,255,0.92);
        }
        .capa-alerta {
            background: rgba(255,255,255,0.12);
            border: 1px solid rgba(255,255,255,0.22);
            padding: 18px 20px;
            border-radius: 18px;
            margin-top: 28px;
            font-size: 1rem;
        }
        div.stButton > button:first-child {
            background: #111827;
            color: white;
            border: 0;
            border-radius: 16px;
            padding: 0.85rem 1.4rem;
            font-size: 1.05rem;
            font-weight: 800;
            box-shadow: 0 10px 24px rgba(17,24,39,0.22);
        }
        div.stButton > button:first-child:hover {
            background: #000000;
            color: white;
            border: 0;
        }
    </style>
    """,
    unsafe_allow_html=True,
)

if "mostrar_analise" not in st.session_state:
    st.session_state.mostrar_analise = False

if not st.session_state.mostrar_analise:
    st.markdown(
        """
        <div class="capa-icms">
            <div class="capa-tag">ALERTA GERENCIAL DE FECHAMENTO</div>
            <h1>PREVISÃO DE ICMS A PAGAR!</h1>
            <h2>A hora de pensar em estratégia é agora!</h2>
            <p>
                Falta pouco para o mês acabar. Este painel consolida as prévias de ICMS das empresas,
                separando o que está como <strong>ICMS a pagar</strong> e o que aparece como <strong>saldo credor</strong>,
                para apoiar decisões antes do fechamento fiscal.
            </p>
            <div class="capa-alerta">
                Clique abaixo para seguir para a análise automática dos PDFs salvos no GitHub junto com este aplicativo.
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    col_btn, _ = st.columns([1, 3])
    with col_btn:
        if st.button("Seguir para análise", use_container_width=True):
            st.session_state.mostrar_analise = True
            st.rerun()
    st.stop()

st.title("Dashboard de Prévia de ICMS")
st.caption("O sistema lê automaticamente os PDFs salvos na mesma pasta do app no GitHub/Streamlit Cloud.")

col_voltar, col_info = st.columns([1, 4])
with col_voltar:
    if st.button("Voltar para capa"):
        st.session_state.mostrar_analise = False
        st.rerun()

pdf_files = localizar_pdfs_do_repositorio()

if not pdf_files:
    st.error(
        "Nenhum PDF foi encontrado na pasta do aplicativo. "
        "Suba os arquivos .pdf no mesmo repositório e na mesma pasta do arquivo .py."
    )
    st.stop()

with col_info:
    st.success(f"{len(pdf_files)} PDF(s) localizado(s) automaticamente no repositório.")
    with st.expander("Ver PDFs encontrados"):
        for pdf in pdf_files:
            st.write(f"- {pdf.name}")

headers, all_compras, all_vendas = [], [], []
errors = []

for file in pdf_files:
    try:
        header, compras, vendas = parse_pdf(file)
        headers.append(header)
        all_compras.append(compras)
        all_vendas.append(vendas)
    except Exception as e:
        errors.append(f"{getattr(file, 'name', 'arquivo')}: {e}")

if errors:
    st.warning("Alguns arquivos não foram lidos corretamente:\n" + "\n".join(errors))

if not headers:
    st.error("Nenhum PDF pôde ser processado.")
    st.stop()

resumo = pd.DataFrame(headers)
resumo["Valor Absoluto Apuração"] = resumo["Apuração Final"].abs()
compras_df = pd.concat(all_compras, ignore_index=True) if all_compras else pd.DataFrame()
vendas_df = pd.concat(all_vendas, ignore_index=True) if all_vendas else pd.DataFrame()

# Cards consolidados
st.subheader("Resumo Consolidado")
empresas_credoras_card = resumo.loc[resumo["Apuração Final"] < 0, "Empresa"].tolist()
texto_empresas_credoras = ", ".join(empresas_credoras_card) if empresas_credoras_card else "Nenhuma empresa com saldo credor"

col1, col2, col3, col4 = st.columns(4)
with col1:
    st.metric("Compras Geral", money(resumo["Compras"].sum()))
with col2:
    st.metric("Vendas Geral", money(resumo["Vendas"].sum()))
with col3:
    st.metric("ICMS a Pagar Geral", money(resumo.loc[resumo["Apuração Final"] > 0, "Apuração Final"].sum()))
with col4:
    st.metric("Saldo Credor Geral", money(abs(resumo.loc[resumo["Apuração Final"] < 0, "Apuração Final"].sum())))
    st.caption(f"Empresas com saldo credor: {texto_empresas_credoras}")

# Tabela principal
st.subheader("Situação por Empresa")
resumo_view = resumo.copy()
for c in ["Compras", "Vendas", "Crédito ICMS", "Débito ICMS", "Saldo Credor Anterior", "Apuração Final"]:
    resumo_view[c] = resumo_view[c].apply(money)
st.dataframe(
    resumo_view.style.apply(destacar_linha_status, axis=1),
    use_container_width=True,
    hide_index=True,
)

# Gráficos
st.subheader("Quadros Visuais")

c1, c2 = st.columns(2)
with c1:
    fig = px.bar(
        resumo,
        x="Empresa",
        y=["Compras", "Vendas"],
        barmode="group",
        title="Compras x Vendas por Empresa",
    )
    fig.update_layout(yaxis_title="Valor contábil")
    st.plotly_chart(fig, use_container_width=True)

with c2:
    fig2 = px.bar(
        resumo,
        x="Empresa",
        y="Valor Absoluto Apuração",
        color="Status",
        text="Valor Absoluto Apuração",
        color_discrete_map=COLOR_STATUS,
        title="Apuração Final: ICMS a Pagar ou Saldo Credor",
        hover_data={"Apuração Final": ":,.2f", "Valor Absoluto Apuração": ":,.2f"},
    )
    fig2.update_traces(texttemplate="R$ %{text:,.2f}", textposition="outside")
    fig2.update_layout(yaxis_title="Valor absoluto", showlegend=True)
    st.plotly_chart(fig2, use_container_width=True)

c3, c4 = st.columns(2)
with c3:
    fig3 = px.bar(
        resumo,
        x="Empresa",
        y=["Crédito ICMS", "Débito ICMS"],
        barmode="group",
        title="Crédito x Débito de ICMS",
        color_discrete_map=COLOR_CREDITO_DEBITO,
    )
    fig3.update_layout(yaxis_title="Valor")
    st.plotly_chart(fig3, use_container_width=True)

with c4:
    pizza = resumo.copy()
    fig4 = px.sunburst(
        pizza[pizza["Valor Absoluto Apuração"] > 0],
        path=["Status", "Empresa"],
        values="Valor Absoluto Apuração",
        color="Status",
        color_discrete_map=COLOR_STATUS,
        title="Participação no Resultado da Apuração",
    )
    st.plotly_chart(fig4, use_container_width=True)

# Análise textual
st.subheader("Análise Gerencial Automática")
for line in make_analysis(resumo):
    st.markdown(f"- {line}")

# Detalhamento CFOP
st.subheader("Detalhamento por CFOP")
aba1, aba2 = st.tabs(["Compras", "Vendas"])

with aba1:
    compras_view = compras_df.copy()
    for c in ["Valor Contábil", "BC ICMS", "ICMS"]:
        compras_view[c] = compras_view[c].apply(money)
    st.dataframe(compras_view, use_container_width=True, hide_index=True)

with aba2:
    vendas_view = vendas_df.copy()
    for c in ["Valor Contábil", "BC ICMS", "ICMS"]:
        vendas_view[c] = vendas_view[c].apply(money)
    st.dataframe(vendas_view, use_container_width=True, hide_index=True)

# Exportação
st.subheader("Exportar Análise")
output = BytesIO()
with pd.ExcelWriter(output, engine="openpyxl") as writer:
    resumo.to_excel(writer, index=False, sheet_name="Resumo")
    compras_df.to_excel(writer, index=False, sheet_name="Compras CFOP")
    vendas_df.to_excel(writer, index=False, sheet_name="Vendas CFOP")

st.download_button(
    "Baixar Excel da análise",
    data=output.getvalue(),
    file_name="analise_previa_icms.xlsx",
    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
)
