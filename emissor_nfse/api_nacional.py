# -*- coding: utf-8 -*-
"""
Emissao de NFS-e pela API do Emissor Nacional (Sefin Nacional), sem navegador.

Por enquanto so fala com a PRODUCAO RESTRITA (ambiente de testes do governo):
uma nota enviada aqui NAO vale como nota fiscal.

Uso (na pasta emissor_nfse):
  python api_nacional.py --linha 5 --numero 1             -> so monta e mostra o XML (nao precisa de certificado)
  python api_nacional.py --linha 5 --numero 1 --enviar    -> assina e envia para a producao restrita

O certificado A1 NUNCA fica no repositorio. O programa le de variaveis de ambiente:
  NFSE_CERT_PFX   caminho do arquivo .pfx (ou .p12)
  NFSE_CERT_SENHA senha do certificado (se nao estiver definida, o programa pergunta na hora)
"""
import argparse
import getpass
import base64
import gzip
import hashlib
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta, timezone

from lxml import etree

PASTA_APP = os.path.dirname(os.path.abspath(__file__))
NS = "http://www.sped.fazenda.gov.br/nfse"
NS_DS = "http://www.w3.org/2000/09/xmldsig#"
VERSAO_DPS = "1.01"
VER_APLIC = "projeto-nf-0.1"
# shortcut: so producao restrita (tpAmb=2); para producao real, trocar URL e tpAmb depois de testar
URL_PRODUCAO_RESTRITA = "https://sefin.producaorestrita.nfse.gov.br/SefinNacional/nfse"
TP_AMB_PRODUCAO_RESTRITA = "2"
# Algoritmos da assinatura: conferir com o manual se a API recusar a assinatura
C14N = "http://www.w3.org/TR/2001/REC-xml-c14n-20010315"
ALG_ASSINATURA = "http://www.w3.org/2001/04/xmldsig-more#rsa-sha256"
ALG_DIGEST = "http://www.w3.org/2001/04/xmlenc#sha256"
BRT = timezone(timedelta(hours=-3))


def carregar_config():
    with open(os.path.join(PASTA_APP, "config.json"), encoding="utf-8") as f:
        return json.load(f)


def so_numeros(v):
    return re.sub(r"\D", "", str(v or ""))


def pendencias(valores, cfg):
    """Lista o que falta (config ou planilha) para montar a nota. Vazia = pode montar."""
    api = cfg.get("api_nacional", {})
    falta = []
    if len(so_numeros(api.get("prestador_cnpj"))) != 14:
        falta.append("api_nacional.prestador_cnpj (CNPJ da empresa que emite, 14 digitos)")
    if len(so_numeros(api.get("prestador_codigo_municipio_ibge"))) != 7:
        falta.append("api_nacional.prestador_codigo_municipio_ibge (codigo IBGE de 7 digitos)")
    if str(api.get("op_simp_nac")) not in ("1", "2", "3"):
        falta.append("api_nacional.op_simp_nac (1 nao optante, 2 MEI, 3 ME/EPP do Simples) - confirmar com o contador")
    elif str(api.get("op_simp_nac")) == "3" and str(api.get("reg_ap_trib_sn")) not in ("1", "2", "3"):
        falta.append("api_nacional.reg_ap_trib_sn (regime de apuracao do Simples) - confirmar com o contador")
    elif str(api.get("op_simp_nac")) == "3" and not api.get("p_tot_trib_sn"):
        falta.append("api_nacional.p_tot_trib_sn (percentual aproximado de tributos do Simples) - confirmar com o contador")
    if not api.get("tomador_nome"):
        falta.append("api_nacional.tomador_nome (razao social do tomador)")
    if len(so_numeros(valores.get("codigo_tributacao_nacional"))) != 6:
        falta.append("codigo de tributacao nacional do servico (servicos no config.json) - confirmar com o contador")
    if not municipio_prestacao(valores, cfg):
        falta.append(f"api_nacional.municipios_ibge: codigo IBGE do local '{valores.get('Local', '')}'")
    if len(so_numeros(valores.get("CNPJ_numeros"))) not in (11, 14):
        falta.append("CPF/CNPJ do tomador (planilha)")
    if not re.fullmatch(r"\d{2}/\d{2}/\d{4}", valores.get("data_competencia", "")):
        falta.append("data de competencia (planilha)")
    if not valores.get("descricao"):
        falta.append("descricao do servico (planilha)")
    try:
        if valor_decimal(valores.get("valor_br")) <= 0:
            raise ValueError
    except ValueError:
        falta.append("valor do servico (planilha)")
    return falta


def municipio_prestacao(valores, cfg):
    api = cfg.get("api_nacional", {})
    codigo = api.get("municipios_ibge", {}).get(str(valores.get("Local", "")).strip(), "")
    return so_numeros(codigo) if len(so_numeros(codigo)) == 7 else ""


def valor_decimal(valor_br):
    """'1.234,50' -> 1234.5"""
    return float(str(valor_br).replace(".", "").replace(",", "."))


def id_dps(cod_mun, cnpj, serie, numero):
    # DPS + municipio(7) + tipo inscricao(2=CNPJ) + CNPJ(14) + serie(5) + numero(15) = 45 caracteres
    return f"DPS{cod_mun}2{cnpj}{int(serie):05d}{int(numero):015d}"


def montar_dps(valores, cfg, numero, agora=None):
    """Monta o XML (sem assinatura) da DPS a partir dos valores de app.montar_valores()."""
    falta = pendencias(valores, cfg)
    if falta:
        raise ValueError("Falta preencher:\n - " + "\n - ".join(falta))
    api = cfg["api_nacional"]
    cnpj = so_numeros(api["prestador_cnpj"])
    cod_mun = so_numeros(api["prestador_codigo_municipio_ibge"])
    serie = str(api.get("serie", "900"))
    # a API recusa data de emissao no futuro; volta 1 minuto por causa do relogio do PC
    agora = (agora or datetime.now(BRT)) - timedelta(minutes=1)
    d, m, a = valores["data_competencia"].split("/")

    def sub(pai, tag, texto=None, **attrs):
        el = etree.SubElement(pai, f"{{{NS}}}{tag}", **attrs)
        if texto is not None:
            el.text = str(texto)
        return el

    raiz = etree.Element(f"{{{NS}}}DPS", nsmap={None: NS}, versao=VERSAO_DPS)
    inf = sub(raiz, "infDPS", Id=id_dps(cod_mun, cnpj, serie, numero))
    sub(inf, "tpAmb", TP_AMB_PRODUCAO_RESTRITA)
    sub(inf, "dhEmi", agora.strftime("%Y-%m-%dT%H:%M:%S-03:00"))
    sub(inf, "verAplic", VER_APLIC)
    sub(inf, "serie", serie)
    sub(inf, "nDPS", int(numero))
    sub(inf, "dCompet", f"{a}-{m}-{d}")
    sub(inf, "tpEmit", "1")
    sub(inf, "cLocEmi", cod_mun)

    prest = sub(inf, "prest")
    sub(prest, "CNPJ", cnpj)
    if so_numeros(api.get("prestador_inscricao_municipal")):
        sub(prest, "IM", so_numeros(api["prestador_inscricao_municipal"]).zfill(15))
    reg = sub(prest, "regTrib")
    sub(reg, "opSimpNac", api["op_simp_nac"])
    if str(api["op_simp_nac"]) == "3":
        sub(reg, "regApTribSN", api["reg_ap_trib_sn"])
    sub(reg, "regEspTrib", api.get("reg_esp_trib", "0"))

    toma = sub(inf, "toma")
    doc = so_numeros(valores["CNPJ_numeros"])
    sub(toma, "CNPJ" if len(doc) == 14 else "CPF", doc)
    sub(toma, "xNome", api["tomador_nome"])

    serv = sub(inf, "serv")
    sub(sub(serv, "locPrest"), "cLocPrestacao", municipio_prestacao(valores, cfg))
    cserv = sub(serv, "cServ")
    sub(cserv, "cTribNac", so_numeros(valores["codigo_tributacao_nacional"]))
    sub(cserv, "xDescServ", valores["descricao"][:2000])
    if so_numeros(valores.get("nbs")):
        sub(cserv, "cNBS", so_numeros(valores["nbs"]))

    vals = sub(inf, "valores")
    sub(sub(vals, "vServPrest"), "vServ", f"{valor_decimal(valores['valor_br']):.2f}")
    trib = sub(vals, "trib")
    trib_mun = sub(trib, "tribMun")
    sub(trib_mun, "tribISSQN", "1")  # 1 = operacao tributavel
    sub(trib_mun, "tpRetISSQN", "2" if api.get("iss_retido_pelo_tomador") else "1")
    tot = sub(trib, "totTrib")
    if str(api["op_simp_nac"]) == "3":
        sub(tot, "pTotTribSN", f"{float(api['p_tot_trib_sn']):.2f}")
    else:
        p = sub(tot, "pTotTrib")
        for tag in ("pTotTribFed", "pTotTribEst", "pTotTribMun"):
            sub(p, tag, "0.00")
    return etree.tostring(raiz, encoding="utf-8", xml_declaration=True)


def carregar_certificado(caminho_pfx, senha):
    from cryptography.hazmat.primitives.serialization import pkcs12
    with open(caminho_pfx, "rb") as f:
        chave, cert, _ = pkcs12.load_key_and_certificates(f.read(), senha.encode() if senha else None)
    if chave is None or cert is None:
        raise ValueError("O arquivo do certificado nao tem chave privada e certificado.")
    return chave, cert


def assinar(xml_bytes, chave, cert):
    """Assinatura XMLDSig 'enveloped' do infDPS; a tag Signature fica dentro de DPS, depois de infDPS."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    raiz = etree.fromstring(xml_bytes, etree.XMLParser(resolve_entities=False, no_network=True))
    inf = raiz.find(f"{{{NS}}}infDPS")
    digest = base64.b64encode(hashlib.sha256(etree.tostring(inf, method="c14n")).digest()).decode()

    def ds(pai, tag, texto=None, **attrs):
        el = etree.SubElement(pai, f"{{{NS_DS}}}{tag}", **attrs)
        if texto is not None:
            el.text = texto
        return el

    sig = etree.SubElement(raiz, f"{{{NS_DS}}}Signature", nsmap={None: NS_DS})
    si = ds(sig, "SignedInfo")
    ds(si, "CanonicalizationMethod", Algorithm=C14N)
    ds(si, "SignatureMethod", Algorithm=ALG_ASSINATURA)
    ref = ds(si, "Reference", URI="#" + inf.get("Id"))
    tr = ds(ref, "Transforms")
    ds(tr, "Transform", Algorithm="http://www.w3.org/2000/09/xmldsig#enveloped-signature")
    ds(tr, "Transform", Algorithm=C14N)
    ds(ref, "DigestMethod", Algorithm=ALG_DIGEST)
    ds(ref, "DigestValue", digest)
    assinatura = chave.sign(etree.tostring(si, method="c14n"), padding.PKCS1v15(), hashes.SHA256())
    ds(sig, "SignatureValue", base64.b64encode(assinatura).decode())
    der = cert.public_bytes(serialization.Encoding.DER)
    ds(ds(ds(sig, "KeyInfo"), "X509Data"), "X509Certificate", base64.b64encode(der).decode())
    return etree.tostring(raiz, encoding="utf-8", xml_declaration=True)


def corpo_envio(xml_assinado):
    return {"dpsXmlGZipB64": base64.b64encode(gzip.compress(xml_assinado)).decode("ascii")}


def enviar(xml_assinado, chave, cert, url=URL_PRODUCAO_RESTRITA):
    """Envia com o certificado no TLS (mTLS). Os PEM temporarios sao apagados logo depois."""
    import requests
    from cryptography.hazmat.primitives import serialization

    with tempfile.TemporaryDirectory() as pasta:
        caminho_cert = os.path.join(pasta, "cert.pem")
        caminho_chave = os.path.join(pasta, "chave.pem")
        for caminho, conteudo in (
            (caminho_cert, cert.public_bytes(serialization.Encoding.PEM)),
            (caminho_chave, chave.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                serialization.NoEncryption())),
        ):
            fd = os.open(caminho, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(conteudo)
        resp = requests.post(url, json=corpo_envio(xml_assinado), cert=(caminho_cert, caminho_chave), timeout=60)
    try:
        dados = resp.json()
    except ValueError:
        dados = {"resposta_texto": resp.text[:2000]}
    return resp.status_code, dados


def main():
    ap = argparse.ArgumentParser(description="NFS-e pela API nacional (somente PRODUCAO RESTRITA, notas de teste).")
    ap.add_argument("--linha", type=int, required=True, help="numero da linha da nota na planilha")
    ap.add_argument("--numero", type=int, required=True, help="numero da DPS (nao repetir na mesma serie)")
    ap.add_argument("--enviar", action="store_true", help="assina com o certificado A1 e envia")
    args = ap.parse_args()

    from app import CONFIG, ESTADO, ler_notas, montar_valores  # le a planilha como o robo faz

    nota = next((n for n in ler_notas(ESTADO["planilha"])[0] if n["_linha"] == args.linha), None)
    if not nota:
        sys.exit(f"Linha {args.linha} nao encontrada na planilha.")
    valores, alertas = montar_valores(nota)
    for a in alertas:
        print("AVISO:", a)
    try:
        xml = montar_dps(valores, CONFIG, args.numero)
    except ValueError as e:
        sys.exit(str(e))
    if not args.enviar:
        print(xml.decode("utf-8"))
        print("\nXML montado. Para assinar e enviar a producao restrita, rode de novo com --enviar.")
        return
    caminho = os.environ.get("NFSE_CERT_PFX")
    if not caminho or not os.path.isfile(caminho):
        sys.exit("Defina NFSE_CERT_PFX com o caminho do certificado A1 (.pfx).")
    senha = os.environ.get("NFSE_CERT_SENHA") or getpass.getpass("Senha do certificado (nao aparece na tela): ")
    chave, cert = carregar_certificado(caminho, senha)
    status, dados = enviar(assinar(xml, chave, cert), chave, cert)
    dados.pop("nfseXmlGZipB64", None)  # XML da nota volta compactado; nao precisa na tela
    print(f"HTTP {status}")
    print(json.dumps(dados, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
