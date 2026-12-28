<?php
// Cole o que está abaixo no api.php do CRM, logo depois da linha: if ($a === 'me') ...

// Leads que a pessoa cuida: nas conversas, ela pode ler (sem responder) o que outros falaram com eles.
function conversas_leads($u) {
  // campos do lead (dentro de d) que guardam o nome de quem cuida dele
  $campos = array('sdr', 'l_resp', 'i_resp', 'closer', 'tutor', 'cs');
  if ($u['papel'] === 'admin' || $u['papel'] === 'lider') return array(); // já veem todas
  // o lead guarda o nome, e não o id: com dois usuários de mesmo nome não dá para saber de quem é
  $q = db()->prepare('SELECT COUNT(*) FROM crm_usuarios WHERE nome = ?');
  $q->execute(array($u['nome']));
  if ((int) $q->fetchColumn() !== 1) return array();
  $ids = array();
  $q = db()->query('SELECT id, dados FROM crm_leads WHERE excluido = 0 ORDER BY id DESC');
  while (count($ids) < 5000 && ($r = $q->fetch())) { // 5000 é o máximo que as conversas aceitam
    $l = json_decode($r['dados'], true);
    foreach ($campos as $c) {
      if (isset($l['d'][$c]) && in_array($u['nome'], (array) $l['d'][$c], true)) { $ids[] = (int) $r['id']; break; }
    }
  }
  $q->closeCursor();
  return $ids;
}

// Entrada nas conversas de WhatsApp: passe assinado que vale 1 minuto. O conversas.js cuida da troca.
if ($a === 'conversas_passe' && $post) {
  if (!defined('CONVERSAS_URL') || !defined('CONVERSAS_SEGREDO') || strlen(CONVERSAS_SEGREDO) < 32) out(array('erro' => 'As conversas ainda não foram configuradas no config.php.'), 503);
  // lê do banco, e não da sessão: quem foi desativado ou mudou de papel perde o acesso antigo
  $q = db()->prepare('SELECT id, nome, email, papel, trocar_senha FROM crm_usuarios WHERE id = ? AND ativo = 1');
  $q->execute(array($me['id']));
  $u = $q->fetch();
  if (!$u) out(array('erro' => 'Usuário desativado.'), 403);
  if ((int) $u['trocar_senha']) out(array('erro' => 'Troque a senha provisória antes de abrir as conversas.'), 403);
  $corpo = json_encode(array('para' => 'conversas', 'id' => (int) $u['id'], 'nome' => $u['nome'], 'email' => $u['email'], 'papel' => $u['papel'], 'leads' => conversas_leads($u), 'exp' => time() + 60));
  $corpo = rtrim(strtr(base64_encode($corpo), '+/', '-_'), '=');
  out(array('url' => CONVERSAS_URL, 'passe' => $corpo . '.' . hash_hmac('sha256', $corpo, CONVERSAS_SEGREDO)));
}
