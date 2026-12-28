# -*- coding: utf-8 -*-
"""Testes do api_nacional.py: sem certificado real e sem internet.

Rodar na pasta emissor_nfse:  python -m unittest test_api_nacional -v
Se os esquemas oficiais (XSD) do gov.br forem descompactados na pasta emissor_nfse/xsd,
o XML tambem e validado contra eles.
"""
import base64
import copy
import glob
import gzip
import hashlib
import os
import tempfile
import unittest
from datetime import datetime, timedelta

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.serialization import pkcs12, BestAvailableEncryption
from cryptography.x509.oid import NameOID
from lxml import etree

import api_nacional as api

NS = {"n": api.NS, "ds": api.NS_DS}

CFG = {"api_nacional": {
    "prestador_cnpj": "11.222.333/0001-81",
    "prestador_inscricao_municipal": "12345",
    "prestador_codigo_municipio_ibge": "1234567",
    "op_simp_nac": "3", "reg_ap_trib_sn": "1", "reg_esp_trib": "0", "p_tot_trib_sn": "6",
    "iss_retido_pelo_tomador": False,
    "tomador_nome": "TOMADOR DE TESTE",
    "serie": "900",
    "municipios_ibge": {"Cidade Teste": "7654321"},
}}

VALORES = {
    "CNPJ_numeros": "99888777000166", "valor_br": "1.234,50", "data_competencia": "31/01/2027",
    "codigo_tributacao_nacional": "17.01.01", "nbs": "", "descricao": "Consultoria - Contrato RJ123",
    "Local": "Cidade Teste",
}

AGORA = datetime(2027, 2, 1, 10, 0, tzinfo=api.BRT)


def certificado_de_teste():
    chave = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    nome = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "teste")])
    cert = (x509.CertificateBuilder().subject_name(nome).issuer_name(nome).public_key(chave.public_key())
            .serial_number(1).not_valid_before(datetime(2026, 1, 1)).not_valid_after(datetime(2030, 1, 1))
            .sign(chave, hashes.SHA256()))
    return chave, cert


class MontarDPS(unittest.TestCase):
    def setUp(self):
        self.xml = etree.fromstring(api.montar_dps(VALORES, CFG, 42, agora=AGORA))

    def t(self, caminho):
        return self.xml.findtext(caminho, namespaces=NS)

    def test_id_tem_45_caracteres_no_formato_oficial(self):
        id_ = self.xml.find("n:infDPS", NS).get("Id")
        self.assertEqual(id_, "DPS1234567211222333000181" + "00900" + "000000000000042")
        self.assertEqual(len(id_), 45)

    def test_campos_vem_da_planilha_e_do_config(self):
        self.assertEqual(self.t("n:infDPS/n:tpAmb"), "2")  # sempre producao restrita
        self.assertEqual(self.t("n:infDPS/n:dhEmi"), "2027-02-01T09:59:00-03:00")
        self.assertEqual(self.t("n:infDPS/n:dCompet"), "2027-01-31")
        self.assertEqual(self.t("n:infDPS/n:prest/n:IM"), "000000000012345")
        self.assertEqual(self.t("n:infDPS/n:toma/n:CNPJ"), "99888777000166")
        self.assertEqual(self.t("n:infDPS/n:serv/n:locPrest/n:cLocPrestacao"), "7654321")
        self.assertEqual(self.t("n:infDPS/n:serv/n:cServ/n:cTribNac"), "170101")
        self.assertIsNone(self.xml.find("n:infDPS/n:serv/n:cServ/n:cNBS", NS))  # NBS vazio nao vai
        self.assertEqual(self.t("n:infDPS/n:valores/n:vServPrest/n:vServ"), "1234.50")
        self.assertEqual(self.t("n:infDPS/n:valores/n:trib/n:totTrib/n:pTotTribSN"), "6.00")

    def test_ordem_dos_grupos(self):
        filhos = [etree.QName(e).localname for e in self.xml.find("n:infDPS", NS)]
        self.assertEqual(filhos, ["tpAmb", "dhEmi", "verAplic", "serie", "nDPS", "dCompet", "tpEmit",
                                  "cLocEmi", "prest", "toma", "serv", "valores"])

    def test_nao_optante_usa_ptottrib(self):
        cfg = copy.deepcopy(CFG)
        cfg["api_nacional"]["op_simp_nac"] = "1"
        xml = etree.fromstring(api.montar_dps(VALORES, cfg, 1, agora=AGORA))
        self.assertIsNone(xml.find(".//n:regApTribSN", NS))
        self.assertEqual(xml.findtext(".//n:pTotTrib/n:pTotTribFed", namespaces=NS), "0.00")

    def test_config_em_branco_lista_o_que_falta_e_nao_monta(self):
        cfg = {"api_nacional": {"municipios_ibge": {}}}
        falta = api.pendencias(dict(VALORES, codigo_tributacao_nacional=""), cfg)
        texto = "\n".join(falta)
        for item in ("prestador_cnpj", "prestador_codigo_municipio_ibge", "op_simp_nac", "tomador_nome",
                     "codigo de tributacao", "Cidade Teste"):
            self.assertIn(item, texto)
        with self.assertRaises(ValueError):
            api.montar_dps(VALORES, cfg, 1)

    def test_valor_zerado_ou_invalido_bloqueia(self):
        self.assertTrue(any("valor" in f for f in api.pendencias(dict(VALORES, valor_br="0,00"), CFG)))
        self.assertTrue(any("valor" in f for f in api.pendencias(dict(VALORES, valor_br="abc"), CFG)))


class Assinatura(unittest.TestCase):
    def test_assinatura_confere_com_a_chave_publica(self):
        chave, cert = certificado_de_teste()
        xml = etree.fromstring(api.assinar(api.montar_dps(VALORES, CFG, 1, agora=AGORA), chave, cert))
        inf = xml.find("n:infDPS", NS)
        sig = xml.find("ds:Signature", NS)
        self.assertIs(sig.getprevious(), inf)  # Signature logo depois de infDPS, dentro de DPS
        self.assertEqual(sig.find("ds:SignedInfo/ds:Reference", NS).get("URI"), "#" + inf.get("Id"))
        digest = base64.b64encode(hashlib.sha256(etree.tostring(inf, method="c14n")).digest()).decode()
        self.assertEqual(sig.findtext("ds:SignedInfo/ds:Reference/ds:DigestValue", namespaces=NS), digest)
        cert.public_key().verify(base64.b64decode(sig.findtext("ds:SignatureValue", namespaces=NS)),
                                 etree.tostring(sig.find("ds:SignedInfo", NS), method="c14n"),
                                 padding.PKCS1v15(), hashes.SHA256())  # levanta erro se nao conferir

    def test_carrega_pfx_com_senha(self):
        chave, cert = certificado_de_teste()
        with tempfile.TemporaryDirectory() as pasta:
            caminho = os.path.join(pasta, "teste.pfx")
            with open(caminho, "wb") as f:
                f.write(pkcs12.serialize_key_and_certificates(b"t", chave, cert, None, BestAvailableEncryption(b"s3nha")))
            chave2, cert2 = api.carregar_certificado(caminho, "s3nha")
            self.assertEqual(cert2, cert)
            with self.assertRaises(ValueError):
                api.carregar_certificado(caminho, "errada")

    def test_corpo_do_envio_e_gzip_base64(self):
        corpo = api.corpo_envio(b"<x/>")
        self.assertEqual(gzip.decompress(base64.b64decode(corpo["dpsXmlGZipB64"])), b"<x/>")


@unittest.skipUnless(glob.glob(os.path.join(os.path.dirname(__file__), "xsd", "DPS*.xsd")),
                     "esquemas oficiais nao estao em emissor_nfse/xsd")
class EsquemaOficial(unittest.TestCase):
    def test_xml_assinado_valida_no_xsd(self):
        xsd = sorted(glob.glob(os.path.join(os.path.dirname(__file__), "xsd", "DPS*.xsd")))[-1]
        esquema = etree.XMLSchema(etree.parse(xsd))
        chave, cert = certificado_de_teste()
        xml = etree.fromstring(api.assinar(api.montar_dps(VALORES, CFG, 1, agora=AGORA), chave, cert))
        self.assertTrue(esquema.validate(xml), esquema.error_log)


if __name__ == "__main__":
    unittest.main()
