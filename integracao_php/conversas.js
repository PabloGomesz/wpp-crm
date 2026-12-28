// Liga a tela do CRM ao servidor de conversas. Uso no LEIA-ME.md.
const Conversas = (() => {
  let base = '', csrf = '', entrando = null, avisos = null;

  async function ler(r) {
    const d = r.status === 204 ? null : await r.json().catch(() => null);
    if (r.ok) return d;
    const erro = Error(d?.erro || d?.detail || Object.values(d || {}).flat()[0] || 'Erro ' + r.status);
    erro.status = r.status; erro.dados = d;
    throw erro;
  }
  const crm = (acao, corpo) => fetch('api.php?a=' + acao, {
    method: 'POST', headers: {'X-CRM': '1', 'Content-Type': 'application/json'}, body: JSON.stringify(corpo || {}),
  }).then(ler);

  // Entra com o usuário que está logado no CRM. Pode ser chamada quantas vezes quiser.
  function entrar() {
    entrando ??= (async () => {
      const {url, passe} = await crm('conversas_passe');
      const d = await ler(await fetch(url + '/api/entrar/', {
        method: 'POST', credentials: 'include', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({passe}),
      }));
      base = url; csrf = d.csrf;
      return d.usuario;
    })().finally(() => { entrando = null; });
    return entrando;
  }

  // api('conversas/'), api('conversas/3/mensagens/', 'POST', {texto: 'Oi'}). Para arquivo, passe um FormData.
  async function api(caminho, metodo = 'GET', corpo) {
    if (!base) await entrar();
    const formulario = corpo instanceof FormData;
    const chamar = () => fetch(base + '/api/' + caminho, {
      method: metodo, credentials: 'include',
      headers: {...(metodo === 'GET' ? {} : {'X-CSRFToken': csrf}), ...(corpo && !formulario ? {'Content-Type': 'application/json'} : {})},
      body: formulario ? corpo : corpo && JSON.stringify(corpo),
    });
    let r = await chamar();
    if (r.status === 401) { await entrar(); r = await chamar(); } // a sessão dura 30 minutos
    return ler(r);
  }

  // Tempo real: ouvir({conectou() {}, conversas(ids) {}, canais() {}, caiu() {}}). Devolve a função que para.
  function ouvir(quando) {
    let parado = false, espera = null;
    avisos?.();
    async function ligar() {
      try { await entrar(); } catch (e) { return denovo(); }
      if (parado) return;
      const f = fonte = new EventSource(base + '/api/eventos/', {withCredentials: true});
      f.addEventListener('ola', () => quando.conectou?.());
      f.addEventListener('conversas', e => quando.conversas?.(JSON.parse(e.data).ids));
      f.addEventListener('canais', () => quando.canais?.());
      // O navegador reconecta sozinho, menos quando a sessão venceu.
      f.onerror = () => { quando.caiu?.(); if (f.readyState === EventSource.CLOSED) denovo(); };
    }
    const denovo = () => { if (!parado) { clearTimeout(espera); espera = setTimeout(ligar, 5000); } };
    let fonte = null;
    ligar();
    return avisos = () => { parado = true; clearTimeout(espera); fonte?.close(); };
  }

  // Cria o lead no CRM (ou usa o que já existe com esse WhatsApp) e o liga à conversa.
  // lead: {pipe, stage, d: {nome, whats, ...}}, com os mesmos campos que a tela já usa.
  async function criarLead(conversa, lead) {
    let id;
    try { id = (await crm('lead_salvar', {lead: {status: 'aberto', ...lead}})).lead.id; }
    catch (e) { if (!e.dados?.duplicado) throw e; id = e.dados.duplicado; }
    await api(`conversas/${conversa.id}/`, 'PATCH', {crm_lead_id: String(id)});
    return id;
  }

  // Chame antes do logout do CRM.
  async function sair() {
    avisos?.();
    if (base) await api('sair/', 'POST').catch(() => {});
    base = csrf = '';
  }

  // Fotos e arquivos vêm como "/api/...": endereco(conversa.contato.foto)
  const endereco = caminho => caminho ? base + caminho : null;

  return {entrar, api, ouvir, criarLead, sair, endereco};
})();
