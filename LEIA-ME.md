# apuracao-cbs

Programa local (Windows) para a apuração assistida da CBS: consulta à API da Receita Federal, conciliação com a contabilidade e simulação de anulação de crédito por filial.

Estado: em construção (etapa 1: cliente da API e tela de configuração). Projeto independente; não é produto da Receita Federal.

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
