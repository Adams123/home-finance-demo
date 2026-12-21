"""Compra da casa: quanto de imóvel cabe, quando dá para comprar e como fica a parcela."""

from dataclasses import replace

import pandas as pd
import streamlit as st

from core.casa import (
    COTA_MAXIMA, ITBI_DF, SISTEMAS, ParametrosCasa, disponibilidade, financiavel, montar_compra, parcelas,
    preco_maximo, primeiro_mes_possivel, selic_atual,
)
from core import titulares
from core.planejamento import obter_casa, salvar_casa
from ui import brl, brl_md, cenarios_vistos, previsao_dados, sessao

st.set_page_config(page_title="Compra da casa", page_icon="🏠", layout="centered")
st.title("Compra da casa")

carregado = previsao_dados()
if carregado is None:
    st.info("Importe um extrato da conta para começar.")
    st.stop()
dados, par = carregado


@st.cache_data(ttl=12 * 3600, show_spinner=False)
def selic_do_bc() -> float | None:
    return selic_atual()


with sessao() as s:
    salvo = obter_casa(s)
selic_bc = selic_do_bc()


def reais(col, rotulo, valor, chave, passo=1000.0, ajuda=None):
    return col.number_input(rotulo, min_value=0.0, value=float(valor), step=passo, format="%.2f", key=chave, help=ajuda)


def pct(col, rotulo, valor, chave, ajuda=None):
    return col.number_input(rotulo, min_value=0.0, max_value=100.0, value=float(valor), step=0.25, format="%.2f",
                            key=chave, help=ajuda)


resultado = st.container()  # preenchido no fim, depois de lidos os dados

st.subheader("O imóvel e o financiamento")
c1, c2 = st.columns(2)
valor_imovel = reais(c1, "Valor do imóvel (R$)", salvo.valor_imovel, "casa-valor", 10000.0,
                     "Deixe 0 para ver só o quanto cabe no bolso.")
parcela_maxima = reais(c2, "Parcela inicial máxima (R$)", salvo.parcela_maxima, "casa-parcela", 100.0)
anos = c1.number_input("Anos para financiar", 1, 35, salvo.anos, key="casa-anos")
juros = pct(c2, "Juros do financiamento (% ao ano)", salvo.juros_aa, "casa-juros",
            "Não é a Selic: use a taxa efetiva que o banco oferecer. A TR não é considerada.")
sistema = c1.radio("Sistema", SISTEMAS, index=SISTEMAS.index(salvo.sistema), horizontal=True, key="casa-sistema",
                   help="SAC: a parcela começa maior e vai caindo; paga menos juros no total. Price: parcela fixa, "
                   "começa menor, mas paga mais juros.")
cota = pct(c2, "Máximo financiado (% do imóvel)",
           salvo.financiamento_max_pct if sistema == salvo.sistema else COTA_MAXIMA[sistema], f"casa-cota-{sistema}",
           "O resto é a entrada. Padrão: 80% na SAC e 70% na Price.")
seguros = reais(c1, "Seguros e tarifa por mês (R$)", salvo.seguros_mes, "casa-seguros", 10.0,
                "Seguros obrigatórios e tarifa que vêm dentro da parcela.")

st.subheader("FGTS")
c1, c2 = st.columns(2)
fgts = reais(c1, f"FGTS {titulares.nome_exibicao(0)}: saldo para a entrada (R$)", salvo.fgts, "casa-fgts")
fgts_mes = reais(c2, f"FGTS {titulares.nome_exibicao(0)}: depósito mensal (R$)", salvo.fgts_deposito_mensal, "casa-fgts-mes", 100.0,
                 "Soma ao saldo até o mês da compra. Deixe 0 para não contar.")
fgts_c = reais(c1, f"FGTS {titulares.nome_exibicao(1)}: saldo para a entrada (R$)", salvo.fgts_conjuge, "casa-fgts-c")
fgts_c_mes = reais(c2, f"FGTS {titulares.nome_exibicao(1)}: depósito mensal (R$)", salvo.fgts_conjuge_deposito_mensal, "casa-fgts-c-mes", 100.0,
                   "Soma ao saldo até o mês da compra. Deixe 0 para não contar.")
st.caption("O FGTS abate a entrada, não a documentação. O uso tem regras (ex.: primeiro imóvel, teto de valor): "
           "confirme com o banco.")

st.subheader("Documentação (à vista)")
st.caption("Calculada automaticamente pelas regras do Distrito Federal (tabela de cartório de 2026).")
c1, c2 = st.columns(2)
novo = c1.radio("Tipo de imóvel", [False, True], index=int(salvo.imovel_novo), horizontal=True, key="casa-novo",
                format_func=lambda n: "Novo" if n else "Usado", help="Novo = primeira venda do imóvel (ITBI menor).")
primeiro = c2.checkbox("Primeiro imóvel residencial, pelo SFH", value=salvo.primeiro_imovel, key="casa-primeiro",
                       help="Dá 50% de desconto no registro. Confirme no cartório se você se enquadra.")
with st.expander("Substituir os valores automáticos"):
    itbi = st.number_input("ITBI (%)", 0.0, 10.0, salvo.itbi_pct, step=0.25, key="casa-itbi",
                           placeholder=f"automático: {ITBI_DF['novo' if novo else 'usado']:.0f}%")
    cartorio = st.number_input("Cartório, total (R$)", 0.0, value=salvo.cartorio, step=100.0, key="casa-cartorio",
                               placeholder="automático: pela tabela, conforme o valor do imóvel",
                               help="Substitui escritura e registro, se você tiver um orçamento.")
    fixas = reais(st, "Avaliação do banco e outras taxas (R$)", salvo.taxas_fixas, "casa-fixas", 100.0,
                  "Estimativa: avaliação, análise e certidões.")

st.subheader("Dinheiro até a compra")
c1, c2 = st.columns(2)
selic = pct(c1, "Selic (% ao ano)", salvo.selic_aa or selic_bc or 0.0, "casa-selic",
            "Vem do Banco Central. Altere para simular outro cenário.")
rotulos = {"poupanca": "Poupança", "cdi": "Aplicação atrelada ao CDI"}
rendimento = c2.selectbox("Onde o dinheiro rende", list(rotulos), index=list(rotulos).index(salvo.rendimento),
                          format_func=rotulos.get, key="casa-rend",
                          help="CDB/Tesouro Selic rendem perto da Selic, mas pagam imposto: informe o % líquido do CDI.")
pct_cdi = salvo.pct_cdi
if rendimento == "cdi":
    pct_cdi = c2.number_input("% do CDI", 0.0, 200.0, salvo.pct_cdi, step=5.0, key="casa-cdi")
if selic_bc is None:
    st.warning("Não consegui consultar a Selic no Banco Central: confira o valor informado.")
folga = reais(c1, "Folga que fica na conta (R$)", salvo.folga, "casa-folga", 500.0)
usar_reserva = st.checkbox("Usar também a reserva de emergência", value=salvo.usar_reserva, key="casa-reserva")
aplicar_sobra = st.checkbox("A sobra da conta também é aplicada", value=salvo.aplicar_sobra, key="casa-sobra")

cenarios = cenarios_vistos()
escolhidos = st.multiselect(
    "Cenários considerados", [c["nome"] for c in cenarios], default=[c["nome"] for c in cenarios if c["ativo"]],
    placeholder="Nenhum (só o balanço futuro)", key="casa-cenarios",
)

casa = ParametrosCasa(
    valor_imovel=valor_imovel, fgts=fgts, fgts_deposito_mensal=fgts_mes, fgts_conjuge=fgts_c, fgts_conjuge_deposito_mensal=fgts_c_mes, parcela_maxima=parcela_maxima,
    anos=int(anos), juros_aa=juros, sistema=sistema, seguros_mes=seguros, financiamento_max_pct=cota,
    imovel_novo=novo, primeiro_imovel=primeiro, itbi_pct=itbi, cartorio=cartorio, taxas_fixas=fixas,
    # 0 = acompanhar o Banco Central; só grava a Selic se você a alterou
    selic_aa=0.0 if selic == selic_bc else selic,
    rendimento=rendimento, pct_cdi=pct_cdi, usar_reserva=usar_reserva, aplicar_sobra=aplicar_sobra, folga=folga,
)
if st.button("Salvar estes dados", type="primary" if casa != salvo else "secondary", key="casa-salvar"):
    with sessao() as s:
        salvar_casa(s, casa)
    st.toast("Dados da casa salvos")

prazo = st.select_slider("Olhar para frente", [12, 24, 36, 48, 60], value=24, format_func=lambda n: f"{n} meses",
                         key="casa-prazo")
disp = disponibilidade(
    replace(dados, cenarios=[i for i in dados.cenarios if i.cenario in escolhidos]), par, casa, selic, prazo
)

with resultado:
    mes = st.selectbox("Mês da compra", list(disp["mes"]), index=min(11, len(disp) - 1),
                       format_func=lambda m: f"{m:%m/%Y}", key="casa-mes")
    linha = disp[disp["mes"] == mes].iloc[0]
    teto = preco_maximo(linha["dinheiro"], linha["fgts"], casa)
    m1, m2 = st.columns(2)
    m1.metric("Dinheiro disponível", brl(linha["dinheiro"]), help="Sobra da conta (acima da folga) + guardado.")
    m2.metric("FGTS", brl(linha["fgts"]))
    if parcela_maxima <= seguros:
        st.info("Informe a **parcela inicial máxima** para calcular o financiamento.")
    else:
        m1.metric("Imóvel mais caro possível", brl(teto))
        m2.metric("Financiamento máximo pela parcela", brl(financiavel(casa)))
    preco = valor_imovel or (teto if parcela_maxima > seguros else 0.0)
    if preco:
        c = montar_compra(preco, linha["fgts"], casa)
        f = parcelas(c.financiado, casa)
        st.markdown(f"**{'Imóvel informado' if valor_imovel else 'No imóvel mais caro possível'}: {brl_md(preco)}**")
        st.dataframe(
            [{"Item": n, "Valor": brl(v)} for n, v in (
                ("Financiado", c.financiado), ("Entrada com FGTS", c.fgts_usado),
                ("Entrada em dinheiro", c.entrada_dinheiro), ("ITBI", c.itbi),
                ("Cartório (registro)" if c.financiado else "Cartório (escritura e registro)", c.cartorio),
                ("Avaliação e outras taxas", casa.taxas_fixas),
                ("Total em dinheiro na compra", c.dinheiro), ("1ª parcela", f.primeira), ("Última parcela", f.ultima),
                ("Juros ao longo do contrato", f.juros), ("Total pago nas parcelas", f.total_pago),
            )],
            hide_index=True, width="stretch",
        )
        if valor_imovel:
            falta = c.dinheiro - linha["dinheiro"]
            quando = primeiro_mes_possivel(disp, casa)
            if falta > 0:
                st.error(f"Em {mes:%m/%Y} faltam {brl_md(falta)} para entrada e documentação.")
            else:
                st.success(f"Em {mes:%m/%Y} o dinheiro cobre a compra e sobram {brl_md(-falta)}.")
            st.caption(f"Primeiro mês em que dá para comprar: **{quando:%m/%Y}**." if quando
                       else f"Não dá para comprar nos próximos {prazo} meses.")
            if parcela_maxima > seguros and f.primeira > parcela_maxima + 0.01:
                st.warning("A 1ª parcela passa do máximo.")
        if f.primeira and linha["receitas"]:
            st.caption(f"A 1ª parcela é {f.primeira / linha['receitas']:.0%} das receitas previstas do mês "
                       "(os bancos costumam limitar a 30% da renda bruta).")
        # o que sobra por mês depois de comprar
        despesas = sorted({p.rotulo for p in dados.premissas if p.origem == "conta" and p.papel == "recorrente"})
        saem = st.multiselect(
            "Gastos que deixam de existir ao mudar", despesas,
            default=[d for d in despesas if "aluguel" in d.lower()], key="casa-saem",
        )
        ids = frozenset().union(*[p.categoria_ids for p in dados.premissas if p.rotulo in saem and p.origem == "conta"])
        previsto = disponibilidade(replace(dados, cenarios=[], premissas=[
            p for p in dados.premissas if not (p.origem == "conta" and p.categoria_ids & ids)
        ]), par, casa, selic, prazo)["resultado"]
        sobra = float(previsto.median()) - f.primeira
        (st.success if sobra >= 0 else st.error)(
            f"Sobra mensal típica depois da compra, já com a parcela: **{brl_md(sobra)}**."
        )

st.subheader("Mês a mês")
necessario = [montar_compra(valor_imovel, x, casa).dinheiro for x in disp["fgts"]] if valor_imovel else None
grafico = pd.DataFrame({"Mês": pd.to_datetime(disp["mes"]), "Disponível": disp["dinheiro"]})
if necessario:
    grafico["Necessário"] = necessario
st.line_chart(grafico, x="Mês")
st.dataframe(
    [{"Mês": f"{r['mes']:%m/%Y}", "Sobra da conta": brl(r["conta"]), "Guardado": brl(r["guardado"]),
      "Disponível": brl(r["dinheiro"]), "FGTS": brl(r["fgts"]),
      "Imóvel possível": brl(preco_maximo(r["dinheiro"], r["fgts"], casa)) if parcela_maxima > seguros else "—"}
     for r in disp.to_dict("records")],
    hide_index=True, width="stretch",
)
st.caption("Simulação para planejamento, sem a TR. Juros, seguros e taxas reais são os que o banco e o cartório "
           "informarem.")
