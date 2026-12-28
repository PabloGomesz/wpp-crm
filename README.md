# Conversas do CRM (backend)

Backend Django das conversas por WhatsApp. O CRM em PHP continua cuidando do resto.

| App | O que faz |
|---|---|
| `core` | Usuários, papéis (atendente e gestor) |
| `canais` | Número de cada atendente, QR code e webhooks. Só `canais/openwa.py` conhece a API do OpenWA |
| `contatos` | Cliente, telefone e ID do lead no CRM |
| `conversas` | Conversas, mensagens, dono, não lidas e arquivadas |
| `painel_teste` | Tela provisória para testar |

## Rodar na sua máquina

Precisa de Python 3.12+, Node 22.19+, git e ffmpeg (áudio gravado).

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env               # preencha SECRET_KEY e OPENWA_API_KEY; use DEBUG=1 e DB_NAME vazio
.venv/bin/python manage.py migrate
.venv/bin/python manage.py createsuperuser
.venv/bin/python manage.py runserver
```

Em outro terminal (a primeira vez baixa e compila o OpenWA, e demora alguns minutos):

```bash
./scripts/openwa_local.sh
```

E, num terceiro, o verificador, que confere a cada minuto se os números estão ativos:

```bash
.venv/bin/python manage.py verificar_canais --continuo
```

Abra <http://localhost:8000>, entre e clique em **Conectar**. Atendentes são criados em `/admin/`.

Testes: `.venv/bin/python manage.py test`

## API

Usa a sessão do Django. `POST`, `PUT`, `PATCH` e `DELETE` exigem o cabeçalho `X-CSRFToken`.

| Rota | Uso |
|---|---|
| `GET /api/eu/`, `GET /api/usuarios/` | Usuário logado; opções de dono |
| `GET /api/canais/` | Números (gestor vê todos). `ativo` é o estado agora; `fora_do_ar` fica `true` após 2 minutos de queda, e é o campo para mostrar o aviso |
| `GET /api/canais/meu/` | Status do meu número e QR code |
| `POST /api/canais/meu/conectar/`, `.../desconectar/` | Vincular ou desvincular |
| `GET /api/conversas/?filtro=&busca=&etiqueta=<id>&page=` | `todas`, `nao_lidas`, `minhas`, `sem_dono`, `arquivadas` |
| `GET /api/conversas/?lead=<id no CRM>` | Todas as conversas do lead, arquivadas também, inclusive as que a pessoa só pode ler (veja abaixo) |
| `POST /api/conversas/` | `{"telefone", "nome"}` abre conversa nova |
| `PATCH /api/conversas/<id>/` | `{"arquivada", "dono", "crm_lead_id"}` (dono: só gestor) |
| `GET /api/conversas/<id>/mensagens/?antes_de=<id>` | 50 por vez, da mais recente para trás |
| `POST /api/conversas/<id>/mensagens/` | `{"texto", "citada"}` envia; `citada` é o `id` da mensagem respondida (opcional, vale também em `arquivos/`) |
| `GET /api/eventos/` | Tempo real, para usar com `EventSource`: veja abaixo |
| `POST /api/conversas/<id>/arquivos/` | Formulário `multipart`: `arquivo` (até 16 MB), `texto` (legenda), `voz=true` para mensagem de voz |
| `GET /api/armazenamento/` | Só gestor: `nivel` do disco (`ok`, `aviso` ou `critico`), `livre`, `total` e `arquivos`, em bytes |
| `GET /api/contatos/<id>/foto/` | Foto do contato. Use o endereço que vem em `contato.foto` na conversa (`null` se não houver) |
| `GET /api/mensagens/<id>/arquivo/` | Exibe o arquivo; com `?baixar=1`, baixa |
| `GET /api/etiquetas/` | Etiquetas da equipe: `id`, `nome`, `cor` e em quantas `conversas` visíveis estão |
| `POST /api/etiquetas/`, `PATCH` e `DELETE /api/etiquetas/<id>/` | `{"nome", "cor"}` (só gestor) |
| `PUT` e `DELETE /api/conversas/<id>/etiquetas/<etiqueta>/` | Marca e desmarca; devolve a conversa |
| `POST /api/conversas/<id>/lida/` | Zera as não lidas |

### Login pelo CRM em PHP

O navegador pede ao CRM um passe assinado que vale 1 minuto e o troca em `POST /api/entrar/` por uma sessão
de 30 minutos. `admin` e `lider` entram como gestor; os outros papéis, como atendente. O usuário é criado no
primeiro acesso. Sem sessão a API responde 401; sem permissão, 403.

O passe pode trazer `leads`, a lista dos IDs dos leads que a pessoa cuida no CRM (pré-venda, closer ou CS).
Ela passa a **ler** as conversas desses leads atendidas por outra pessoa, para ter o contexto, mas não
responde, não etiqueta, não arquiva e não zera as não lidas delas (403). Essas conversas aparecem só em
`?lead=`, com `somente_leitura: true`; a lista de atendimento continua só com as que a pessoa atende. A lista
vale até a sessão vencer: a tela pede outro passe (`Conversas.entrar()`) para atualizar. Cada conversa traz também
`previa_direcao` (`entrada` ou `saida`), de quem foi a última mensagem. Instalação em
[integracao_php/LEIA-ME.md](integracao_php/LEIA-ME.md).

### Tempo real

```js
const avisos = new EventSource('/api/eventos/');
avisos.addEventListener('ola', () => { /* conectou ou reconectou: recarregue tudo */ });
avisos.addEventListener('conversas', e => { /* JSON.parse(e.data).ids mudaram: busque de novo */ });
avisos.addEventListener('canais', () => { /* algum número caiu ou voltou */ });
```

Cada mensagem traz também `citada`, `reacoes` (lista de emojis), `editada` com `texto_original`, e
`apagada`. O conteúdo de mensagens apagadas (texto, arquivo e citações) só é enviado ao gestor; para o
atendente vem vazio, com `apagada: true`.

### Foto e nome dos contatos

Listar as conversas agenda a busca, no máximo uma vez por dia por contato; quando algo muda, a tela é
avisada pelo tempo real. Vale o nome digitado no CRM, depois o da agenda do celular e, por último, o do
perfil do WhatsApp.

### Arquivos antigos e disco

O `verificar_canais --continuo` apaga, de hora em hora, os arquivos com mais de 1 ano. O prazo muda no `.env`:
`MIDIA_DIAS` (fotos, áudios e vídeos) e `DOCUMENTOS_DIAS`; 0 guarda para sempre. A mensagem fica, com `arquivo: null` e
`arquivo_expirado: true`. Para ver antes o que seria apagado: `manage.py limpar_arquivos --simular`.
Com menos de `DISCO_AVISO_GB` livres (padrão 10), o gestor vê um aviso no painel.

## VPS

Passo a passo pelo Easypanel em [INSTALACAO.md](INSTALACAO.md). Os volumes `db` e `midia` guardam as conversas
e os arquivos: inclua os dois no backup. Nunca publique a porta do OpenWA na internet.
