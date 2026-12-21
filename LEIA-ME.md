# apuracao-cbs

Programa local (Windows) para a apuração assistida da CBS: consulta à API da Receita Federal, conciliação com a contabilidade e simulação de anulação de crédito por filial.

Estado: versão 0.1.0, ainda **não validada contra a Receita real** (só contra um servidor simulado). Projeto independente; não é produto da Receita Federal. Guia para quem vai usar: [`docs/GUIA-DO-USUARIO.md`](docs/GUIA-DO-USUARIO.md).

**Não coloque credenciais nem dados reais neste repositório.** O ID e o Secret ficam no Cofre do Windows, digitados na tela de configuração.

Schemas oficiais da Receita usados como referência: `referencia/schemas/`.

## Como rodar e testar a conexão com a Receita (produção restrita)

Requisitos: Windows, Python 3.12 ou mais novo, e uma credencial gerada em "Gerar Credencial de Acesso para API" (Portal Serviços da Receita Federal ou consumo.tributos.gov.br).

1. Baixe o projeto e abra o PowerShell na pasta dele.
2. Crie o ambiente e instale (uma vez só):

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -e .
   ```

3. Inicie o programa. O navegador abre sozinho em `http://127.0.0.1:<porta>/`:

   ```powershell
   .\.venv\Scripts\python.exe -m apuracao_cbs
   ```

4. Na tela, escolha **Produção restrita (testes)**, informe o **CNPJ base** (8 dígitos), o **ID** e o **Secret**, e clique em **Salvar**. O Secret vai para o Cofre do Windows e nunca é mostrado de volta.
5. Clique em **Testar conexão**. Resultados possíveis:
   - "Conexão confirmada… Secret aceito no cabeçalho Basic" (ou "no corpo do formulário"): a Receita emitiu o token.
   - "A Receita recusou o ID e o Secret": confira o ambiente, o ID e o Secret. Quem gerou a credencial antes de 28/10/2026 precisa gerar outra.
   - "Limite da Receita atingido": a Receita permite 2 tokens por hora; aguarde.
6. Para encerrar, feche a janela do PowerShell (ou Ctrl+C).

Testes automáticos (não usam a rede nem credencial real):

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[teste]"
.\.venv\Scripts\python.exe -m pytest -q
```

## Importar a contabilidade

O cadastro de `estabelecimentos` pode vir direto do **Databricks** (ver abaixo). As demais tabelas vêm de arquivo: exporte da sua contabilidade para os formatos de `modelos-importacao/` (CSV com `;` ou uma planilha `.xlsx` com uma aba por tabela) e envie na página **Importar**:

| Tabela | Para quê |
|---|---|
| `estabelecimentos` | Cadastro dos CNPJs: tipo, se vende (S/N) e enquadramento de imunidade |
| `operacoes_saida` | Vendas e receitas por CNPJ, mês e natureza |
| `compras_creditaveis` | Compras com chance de crédito, por CNPJ, mês e categoria |
| `lancamentos_cbs` | Débitos, créditos, pagamentos e estornos de CBS na contabilidade |

Cada tabela tem modelo em branco e exemplo fictício (os CNPJs dos exemplos são inventados, mas têm dígitos verificadores válidos, porque o importador os confere). Enquanto houver erro, nada é gravado; reimportar um mês já importado pede confirmação.

### Entidades pelo Databricks (opcional)

Em **Configuração**, informe o endereço do workspace, o SQL warehouse e a credencial de quem usa: **token pessoal** ou **ID + Secret** de um service principal. O token ou o Secret fica no Cofre do Windows; endereço e warehouse ficam em `databricks.json`, na pasta de dados. Cadastre as **matrizes** (código da entidade, raiz do CNPJ e acrônimo) na mesma tela. Em **Importar › direto do Databricks**, escolha a matriz, o catálogo, a tabela e as colunas (nas vezes seguintes a tela abre na última tabela usada), confira a prévia e importe. O programa só monta `SELECT` e só grava os CNPJs da raiz configurada.

## Gerar o pacote `.exe` (para distribuir)

Requisitos: Windows, Python 3.12 ou mais novo. Na raiz do projeto:

```powershell
powershell -ExecutionPolicy Bypass -File empacotar\montar-pacote.ps1
```

O script usa o `.venv` do projeto (ou cria um ambiente próprio em `build\venv-empacotar`, sem mexer no Python global), instala as dependências, gera `dist\ApuracaoCBS\` (pasta com o `.exe`, sem arquivo único, para reduzir alarmes de antivírus), roda `ApuracaoCBS.exe --diagnostico` (numa pasta temporária) e só então cria `dist\ApuracaoCBS.zip` e `dist\ApuracaoCBS.zip.sha256` com o SHA-256 do zip e do `.exe`: divulgue esse código junto com o arquivo. Um zip antigo é apagado no início, para nunca sobrar um pacote de outra compilação. O executável não tem assinatura digital; se a sua organização tiver um certificado de assinatura de código, assine `ApuracaoCBS.exe` antes de distribuir.

Opções do programa: `--versao`, `--diagnostico`, `--porta N`, `--sem-navegador`, `--pasta-dados CAMINHO`.
