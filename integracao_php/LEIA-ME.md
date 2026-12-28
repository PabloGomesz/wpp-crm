# Ligar o CRM às conversas de WhatsApp

Quem está logado no CRM entra nas conversas sem digitar outra senha.

| | Endereço | Onde fica |
|---|---|---|
| CRM (PHP) | `https://crm.jaeducacao.com.br` | Kangaro |
| Conversas (Django) | `https://conversas.jaeducacao.com.br` | VPS da Hostinger, pelo Easypanel |

Os dois precisam continuar dentro de `jaeducacao.com.br` e com HTTPS. Em domínios diferentes, o navegador
bloqueia o login.

## Antes de começar

`https://conversas.jaeducacao.com.br/login/` precisa abrir com cadeado. Se ainda não abre, termine primeiro o
[INSTALACAO.md](../INSTALACAO.md).

Tenha em mãos o valor de `CRM_SEGREDO`, que está nas variáveis do serviço no Easypanel (**Environment**). Ele
permite entrar como qualquer usuário: não mande por mensagem nem coloque em arquivo `.js`.

## Instalar

Tudo na pasta do CRM, na Kangaro:

1. **Baixe uma cópia do `api.php`, do `config.php` e da página do CRM.** Para desfazer, é só devolvê-los.
2. **`config.php`:** acrescente no final (antes do `?>`, se houver):

   ```php
   define('CONVERSAS_URL', 'https://conversas.jaeducacao.com.br'); // sem barra no final
   define('CONVERSAS_SEGREDO', 'cole aqui o valor de CRM_SEGREDO');
   ```

3. **`api.php`:** cole o conteúdo de `bloco_api.php`, sem a linha `<?php`, logo depois da linha que começa com
   `if ($a === 'me')`.
4. **`conversas.js`:** envie para a mesma pasta do `api.php`.
5. **Página do CRM:** carregue o arquivo antes do código da tela:
   `<script src="conversas.js"></script>`

## Conferir

Entre no CRM, aperte F12, abra o **Console** e rode:

```js
await Conversas.entrar()
```

Deve aparecer o seu nome e o seu papel. Se aparecer um erro:

| Mensagem | O que fazer |
|---|---|
| `As conversas ainda não foram configuradas no config.php.` | Refaça o passo 2; o segredo tem pelo menos 32 caracteres |
| `Passe inválido.` | `CONVERSAS_SEGREDO` e `CRM_SEGREDO` estão diferentes |
| `Passe vencido...` | O relógio de um dos servidores está errado |
| `O login pelo CRM não está configurado neste servidor.` | Falta `CRM_SEGREDO` no Easypanel; depois de pôr, clique em **Deploy** |
| `Troque a senha provisória antes de abrir as conversas.` | Troque a senha desse usuário no CRM |
| `Failed to fetch` ou aviso de CORS | `CRM_ORIGENS` precisa ser exatamente `https://crm.jaeducacao.com.br`, e as conversas precisam estar no ar |
| `Ação desconhecida.` | O bloco do passo 3 não está no `api.php` |
| `Conversas is not defined` | A página não carregou o `conversas.js` (passos 4 e 5) |
| Entra, mas depois tudo responde 401 | O navegador não guardou o login: confira se os dois endereços usam HTTPS |

## Usar na tela

```js
const eu = await Conversas.entrar();                    // {id, nome, papel: 'gestor' ou 'atendente'}
const lista = await Conversas.api('conversas/');        // lista.results
const m = await Conversas.api(`conversas/${id}/mensagens/`);
await Conversas.api(`conversas/${id}/mensagens/`, 'POST', {texto: 'Olá!'});

img.src = Conversas.endereco(conversa.contato.foto);    // foto pode ser null
img.src = Conversas.endereco(mensagem.arquivo.url);

Conversas.ouvir({                                       // tempo real
  conectou() { /* recarregue a lista e a conversa aberta */ },
  conversas(ids) { /* estas conversas mudaram: busque de novo */ },
  canais() { /* algum número conectou ou caiu */ },
  caiu() { /* mostre "reconectando" */ },
});

// Botão "Criar lead com esta conversa". pipe, stage e d são os mesmos que a tela já usa.
await Conversas.criarLead(conversa, {pipe: '...', stage: '...', d: {nome: conversa.contato.nome, whats: '...'}});

await Conversas.sair();                                 // antes de api.php?a=logout
```

Os erros trazem `erro.message`, pronta para mostrar, e `erro.status`. As outras rotas estão no `README.md`.

O telefone da conversa vem só com números e com o 55 (`5511987654321`). Em `whats`, use o mesmo formato que a
tela já grava. Se for diferente, o CRM não percebe que o lead já existe.

## Quem vê o quê

| Papel no CRM | Nas conversas |
|---|---|
| `admin`, `lider` | Gestor: vê todas |
| `sdr`, `closer`, `cs`, `financeiro` | Atendente: responde só as suas e lê as dos leads que cuida |

O histórico de um lead, com as conversas de todos os atendentes:

```js
const h = await Conversas.api(`conversas/?lead=${lead.id}`);  // h.results
// somente_leitura: true → esconda o campo de resposta, as etiquetas e o botão de arquivar
```

Só entram as conversas ligadas ao lead (`Conversas.criarLead` faz essa ligação). Cuida do lead quem tem o nome,
igual ao do cadastro de usuários, em um dos campos listados em `$campos`, no começo do bloco do `api.php`.
Se o nome do usuário mudar no CRM, os leads antigos continuam com o nome anterior e deixam de contar. Se dois
usuários tiverem o mesmo nome, nenhum dos dois recebe essa leitura.

Um lead novo passa a valer na próxima entrada: chame `Conversas.entrar()` para atualizar na hora.

Quem for desativado ou mudar de papel no CRM perde o acesso antigo em até 30 minutos.
