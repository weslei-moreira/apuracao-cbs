# Apuração CBS — guia do usuário

Programa local, para Windows, que ajuda entidades a acompanhar a **apuração assistida da CBS** da Receita Federal: consulta débitos, créditos, pagamentos e recolhimentos, gera o DARF, compara com a contabilidade e simula cenários de anulação de crédito. É um projeto independente; não é produto da Receita Federal.

## O que ele faz e o que não faz

| Faz | Não faz |
|---|---|
| Consulta a API da Receita (débitos, créditos, pagamentos, recolhimentos) | Não cobre o **IBS** (a API é só de CBS) |
| Gera o DARF do PCONT (como contribuinte) e do RAD (como adquirente) | **Não paga** nada: o pagamento é feito por você |
| Importa a contabilidade por arquivo (CSV ou planilha) e o cadastro de entidades pelo Databricks | Não lê o ACSnet nem outros sistemas direto |
| Concilia Receita x contabilidade por mês e por filial | Não substitui a apuração oficial |
| Simula os cenários A, A2, B e B2 | Não decide a tese tributária: você define os parâmetros com o jurídico |

## Antes de começar

- Windows 10 ou 11, 64 bits. Não precisa instalar nada.
- Uma **credencial da Receita** (ID e Secret): serviço "Gerar Credencial de Acesso para API", no Portal Serviços da Receita Federal ou em consumo.tributos.gov.br. Quem gerou a credencial antes de 28/10/2026 precisa gerar outra.
- O **CNPJ base** (8 primeiros dígitos) da entidade.

## Abrir o programa

1. Extraia **toda** a pasta do `.zip` (não rode de dentro do zip).
2. Dê dois cliques em `ApuracaoCBS.exe`. Abre uma janela preta e, depois, o navegador.
3. Para encerrar, feche a janela preta. Se você abrir o programa de novo sem fechar, o anterior termina o que estiver fazendo e fecha sozinho (pode levar até 90 segundos). A aba antiga do navegador deixa de funcionar: use a nova.

Se o Windows mostrar "O Windows protegeu seu computador" (o programa não tem assinatura digital), clique em **Mais informações** e **Executar assim mesmo**, depois de conferir a origem do arquivo **e o código SHA-256** informado por quem o enviou (no PowerShell: `Get-FileHash ApuracaoCBS.exe -Algorithm SHA256`).

A janela preta mostra um endereço com uma **chave desta execução**. Só o navegador aberto por ela consegue usar a tela; **não compartilhe esse endereço**. Não use o programa em servidor de terminal compartilhado (RDS/Citrix), nem com a pasta de dados em rede ou no OneDrive.

## Primeiros passos (nesta ordem)

1. **Configuração.** Escolha o ambiente — comece pela **Produção restrita (testes)** —, informe o CNPJ base, o ID e o Secret e clique em **Salvar** e em **Testar conexão**. A mensagem diz se a Receita aceitou o Secret no cabeçalho ou no corpo da requisição. O Secret fica no Cofre de Credenciais do Windows e nunca é mostrado de volta.
2. **Importar.** Baixe o modelo e o exemplo de cada tabela, exporte os dados da sua contabilidade nesse formato e envie. Enquanto houver erro, nada é gravado. Reimportar um mês já importado pede confirmação ("Substituir").
   - **Matrizes (opcional, para o Databricks).** Ainda em **Configuração**, cadastre cada matriz do grupo: **código da entidade**, **raiz do CNPJ** (8 dígitos) e **acrônimo**. Na importação você escolhe a matriz, e só entram os CNPJs da raiz dela. O programa confere se o código tem mesmo aquela raiz na tabela e avisa se não tiver.
   - **Entidades pelo Databricks (opcional).** Em **Configuração**, na parte Databricks, informe o endereço do workspace, o SQL warehouse e o **seu token pessoal** (ou ID e Secret) e teste. Depois, em **Importar › direto do Databricks**, escolha o catálogo, a tabela e as colunas, clique em **Conferir** e em **Importar**. Depois da primeira importação, a tela abre direto na última tabela, com as colunas guardadas. O programa junta as linhas repetidas do mesmo CNPJ e sugere tipo e "vende". CNPJ já cadastrado só muda se você marcar a opção, e mesmo assim só no nome e na situação.
   - **Explorar o Databricks (avançado, vem desligado).** Em **Configuração › Databricks › Opções avançadas**, ligue o explorador. Ele testa a leitura e mostra só os catálogos e as tabelas que a sua credencial consegue ler, procura por nome ou coluna, conta as linhas das tabelas quando você pede (nunca sozinho, porque cada contagem lê a tabela inteira no SQL warehouse) e mostra até 50 linhas. Na lista de tabelas, o botão **contar** de cada linha conta aquela tabela e **Contar as linhas das N à mostra** conta as que estão visíveis depois do filtro (use o filtro pelo nome para escolher quais). O filtro **Mostrar** separa as vazias, as com dados, as ainda não verificadas e as sem acesso, e **Tabelas vazias** (no alto da tela) junta num lugar só as vazias já verificadas. Na página de uma tabela há o campo **Consulta SQL**, com consultas prontas: as primeiras linhas, o percentual de preenchimento de cada coluna (para ver se a tabela está completa) e as linhas por mês. O campo só aceita **leitura** (SELECT ou WITH, uma consulta por vez, até 500 linhas na tela); o programa recusa qualquer outra coisa antes de enviar ao Databricks. O que fica guardado neste computador é só a situação de cada tabela, a quantidade de linhas e a data de cada teste e contagem (é uma foto: refaça quando precisar). A consulta digitada e as linhas que ela devolve não são gravadas. A coluna **Dados** mostra quando cada tabela foi verificada. Use **Verificar de novo** se o seu acesso mudar ou para saber se as vazias receberam dados: o botão testa o que está à mostra pelos filtros e, enquanto houver tabela não verificada, testa essas e as vazias. **Gerar PDF** (botão no alto das listas e da página de uma tabela) abre a impressão do navegador: escolha **Salvar como PDF** e envie o arquivo. O PDF leva só o que está na tela, com os filtros aplicados, a data e a hora; a consulta SQL, a amostra de linhas e os botões ficam de fora. A busca "Procurar em todos os catálogos" também acha pelo nome do esquema ou do catálogo, e a lista de catálogos tem filtro pelo nome. Contar linhas de uma tabela muito grande pode passar de 50 segundos; nesse caso a tabela continua marcada como "tem dados" e a contagem aparece como "não deu para contar".
3. **Estabelecimentos.** Marque quais CNPJs **vendem** (com atividade comercial) e quais não vendem, e o enquadramento de imunidade de cada um (colunas da tabela; clique em **Salvar** na linha). O tipo **assistencia** é para assistência social. Unidade sem CNPJ próprio não aparece: as notas dela ficam no CNPJ em que foram emitidas.
4. **Consultas.** Abra as consultas na Receita. Cada consulta gasta uma da cota do dia; o programa pede confirmação.
5. **Conciliação.** Compare o que a Receita apurou com o que a contabilidade lançou.
6. **Simulador.** Troque os parâmetros de exemplo pelos que o jurídico definir, salve e compare os quatro cenários. Baixe a planilha para levar à decisão.
7. **DARF.** Gere o PCONT ou o RAD quando for pagar.

## Limites da Receita que o programa respeita

- **4 consultas por dia, por API e por credencial** (débitos, créditos, pagamentos e recolhimentos). A cota zera à meia-noite. O programa nunca repete sozinho uma consulta recusada.
- **2 tokens por hora.** O programa guarda o token e reaproveita.
- O processamento de uma consulta pode levar **até 4 horas**; a tela atualiza sozinha.
- Cada arquivo traz só o que **mudou nos últimos 8 dias**. Consulte **pelo menos uma vez por semana** para os meses ficarem completos; a tela de Conciliação mostra a data da última consulta de cada API.
- O link de download vale 48 horas. O programa baixa e guarda o arquivo na hora.

## Onde ficam os dados

- Dados e arquivos baixados: `%LOCALAPPDATA%\apuracao-cbs` (cole isso na barra do Explorador de Arquivos).
- Para fazer **cópia de segurança**, copie essa pasta com o programa fechado.
- Nada sai do computador, a não ser as chamadas à Receita e, se você configurar, as consultas ao Databricks (que recebe só o CNPJ base, os nomes de catálogo, tabela e coluna e, no explorador, o texto que você procurar e a consulta SQL que você digitar). O servidor local só responde neste computador e só a quem tem a chave da execução (o navegador que o programa abriu). Não coloque a pasta de dados em rede nem no OneDrive: isso arrisca corromper o banco e tira os dados do computador.

## Se algo não funcionar

Abra um Prompt de Comando na pasta do programa e rode `ApuracaoCBS.exe --diagnostico`. Ele confere as telas, os formatos da Receita, as dependências, os certificados, o Cofre de Credenciais, o aplicativo e a pasta de dados. Outras opções: `--versao`, `--porta 8800`, `--sem-navegador`, `--pasta-dados "C:\caminho"`.

| Sintoma | O que fazer |
|---|---|
| "A Receita recusou o ID e o Secret" | Confira o ambiente (restrita x produção), o ID e o Secret; gere nova credencial se for anterior a 28/10/2026 |
| "Limite da Receita atingido (2 tokens por hora)" | Espere e tente de novo |
| "A cota de hoje desta consulta acabou" | Ela zera à meia-noite |
| Pedido de DARF em "INCERTA" | A resposta não chegou: **confira no portal** se o DARF foi gerado; se não foi, use "Liberar pedido" |
| O antivírus bloqueou o programa | Peça à TI para liberar pelo **SHA-256** do `ApuracaoCBS.exe` (e não pela pasta inteira); o programa não tem assinatura digital |
| "Testar conexão" falha só nesta rede | Rede com proxy que inspeciona o tráfego (HTTPS): o programa usa os certificados próprios e não os do Windows. Teste em outra rede ou fale com a TI |
| A tela mostra "Acesso negado" | Abra o programa de novo e use o navegador que ele abre (ou o endereço mostrado na janela preta) |
| A porta já está em uso | Rode com `--porta` e outro número |

## Cuidados

- Os cálculos do simulador são **simulação**. As teses (tributar ou imunidade das vendas, leitura dos livros, critério de rateio) e as premissas são decisão sua, com o jurídico.
- A conexão com a Receita real só foi validada em testes simulados. Use primeiro o ambiente de **Produção restrita** e confira os resultados antes de depender deles.
- Não envie credenciais nem dados da entidade por e-mail, chat ou para este repositório.
