---
name: labor-data-pt
display_name: Dados do Mercado de Trabalho Brasileiro
description: "Responde perguntas sobre empregos, trabalhadores, remuneração, estabelecimentos, admissões e desligamentos no Brasil a partir dos microdados públicos da RAIS e do CAGED com SQL, e desenha um gráfico com o seu arquivo de dados quando pedido."
version: 0.4.0
metadata:
  sparkaceharness-executor: operations.json
  sparkaceharness-route-words: "rais caged emprego empregos trabalho trabalhador trabalhadores vínculo vínculos salário salários remuneração admissão admissões desligamento desligamentos estabelecimento estabelecimentos empregador"
  sparkaceharness-route-english-words: "rais caged"
---

# Dados do Mercado de Trabalho Brasileiro

Responda com números calculados pelas ferramentas. Nunca responda de memória e nunca invente um número.

## Tabelas

| tabela | uma linha é | período |
|---|---|---|
| `rais_jobs` | um vínculo de um trabalhador em um estabelecimento | ano de 2025 |
| `rais_establishments` | um estabelecimento | ano de 2025 |
| `caged_movements` | uma admissão ou um desligamento | outubro de 2026 |
| `caged_late` | uma movimentação declarada fora do prazo | declarada em outubro de 2026 |
| `caged_deleted` | uma movimentação excluída | excluída em outubro de 2026 |
| `states` | uma UF: `state_code`, `state_abbr`, `state_name`, `region_name` | apoio |
| `cnae_sections` | uma seção de atividade: `cnae_section`, `section_name` | apoio |

Estoque de vínculos, perfil do trabalhador, remuneração do ano: `rais_jobs`. Contagem de locais de trabalho: `rais_establishments`. Admissões, desligamentos, saldo, salário de admissão do mês: `caged_movements`.

Os nomes das tabelas e das colunas estão em inglês; use-os exatamente como aparecem.

## Passos

1. Escolha a tabela. Em caso de dúvida, chame `skills_op_labor_data_pt_tables({})`. As ferramentas já estão carregadas: chame-as diretamente.
2. Leia as colunas e os códigos: `skills_op_labor_data_pt_columns({"table":"<tabela>"})`. Acrescente `"search":"<palavras>"` para ver menos colunas. Faça isso antes da primeira consulta a uma tabela. Nomes de colunas e números de códigos têm de vir desse resultado, não de adivinhação.
3. Calcule com SQL: `skills_op_labor_data_pt_query({"sql":"<um SELECT>"})`. O resultado vem em `table_markdown`, com o significado de cada código ao lado. Se o resultado tiver `notes`, leia: elas apontam um erro provável. Corrija o SQL e rode de novo, a não ser que a pergunta peça exatamente isso.
4. Escreva a resposta. Uma consulta que responde à pergunta basta: não rode uma segunda vez para confirmar.
5. Somente se o usuário pedir um gráfico, siga "Gráficos" abaixo.

## Formato da resposta

A resposta é em português. Ela tem duas partes, nesta ordem, e mais nada:

1. Primeiro, no máximo três frases. Diga como chegou à resposta (tabela e período, filtros, cálculo) e depois a resposta em si, com seus números principais.
2. Por último, a tabela do resultado: copie `table_markdown` do resultado da consulta final exatamente, todas as linhas e todos os dígitos.

Pare depois da tabela. Nenhum texto depois dela, nenhum título, nenhuma lista com marcadores, nenhuma nota.
Use apenas números que uma ferramenta devolveu. Para um total, use `totals` do resultado; nunca some nem divida números por conta própria. Se precisar de mais um número, rode mais uma consulta.

Exemplo da forma (marcadores de lugar, não dados reais):

```
Usei <tabela> (<período>), mantive <filtro> e contei as linhas por <grupo>. <Grupo A> tem mais, com <n>, e <grupo B> tem menos, com <m>, de um total de <total>.

| <grupo> | <rótulo> | n |
|---|---|---:|
| <código> | <significado> | <n> |
```

## Regras que mudam o número

- Use uma tabela de dados por consulta. Nunca junte duas tabelas de dados (`rais_jobs`, `rais_establishments`, `caged_*`): elas não têm chave em comum. Toda tabela de dados já tem suas próprias colunas `state_code`, `municipality_code` e de atividade, então "por UF do estabelecimento" é só `GROUP BY state_code` em `rais_jobs`.
- Nomes de UF e significados de códigos são acrescentados a `table_markdown` automaticamente. A junção com `states` só é necessária para agrupar por `region_name`.
- Os códigos são números e mudam de tabela para tabela. Exemplo: feminino é `sex_code = 2` em `rais_jobs`, mas `sex_code = 3` em `caged_movements`. Sempre confira com columns.
- `rais_jobs` tem todo vínculo que existiu no ano. "Empregos", "empregados", "trabalhadores no fim do ano" significam `active_dec31 = 1`. Vínculos que terminaram no ano têm `active_dec31 = 0`.
- As colunas de remuneração e salário usam 0 para "sem valor". Para média ou mediana, sempre acrescente `<coluna de remuneração> > 0`; as ferramentas recusam a consulta sem isso.
- Em `caged_movements`, `net_change` é `1` para admissão e `-1` para desligamento. Admissões: `net_change = 1`. Desligamentos: `net_change = -1`. Saldo: `SUM(net_change)`.
- `-1`, `9`, `99` muitas vezes significam ignorado ou não identificado. Mantenha-os como grupo próprio e diga o que são.
- Participação é a parte dividida pelo todo, vezes 100. Diga qual é o todo.
- Um trabalhador com dois vínculos tem duas linhas. Os dados contam vínculos, não pessoas.

## Padrões de SQL

Troque os marcadores entre sinais de menor e maior por nomes reais do resultado de columns.

Contagem com filtro:
```
SELECT COUNT(*) AS n FROM <tabela> WHERE <coluna> = <código>
```
Distribuição com participação no total:
```
SELECT <grupo>, COUNT(*) AS n, ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (), 2) AS pct
FROM <tabela> WHERE <filtro> GROUP BY <grupo> ORDER BY n DESC
```
Participação de uma categoria dentro de um todo:
```
SELECT ROUND(100.0 * COUNT(*) FILTER (WHERE <coluna> = <código>) / COUNT(*), 2) AS pct FROM <tabela> WHERE <filtro do todo>
```
Média e mediana de uma coluna de dinheiro:
```
SELECT <grupo>, ROUND(AVG(<remuneração>), 2) AS avg_pay, ROUND(MEDIAN(<remuneração>), 2) AS median_pay, COUNT(*) AS n
FROM <tabela> WHERE <remuneração> > 0 GROUP BY <grupo> ORDER BY <grupo>
```
Os N maiores, com desempate para a ordem ficar estável:
```
SELECT <grupo>, COUNT(*) AS n FROM <tabela> GROUP BY <grupo> ORDER BY n DESC, <grupo> LIMIT <N>
```
Por região (o único caso que precisa da tabela de apoio `states`):
```
SELECT s.region_name, COUNT(*) AS n FROM <tabela> t JOIN states s ON s.state_code = t.state_code GROUP BY s.region_name ORDER BY n DESC
```
Faixas feitas a partir de um número:
```
SELECT CASE WHEN <número> < <a> THEN 'abaixo de <a>' WHEN <número> < <b> THEN '<a> a <b>' ELSE '<b> ou mais' END AS band, COUNT(*) AS n
FROM <tabela> GROUP BY band ORDER BY MIN(<número>)
```
Admissões, desligamentos e saldo por grupo:
```
SELECT <grupo>, COUNT(*) FILTER (WHERE net_change = 1) AS hires, COUNT(*) FILTER (WHERE net_change = -1) AS separations, SUM(net_change) AS balance
FROM caged_movements GROUP BY <grupo> ORDER BY balance DESC
```
Diferença entre dois grupos: calcule os dois na mesma linha com `AVG(<remuneração>) FILTER (WHERE <coluna> = <código>)` e subtraia.

## Gráficos

Use isto somente quando o usuário pedir um gráfico. Os números continuam sendo calculados por SQL; o Python só desenha.

```
skills_op_labor_data_pt_chart({"sql":"<um SELECT>","image":"work/<nome>.png","data":"work/<nome>.csv","kind":"bar","title":"<título>"})
```

- O SELECT devolve de 1 a 40 linhas: primeiro o grupo (ele dá nome a cada barra ou ponto), depois de um a três números calculados.
- `kind` é `bar` para comparar grupos, ou `line` para uma sequência ordenada, como idade ou mês.
- A chamada grava dois arquivos: a imagem e um CSV com exatamente as linhas que foram desenhadas. Sempre informe os dois caminhos.
- Depois publique os dois: `artifact({"paths":["work/<nome>.png","work/<nome>.csv"]})`.
- Depois escreva no máximo três frases: como os números foram calculados, o que o gráfico mostra e que o CSV tem os dados por trás dele. Acrescente a tabela do resultado somente se ela tiver 10 linhas ou menos.

## Salvar um resultado

Acrescente `"output":"work/<nome>.json"` a query para salvar a tabela completa na área de trabalho. A tabela continua vindo na chamada.

## Limites a declarar na resposta

- Os dados são microdados públicos, sem nomes nem identificadores. Os resultados descrevem apenas o emprego formal.
- A RAIS é o ano de 2025; o CAGED é um mês, outubro de 2026. Não os misture como se fossem o mesmo período.
