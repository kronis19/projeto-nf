# Projeto NF – Preenchimento automático de NFS-e

Instruções usadas pelo Claude para preencher a NFS-e no **Emissor Nacional (gov.br/nfse)** dos contratos de consultoria/instrutoria prestados pela BR4A ao SEBRAE-RJ, a partir da planilha **"Controle de notas"** e da **Carta Contrato (PDF)**.

O Claude preenche a nota; **o usuário faz o login e clica em "Emitir"**.

## Conteúdo

- [`Instrucoes do Projeto NF.md`](Instrucoes%20do%20Projeto%20NF.md) – objetivo, fontes de dados, mapeamento dos campos, parâmetros fixos, passo a passo e regras.

## Skills relacionadas

- **carta-contrato** – lê a Carta Contrato e lança o contrato na planilha "Controle de notas".
- **relatorio-atividades-sgf** – gera o Relatório de Atividades SGF do atendimento.

## Programa `emissor_nfse`

Pasta [`emissor_nfse/`](emissor_nfse) – programa local (Flask + Playwright) que lista as notas com status "Emitir" na planilha e preenche o Emissor Nacional. O usuário faz o login e clica em "Emitir". Instruções de uso em [`emissor_nfse/LEIA-ME.txt`](emissor_nfse/LEIA-ME.txt).

### Emissão pela API nacional (em teste)

`emissor_nfse/api_nacional.py` monta a nota (DPS) a partir da mesma planilha, assina com o certificado A1 e envia para a **produção restrita** do Emissor Nacional (ambiente de testes). O certificado e a senha nunca ficam no repositório. Uso e pendências em [`emissor_nfse/LEIA-ME.txt`](emissor_nfse/LEIA-ME.txt).

Não ficam no repositório (ver `.gitignore`): a planilha "Controle de notas", as Cartas Contrato (PDF), os backups e a pasta `perfil_navegador` (sessão do navegador com login) e arquivos de certificado (`.pfx`, `.p12`, `.pem`, `.key`).
