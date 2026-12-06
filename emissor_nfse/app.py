# -*- coding: utf-8 -*-
"""
Emissor NFS-e - preenchimento automatico a partir da planilha "Controle de notas".

Abre uma pagina local (http://localhost:8765) onde voce:
  1. escolhe a planilha,
  2. ve as notas com status "Emitir" e os dados que serao usados,
  3. clica em "Preencher no Emissor": o Python abre o Emissor Nacional,
     espera voce fazer o login no gov.br e preenche os campos,
  4. voce confere e clica em "Emitir NFS-e" no site (o programa nunca emite sozinho),
  5. volta na pagina e clica em "Marcar como emitida" (atualiza a planilha, com backup).
"""
import json
import os
import queue
import re
import shutil
import threading
import traceback
import webbrowser
from datetime import date, datetime

from flask import Flask, jsonify, render_template_string, request, send_file, abort
import openpyxl

PASTA_APP = os.path.dirname(os.path.abspath(__file__))
PERFIL_NAVEGADOR = os.path.join(PASTA_APP, "perfil_navegador")
PASTA_BACKUP = os.path.join(PASTA_APP, "backups")


# ---------------------------------------------------------------- configuracao
def carregar_config():
    with open(os.path.join(PASTA_APP, "config.json"), encoding="utf-8") as f:
        return json.load(f)


CONFIG = carregar_config()
ESTADO = {"planilha": os.path.normpath(os.path.join(PASTA_APP, CONFIG["planilha"]))}


# ---------------------------------------------------------------- planilha
def achar_cabecalho(ws):
    for linha in ws.iter_rows(min_row=1, max_row=15):
        textos = [str(c.value).strip() if c.value is not None else "" for c in linha]
        if "Status" in textos and "Contrato" in textos:
            return linha[0].row, {t: i for i, t in enumerate(textos) if t}
    raise ValueError("Nao achei a linha de cabecalho (com 'Status' e 'Contrato') na planilha.")


def copia_para_leitura(caminho):
    """Se a planilha estiver aberta no Excel (arquivo bloqueado), le uma copia temporaria."""
    try:
        with open(caminho, "rb"):
            return caminho
    except PermissionError:
        pass
    import subprocess
    import tempfile
    destino = os.path.join(tempfile.gettempdir(), "nfse_leitura_" + os.path.basename(caminho))
    tentativas = [
        lambda: shutil.copyfile(caminho, destino),
        lambda: subprocess.run(["cmd", "/c", "copy", "/Y", caminho, destino], check=True,
                               capture_output=True, timeout=30),
        lambda: subprocess.run(["powershell", "-NoProfile", "-Command",
                                f"Copy-Item -LiteralPath '{caminho}' -Destination '{destino}' -Force"],
                               check=True, capture_output=True, timeout=30),
    ]
    for t in tentativas:
        try:
            t()
            if os.path.isfile(destino) and os.path.getsize(destino) > 0:
                return destino
        except Exception:
            continue
    raise PermissionError("A planilha esta bloqueada (aberta no Excel ou sincronizando no OneDrive). "
                          "Feche-a no Excel e clique em Abrir.")


def ler_notas(caminho):
    wb = openpyxl.load_workbook(copia_para_leitura(caminho), data_only=True)
    ws = wb[CONFIG["aba"]] if CONFIG["aba"] in wb.sheetnames else wb.worksheets[0]
    linha_cab, colunas = achar_cabecalho(ws)
    notas = []
    for linha in ws.iter_rows(min_row=linha_cab + 1):
        dados = {nome: linha[i].value for nome, i in colunas.items() if i < len(linha)}
        if not dados.get("Contrato"):
            continue
        dados["_linha"] = linha[0].row
        notas.append(dados)
    wb.close()
    return notas, colunas


def texto(v):
    if v is None:
        return ""
    if isinstance(v, (datetime, date)):
        return v.strftime("%d/%m/%Y")
    return str(v).strip()


def valor_br(v):
    try:
        n = float(str(v).replace("R$", "").replace(".", "").replace(",", ".")) if isinstance(v, str) else float(v)
    except (TypeError, ValueError):
        return texto(v)
    return f"{n:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def data_competencia(nota):
    regra = CONFIG.get("data_competencia", "fim_do_periodo")
    if regra == "hoje":
        return date.today().strftime("%d/%m/%Y")
    datas = re.findall(r"\d{2}/\d{2}/\d{4}", texto(nota.get("Período")))
    if regra == "inicio_do_periodo" and datas:
        return datas[0]
    if regra == "fim_do_periodo" and datas:
        return datas[-1]
    return date.today().strftime("%d/%m/%Y") if regra in ("fim_do_periodo", "inicio_do_periodo") else regra


class _Seguro(dict):
    def __missing__(self, chave):
        return ""


def montar_valores(nota):
    """Transforma uma linha da planilha nos valores que vao para o site."""
    v = _Seguro({k: texto(val).replace("\n", " ") for k, val in nota.items() if not k.startswith("_")})
    servico = CONFIG["servicos"].get(texto(nota.get("Serviço")), {})
    v["CNPJ_numeros"] = re.sub(r"\D", "", texto(nota.get("CNPJ")))
    v["valor_br"] = valor_br(nota.get("Valor"))
    v["data_competencia"] = data_competencia(nota)
    v["codigo_tributacao_nacional"] = servico.get("codigo_tributacao_nacional", "")
    v["nbs"] = servico.get("nbs", "")
    desc = texto(nota.get("Descrição do Serviço"))
    v["descricao"] = desc or re.sub(r"\s+", " ", CONFIG["descricao_modelo"].format_map(v)).strip()
    alertas = []
    if not v["codigo_tributacao_nacional"]:
        alertas.append(f"Servico '{texto(nota.get('Serviço'))}' sem codigo de tributacao no config.json")
    datas = re.findall(r"\d{2}/\d{2}/\d{4}", texto(nota.get("Período")))
    if len(datas) == 2:
        ini, fim = (datetime.strptime(d, "%d/%m/%Y") for d in datas)
        if (fim - ini).days > 180 or fim < ini:
            alertas.append("Periodo estranho (mais de 6 meses ou invertido) - confira a data na planilha")
    if len(v["CNPJ_numeros"]) not in (11, 14):
        alertas.append("CPF/CNPJ do tomador invalido")
    return dict(v), alertas


def arquivos_do_contrato(contrato):
    pasta = os.path.dirname(ESTADO["planilha"])
    if not contrato or not os.path.isdir(pasta):
        return []
    return sorted(n for n in os.listdir(pasta) if contrato in n and not n.lower().endswith(".xlsx"))


def marcar_status(linha_num, novo_status):
    caminho = ESTADO["planilha"]
    os.makedirs(PASTA_BACKUP, exist_ok=True)
    carimbo = datetime.now().strftime("%Y%m%d_%H%M%S")
    shutil.copy2(caminho, os.path.join(PASTA_BACKUP, f"{carimbo}_{os.path.basename(caminho)}"))
    wb = openpyxl.load_workbook(caminho)
    ws = wb[CONFIG["aba"]] if CONFIG["aba"] in wb.sheetnames else wb.worksheets[0]
    linha_cab, colunas = achar_cabecalho(ws)
    ws.cell(row=linha_num, column=colunas["Status"] + 1, value=novo_status)
    wb.save(caminho)


def mensagem_erro(e):
    """Explica o erro em linguagem simples."""
    if isinstance(e, PermissionError):
        return ("Nao consegui acessar a planilha porque ela esta aberta no Excel "
                "(ou o OneDrive esta sincronizando o arquivo). "
                "Feche a planilha no Excel, aguarde alguns segundos e clique em Abrir de novo.")
    if isinstance(e, FileNotFoundError):
        return "Nao encontrei a planilha nesse caminho. Confira se o arquivo foi movido ou renomeado."
    return f"Erro ao ler a planilha: {e}"


# ---------------------------------------------------------------- robo (Playwright)
TAREFAS = queue.Queue()
LOG = {"ativo": None, "linhas": []}


def log(msg):
    hora = datetime.now().strftime("%H:%M:%S")
    LOG["linhas"].append(f"{hora}  {msg}")
    print(msg)


def _xp(t):
    return "concat('" + t.replace("'", "', \"'\", '") + "', '')"


def achar_campo(page, rotulos, dentro_de=None):
    """Procura o campo pelo texto do rotulo, de varias formas."""
    for r in rotulos:
        candidatos = []
        if not dentro_de:
            candidatos += [page.get_by_label(r, exact=False), page.get_by_placeholder(r, exact=False)]
        prefixo = ""
        for d in (dentro_de or [None]):
            if d:
                prefixo = f"//*[normalize-space(text())={_xp(d)}]/following::"
            else:
                prefixo = "//"
            xp = (f"{prefixo}*[self::label or self::span or self::div or self::p or self::strong or self::legend]"
                  f"[normalize-space(text())={_xp(r)} or starts-with(normalize-space(text()),{_xp(r)})][1]"
                  f"/following::*[self::input[not(@type='hidden') and not(@type='radio') and not(@type='checkbox')]"
                  f" or self::textarea or self::select][1]")
            candidatos.append(page.locator("xpath=" + xp))
        for c in candidatos:
            try:
                el = c.first
                if el.count() and el.is_visible():
                    return el
            except Exception:
                continue
    return None


def achar_botao(page, rotulos):
    for r in rotulos:
        for c in (page.get_by_role("button", name=r), page.get_by_role("link", name=r),
                  page.get_by_text(r, exact=True)):
            try:
                el = c.first
                if el.count() and el.is_visible():
                    return el
            except Exception:
                continue
    return None


def preencher_texto(page, el, valor):
    tag = el.evaluate("e => e.tagName.toLowerCase()")
    if tag == "select":
        opcoes = el.evaluate("e => Array.from(e.options).map(o => o.text)")
        escolha = next((o for o in opcoes if valor.lower() in o.lower()), None)
        if escolha is None:
            raise ValueError(f"opcao '{valor}' nao existe na lista")
        el.select_option(label=escolha)
        return
    if el.get_attribute("type") == "date" and re.match(r"\d{2}/\d{2}/\d{4}$", valor):
        d, m, a = valor.split("/")
        valor = f"{a}-{m}-{d}"
    el.click()
    el.fill("")
    el.fill(valor)
    if (el.input_value() or "").strip() == "":  # campos com mascara as vezes recusam fill
        el.press_sequentially(valor, delay=40)


def preencher_autocompletar(page, el, valor):
    tag = el.evaluate("e => e.tagName.toLowerCase()")
    if tag == "select":
        try:
            preencher_texto(page, el, valor)
            return
        except ValueError:
            # select escondido por tras de um componente de busca (select2/chosen)
            el.locator("xpath=following::*[contains(@class,'select2') or @role='combobox'][1]").first.click()
            alvo = page.locator("input.select2-search__field, input[role='searchbox'], input[role='combobox']").last
            alvo.fill(valor)
    else:
        el.click()
        el.fill("")
        el.press_sequentially(valor, delay=60)
    page.wait_for_timeout(1500)
    opcao = page.get_by_role("option").filter(has_text=valor).first
    try:
        if opcao.count() and opcao.is_visible():
            opcao.click()
            return
    except Exception:
        pass
    itens = page.locator("li, .ui-menu-item, .dropdown-item, .select2-results__option").filter(has_text=valor)
    if itens.count():
        itens.first.click()
    else:
        page.keyboard.press("ArrowDown")
        page.keyboard.press("Enter")


def executar_preenchimento(nota, valores):
    from playwright.sync_api import sync_playwright

    LOG["linhas"] = []
    LOG["ativo"] = nota.get("Contrato")
    log(f"Nota {nota.get('Contrato')} - {texto(nota.get('Produto'))} - R$ {valores['valor_br']}")
    with sync_playwright() as p:
        try:
            ctx = p.chromium.launch_persistent_context(PERFIL_NAVEGADOR, headless=os.environ.get("NFSE_HEADLESS")=="1", channel="chrome",
                                                       viewport=None, args=["--start-maximized"])
        except Exception:
            ctx = p.chromium.launch_persistent_context(PERFIL_NAVEGADOR, headless=os.environ.get("NFSE_HEADLESS")=="1", viewport=None,
                                                       args=["--start-maximized"])
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.set_default_timeout(15000)
        page.goto(CONFIG["url_emissor"])

        passos = CONFIG["passos"]
        primeiro = passos[0]
        log("Se aparecer a tela do gov.br, faca o login na janela do navegador que abriu.")
        limite = datetime.now().timestamp() + CONFIG.get("minutos_para_fazer_login", 5) * 60
        while achar_botao(page, primeiro["rotulo"]) is None:
            if datetime.now().timestamp() > limite:
                log("Tempo de login esgotado. Clique em 'Preencher' de novo quando estiver logado.")
                ctx.close()
                LOG["ativo"] = None
                return
            if not ctx.pages:
                log("Navegador fechado.")
                LOG["ativo"] = None
                return
            page = ctx.pages[-1]
            page.wait_for_timeout(1500)
        log("Login ok. Preenchendo...")

        faltou = []
        for passo in passos:
            tipo = passo["tipo"]
            rotulos = passo.get("rotulo", [])
            try:
                if tipo == "clicar":
                    page.wait_for_timeout(800)
                    bt = achar_botao(page, rotulos)
                    if bt is None:
                        raise LookupError
                    bt.click()
                    page.wait_for_load_state("domcontentloaded")
                    page.wait_for_timeout(1500)
                    log(f"  clicou em '{rotulos[0]}'")
                elif tipo in ("texto", "autocompletar"):
                    valor = passo["valor"].format_map(_Seguro(valores)).strip()
                    if not valor:
                        if not passo.get("opcional"):
                            faltou.append(f"{rotulos[0]} (sem valor na planilha/config)")
                        log(f"  pulou '{rotulos[0]}' (sem valor)")
                        continue
                    el = achar_campo(page, rotulos, passo.get("dentro_de"))
                    if el is None:
                        raise LookupError
                    if tipo == "texto":
                        preencher_texto(page, el, valor)
                    else:
                        preencher_autocompletar(page, el, valor)
                    if passo.get("tecla_final"):
                        el.press(passo["tecla_final"])
                        page.wait_for_timeout(2000)
                    log(f"  {rotulos[0]}: {valor[:70]}")
                elif tipo == "aguardar_usuario":
                    log("PRONTO. " + passo.get("obs", "Confira e emita no site."))
            except LookupError:
                if not passo.get("opcional"):
                    faltou.append(rotulos[0])
                log(f"  ATENCAO: nao achei '{rotulos[0]}' - preencha manualmente")
            except Exception as e:
                faltou.append(rotulos[0] if rotulos else tipo)
                log(f"  ATENCAO: erro em '{rotulos[0] if rotulos else tipo}': {e}")

        if faltou:
            log("Campos para conferir/preencher a mao: " + "; ".join(faltou))
        log("O navegador fica aberto. Depois de emitir, volte aqui e clique em 'Marcar como emitida'.")
        LOG["ativo"] = None
        if os.environ.get("NFSE_HEADLESS") == "1":  # modo de teste
            log("TITULO: " + page.title())
            ctx.close()
            return
        while ctx.pages:  # mantem aberto ate voce fechar a janela
            try:
                ctx.pages[0].wait_for_timeout(1000)
            except Exception:
                break
        try:
            ctx.close()
        except Exception:
            pass


def trabalhador():
    while True:
        nota, valores = TAREFAS.get()
        try:
            executar_preenchimento(nota, valores)
        except Exception as e:
            log(f"ERRO: {e}")
            traceback.print_exc()
            LOG["ativo"] = None


# ---------------------------------------------------------------- pagina web
app = Flask(__name__)

PAGINA = r"""
<!doctype html><html lang="pt-br"><head><meta charset="utf-8">
<title>Emissor NFS-e - preenchimento automatico</title>
<style>
 body{font-family:Segoe UI,Arial,sans-serif;margin:24px;color:#1f2937;background:#f7f7f5}
 h1{font-size:20px;margin:0 0 4px} .sub{color:#6b7280;margin-bottom:18px}
 .caixa{background:#fff;border:1px solid #e5e7eb;border-radius:8px;padding:14px 16px;margin-bottom:16px}
 table{border-collapse:collapse;width:100%;background:#fff;font-size:13px}
 th,td{border-bottom:1px solid #eee;padding:8px;text-align:left;vertical-align:top}
 th{background:#f3f4f6;font-weight:600}
 tr.emitir{background:#fffbeb} .tag{padding:2px 8px;border-radius:10px;font-size:12px}
 .t-emitir{background:#fde68a} .t-emitida{background:#bbf7d0} .t-vazio{background:#e5e7eb}
 button{cursor:pointer;border:1px solid #2563eb;background:#2563eb;color:#fff;border-radius:6px;padding:5px 10px;font-size:12px;margin:2px 0}
 button.sec{background:#fff;color:#2563eb} button:disabled{opacity:.5;cursor:default}
 .alerta{color:#b45309;font-size:12px}
 .erro{background:#fef2f2;border:1px solid #fca5a5;color:#991b1b;border-radius:6px;padding:10px 12px;margin-top:10px;font-size:14px} pre{white-space:pre-wrap;font-size:12px;margin:0}
 #log{background:#111827;color:#d1fae5;border-radius:8px;padding:12px;min-height:80px;max-height:260px;overflow:auto}
 .det{display:none;background:#f9fafb} select,input[type=text]{padding:5px;min-width:420px}
 a{color:#2563eb}
</style></head><body>
<h1>Emissor NFS-e - preenchimento automatico</h1>
<div class="sub">O programa preenche o Emissor Nacional, mas quem confere e clica em <b>Emitir NFS-e</b> e voce.</div>

<div class="caixa">
 <form method="post" action="/planilha">
  <b>Planilha:</b>
  <select name="caminho">{% for c in opcoes %}<option value="{{c}}" {% if c==planilha %}selected{% endif %}>{{c}}</option>{% endfor %}</select>
  <button>Abrir</button>
  &nbsp; ou caminho: <input type="text" name="outro" placeholder="C:\...\arquivo.xlsx">
 </form>
 {% if erro %}<div class="erro"><b>Atencao:</b> {{erro}}</div>{% endif %}
</div>

<div class="caixa">
 <label><input type="checkbox" id="so" {% if so_emitir %}checked{% endif %} onchange="location='/?todas='+(this.checked?0:1)"> Mostrar so as notas com status "{{status_emitir}}"</label>
 <table><tr><th>Status</th><th>Contrato</th><th>Cliente / Unidade</th><th>Produto</th><th>Periodo</th><th>Valor</th><th>Arquivos</th><th>Acoes</th></tr>
 {% for n in notas %}
  <tr class="{{'emitir' if n.status==status_emitir else ''}}">
   <td><span class="tag {{'t-emitir' if n.status==status_emitir else ('t-emitida' if n.status else 't-vazio')}}">{{n.status or '-'}}</span></td>
   <td>{{n.contrato}}</td><td>{{n.cliente}}<br><small>{{n.unidade}}</small></td><td>{{n.produto}}</td>
   <td>{{n.periodo}}</td><td>R$ {{n.valor}}</td>
   <td>{% for a in n.arquivos %}<a href="/arquivo?nome={{a|urlencode}}" target="_blank">{{a[:28]}}...</a><br>{% endfor %}</td>
   <td>
    <button onclick="preencher({{n.linha}})">Preencher no Emissor</button><br>
    <button class="sec" onclick="det({{n.linha}})">Ver dados</button>
    {% if n.status!=status_emitida %}<button class="sec" onclick="marcar({{n.linha}})">Marcar como emitida</button>{% endif %}
    {% for a in n.alertas %}<div class="alerta">! {{a}}</div>{% endfor %}
   </td></tr>
  <tr class="det" id="d{{n.linha}}"><td colspan="8"><pre>{{n.dados}}</pre></td></tr>
 {% endfor %}
 </table>
</div>

<div class="caixa"><b>Andamento</b><div id="log">Aguardando...</div></div>

<script>
function det(l){const e=document.getElementById('d'+l);e.style.display=e.style.display=='table-row'?'none':'table-row'}
async function preencher(l){
 const r=await fetch('/preencher/'+l,{method:'POST'});const j=await r.json();
 if(!j.ok) alert(j.msg);
}
async function marcar(l){
 if(!confirm('Voce ja emitiu esta nota no site? A planilha sera atualizada (com backup).'))return;
 const r=await fetch('/marcar/'+l,{method:'POST'});const j=await r.json();
 if(j.ok) location.reload(); else alert(j.msg);
}
async function atualizar(){
 try{const j=await (await fetch('/andamento')).json();
  const el=document.getElementById('log');
  if(j.linhas.length){el.innerHTML='<pre>'+j.linhas.map(s=>s.replace(/</g,'&lt;')).join('\n')+'</pre>';el.scrollTop=el.scrollHeight}
 }catch(e){}
}
setInterval(atualizar,1000);
</script></body></html>
"""


def opcoes_de_planilha():
    pastas = {os.path.dirname(ESTADO["planilha"]), PASTA_APP, os.path.dirname(PASTA_APP)}
    achadas = {ESTADO["planilha"]}
    for p in pastas:
        if os.path.isdir(p):
            for n in os.listdir(p):
                if n.lower().endswith((".xlsx", ".xlsm")) and not n.startswith("~$"):
                    achadas.add(os.path.normpath(os.path.join(p, n)))
    return sorted(achadas)


@app.route("/")
def inicio():
    so_emitir = request.args.get("todas") != "1"
    erro = request.args.get("erro", "")
    linhas = []
    try:
        notas, _ = ler_notas(ESTADO["planilha"])
        for n in notas:
            status = texto(n.get("Status"))
            if so_emitir and status != CONFIG["status_para_emitir"]:
                continue
            valores, alertas = montar_valores(n)
            dados = "\n".join(f"{k}: {valores[k]}" for k in
                              ("data_competencia", "CNPJ_numeros", "Local", "codigo_tributacao_nacional", "nbs",
                               "valor_br", "descricao"))
            linhas.append(dict(linha=n["_linha"], status=status, contrato=texto(n.get("Contrato")),
                               cliente=texto(n.get("Cliente")), unidade=texto(n.get("Unidade")),
                               produto=texto(n.get("Produto")), periodo=texto(n.get("Período")),
                               valor=valor_br(n.get("Valor")), alertas=alertas, dados=dados,
                               arquivos=arquivos_do_contrato(texto(n.get("Contrato")))))
    except Exception as e:
        erro = erro or mensagem_erro(e)
    return render_template_string(PAGINA, notas=linhas, planilha=ESTADO["planilha"], opcoes=opcoes_de_planilha(),
                                  erro=erro, so_emitir=so_emitir, status_emitir=CONFIG["status_para_emitir"],
                                  status_emitida=CONFIG["status_depois_de_emitir"])


@app.route("/planilha", methods=["POST"])
def trocar_planilha():
    caminho = (request.form.get("outro") or request.form.get("caminho") or "").strip().strip('"')
    if not os.path.isfile(caminho):
        return inicio_com_erro(f"Arquivo nao encontrado: {caminho}")
    ESTADO["planilha"] = os.path.normpath(caminho)
    return ('', 302, {"Location": "/"})


def inicio_com_erro(msg):
    from urllib.parse import quote
    return ('', 302, {"Location": "/?erro=" + quote(msg)})


def nota_da_linha(linha):
    notas, _ = ler_notas(ESTADO["planilha"])
    return next((n for n in notas if n["_linha"] == linha), None)


@app.route("/preencher/<int:linha>", methods=["POST"])
def preencher(linha):
    if LOG["ativo"]:
        return jsonify(ok=False, msg=f"Ja estou preenchendo a nota {LOG['ativo']}. Aguarde terminar.")
    nota = nota_da_linha(linha)
    if not nota:
        return jsonify(ok=False, msg="Linha nao encontrada na planilha.")
    valores, _ = montar_valores(nota)
    LOG["ativo"] = nota.get("Contrato")
    TAREFAS.put((nota, valores))
    return jsonify(ok=True)


@app.route("/marcar/<int:linha>", methods=["POST"])
def marcar(linha):
    try:
        marcar_status(linha, CONFIG["status_depois_de_emitir"])
        log(f"Planilha atualizada: linha {linha} -> {CONFIG['status_depois_de_emitir']} (backup salvo)")
        return jsonify(ok=True)
    except PermissionError:
        return jsonify(ok=False, msg="Nao consegui salvar a planilha porque ela esta aberta no Excel "
                                     "(ou o OneDrive esta sincronizando). Feche a planilha no Excel, "
                                     "aguarde alguns segundos e clique em 'Marcar como emitida' de novo.")
    except Exception as e:
        return jsonify(ok=False, msg=mensagem_erro(e))


@app.route("/andamento")
def andamento():
    return jsonify(ativo=LOG["ativo"], linhas=LOG["linhas"][-200:])


@app.route("/arquivo")
def arquivo():
    nome = os.path.basename(request.args.get("nome", ""))
    caminho = os.path.join(os.path.dirname(ESTADO["planilha"]), nome)
    if not nome or not os.path.isfile(caminho):
        abort(404)
    return send_file(caminho)


if __name__ == "__main__":
    threading.Thread(target=trabalhador, daemon=True).start()
    host = "0.0.0.0" if CONFIG.get("acesso_pela_rede_local") else "127.0.0.1"
    porta = CONFIG.get("porta", 8765)
    print(f"\n  Abra no navegador: http://localhost:{porta}\n  (deixe esta janela aberta enquanto usar)\n")
    if os.environ.get("NFSE_SEM_NAVEGADOR") != "1":
        threading.Timer(1.5, lambda: webbrowser.open(f"http://localhost:{porta}")).start()
    app.run(host=host, port=porta, debug=False)
