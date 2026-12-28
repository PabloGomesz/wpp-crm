# Instalar na VPS com o Easypanel

Use uma VPS com pelo menos 4 GB de memória (8 GB é o recomendado). O exemplo usa `conversas.seudominio.com.br`.
Precisa ser um subdomínio do **mesmo domínio do CRM**; os servidores podem ser de provedores diferentes.

## 1. Domínio
No DNS do domínio, crie um registro **A**: nome `conversas`, valor = IP da VPS.

## 2. Variáveis
No seu computador, na pasta do projeto:

```bash
./scripts/gerar_env.sh conversas.seudominio.com.br https://crm.seudominio.com.br
```

Guarde o resultado num gerenciador de senhas. Gere **uma vez só**: trocar a senha do banco depois impede o
sistema de abrir os dados.

## 3. Serviço no Easypanel
1. Crie um projeto (ex.: `crm`) e, nele, um serviço do tipo **Compose** (ex.: `conversas`).
2. Em **Source**, escolha **Git**: URL `git@github.com:PabloGomesz/wpp-crm.git`, branch `main`,
   Build Path `/`, Docker Compose File `docker-compose.yml`.
3. Copie a chave SSH que o Easypanel mostra. No GitHub, abra o repositório > **Settings > Deploy keys >
   Add deploy key**, cole e **não** marque "Allow write access".
4. Em **Environment**, apague o que estiver lá, cole as variáveis do passo 2 e deixe **Create .env file** marcado.
5. Em **Domains**, adicione `conversas.seudominio.com.br` com HTTPS, serviço `conversas-web`, porta `8000`.
   Não crie domínio para os outros serviços.
6. Clique em **Deploy**. A primeira vez demora alguns minutos.

## 4. Conferir
1. Abra `https://conversas.seudominio.com.br/login/` e entre com `ADMIN_USUARIO` e `ADMIN_SENHA`.
2. Clique em **Conectar** e leia o QR code. Se o número estava ligado ao CRM em outro computador, desconecte lá antes.
3. Mande uma mensagem de outro celular: ela deve aparecer no painel em segundos.

Se algo falhar, veja os **Logs** do serviço no Easypanel.

## 5. Ligar o CRM em PHP
Siga [integracao_php/LEIA-ME.md](integracao_php/LEIA-ME.md). O `CONVERSAS_SEGREDO` é o `CRM_SEGREDO` do passo 2.

## Atualizar
Depois de um `git push`, clique em **Deploy** de novo.

## Cuidados
- **Não apague o serviço nem os volumes** `db`, `midia` e `openwa`: neles estão as conversas, os arquivos e a
  conexão dos números.
- **Backup:** pela documentação, o backup de volumes do Easypanel é para serviços App e Box, não Compose.
  Use o backup da própria VPS até haver um específico.
