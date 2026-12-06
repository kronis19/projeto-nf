# Projeto NF – Preenchimento automático de NFS-e

Instruções usadas pelo Claude para preencher a NFS-e no **Emissor Nacional (gov.br/nfse)** dos contratos de consultoria/instrutoria prestados pela BR4A ao SEBRAE-RJ, a partir da planilha **"Controle de notas"** e da **Carta Contrato (PDF)**.

O Claude preenche a nota; **o usuário faz o login e clica em "Emitir"**.

## Conteúdo

- [`Instrucoes do Projeto NF.md`](Instrucoes%20do%20Projeto%20NF.md) – objetivo, fontes de dados, mapeamento dos campos, parâmetros fixos, passo a passo e regras.

## Skills relacionadas

- **carta-contrato** – lê a Carta Contrato e lança o contrato na planilha "Controle de notas".
- **relatorio-atividades-sgf** – gera o Relatório de Atividades SGF do atendimento.
