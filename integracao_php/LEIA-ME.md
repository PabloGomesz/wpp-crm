# Ligar o CRM às conversas de WhatsApp

Quem está logado no CRM entra nas conversas sem digitar outra senha.

## Antes de começar

As conversas rodam em outro servidor, que precisa de um **subdomínio do mesmo domínio do CRM**, com HTTPS.
Exemplo: CRM em `https://crm.seudominio.com.br` e conversas em `https://conversas.seudominio.com.br`.
Em domínios diferentes, o navegador bloqueia o login.

## Instalar

1. **Faça uma cópia do `api.php` atual.**
2. **`api.php`:** cole o conteúdo de `bloco_api.php` (sem a linha `<?php`) logo depois da linha `if ($a === 'me')`.
3. **`conversas.js`:** coloque na mesma pasta do `api.php` e carregue na página, antes do código da tela:
   `<script src="conversas.js"></script>`
4. **`config.php`:** acrescente no final:

   ```php
   define('CONVERSAS_URL', 'https://conversas.seudominio.com.br'); // sem barra no final
   define('CONVERSAS_SEGREDO', 'o mesmo valor de CRM_SEGREDO do servidor de conversas');
   ```

O segredo permite entrar como qualquer usuário: não mande por mensagem nem coloque em arquivo `.js`.

No servidor de conversas, o `.env` recebe `CRM_ORIGENS=https://crm.seudominio.com.br` e `CRM_SEGREDO`.
Para gerar o segredo: `python3 -c "import secrets; print(secrets.token_urlsafe(48))"`.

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
| `sdr`, `closer`, `cs`, `financeiro` | Atendente: vê só as suas |

Quem for desativado ou mudar de papel no CRM perde o acesso antigo em até 30 minutos.
