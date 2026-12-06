# Instruções do Projeto NF – Preenchimento automático de NFS-e

## Objetivo
Preencher a NFS-e no **Emissor Nacional (gov.br/nfse)** de cada contrato de consultoria/instrutoria prestado pela BR4A ao SEBRAE-RJ, usando os dados já lançados na planilha **"Controle de notas"** e a **Carta Contrato (PDF)**. Claude preenche a nota; **o usuário faz o login e clica em "Emitir"**.

## Quando usar
O usuário pede para "emitir/preencher a nota" de um contrato (nº RJ…), de um cliente atendido, ou de uma parcela. Se o contrato ainda não estiver na planilha, rodar antes a skill **carta-contrato**.

## Fontes de dados
1. **Controle de notas (Sheet1)** – cabeçalho na linha 2, registros em pares de linhas mescladas (usar a linha ímpar do par). Conferir sempre os nomes dos cabeçalhos antes de usar as letras: A Status | B Contrato | C Valor | D CNPJ | E Cliente | F Unidade | G Analista | H Período | I Hrs | J Local | K Serviço | L Tipo | M Produto | N Deslocamento | O Extra | P Descrição do Serviço.
2. **Carta Contrato (PDF)** – usada para conferir valor, período, parcelas/etapas e dados do tomador. Extrair só os campos necessários (pdfplumber), sem imprimir o texto todo.

## Mapeamento para o Emissor Nacional
| Campo da NFS-e | Origem |
|---|---|
| Emitente (prestador) | BR4A – já vem do login; só conferir |
| Tomador – CNPJ | Coluna D (CNPJ do SEBRAE-RJ) |
| Tomador – nome/endereço | Preenchimento automático pelo CNPJ; conferir com a Carta Contrato |
| Data de competência | Último dia do período da coluna H (ou da parcela), salvo instrução do usuário |
| Município de incidência do ISS | Parâmetro fixo (ver abaixo) |
| Código de tributação nacional | Parâmetro fixo conforme coluna K (Consultoria ou Instrutoria) |
| Código NBS | Parâmetro fixo conforme coluna K |
| Descrição do serviço | Texto exibido na coluna P, sem alterações |
| Valor do serviço | Coluna C (ou valor da parcela na Carta Contrato) |
| Retenções (ISS, IR, PIS/COFINS/CSLL) | Parâmetros fixos |
| IBS/CBS | Conforme regime tributário da BR4A (parâmetro fixo) |

## Parâmetros fixos (preencher uma vez e manter aqui)
- Regime tributário da BR4A: ________ (Simples Nacional / Lucro Presumido)
- Município de incidência do ISS: ________
- Código de tributação nacional – Consultoria: ________ | Instrutoria: ________
- Código NBS – Consultoria: ________ | Instrutoria: ________
- Retenções aplicáveis ao SEBRAE-RJ como tomador: ISS ____ | IR ____ | PIS/COFINS/CSLL ____
- Informar IBS/CBS? ________
- E-mail do tomador para envio da nota: ________
- Onde registrar a nota emitida na planilha (coluna/nota): ________

Enquanto um parâmetro estiver em branco, Claude pergunta ao usuário antes de preencher aquele campo e sugere gravar a resposta aqui. Não inventar códigos nem alíquotas; na dúvida, orientar a confirmar com o contador.

## Passo a passo
1. **Identificar o contrato** na planilha (coluna B, ou nome do cliente na coluna P). Se houver mais de um candidato, mostrar contrato, período e produto e perguntar qual. Se a coluna A indicar que a nota já foi emitida, avisar e perguntar antes de seguir.
2. **Conferir com a Carta Contrato**: valor total, período e se há **parcelas/etapas**. Contrato em parcelas = uma NFS-e por parcela, com valor e competência da parcela; perguntar qual parcela se o usuário não disser.
3. **Mostrar o resumo da nota** antes de abrir o portal: tomador, competência, códigos, valor, retenções e a descrição completa. Esperar o "ok" do usuário.
4. **Abrir o Emissor Nacional** no navegador integrado (www.nfse.gov.br/EmissorNacional). O **login (gov.br ou certificado digital) é sempre feito pelo usuário** – Claude nunca digita senha nem código.
5. **Preencher a DPS** etapa por etapa (Pessoas → Serviço → Valores → Tributação) com o mapeamento acima. Conferir cada tela antes de avançar.
6. **Parar na tela final** com a prévia da nota e pedir a confirmação explícita do usuário. "Emitir" é irreversível: só clicar depois de um "sim" claro na conversa, ou deixar o clique para o usuário.
7. **Registrar**: anotar número da NFS-e, chave de acesso e data de emissão; atualizar a planilha no local definido nos parâmetros (sem criar colunas novas sem perguntar). Baixar o PDF/XML da nota apenas com autorização do usuário.
8. **Relatar**: contrato, parcela, valor, número da nota e quais campos foram assumidos.

## Regras
- Valor, CNPJ e descrição nunca são digitados "de memória": sempre vêm da planilha ou da Carta Contrato.
- Divergência entre planilha e Carta Contrato (valor, período, CNPJ) → parar e mostrar a diferença ao usuário.
- Não emitir nota duplicada para o mesmo contrato/parcela.
- Escrever em português, de forma objetiva.
