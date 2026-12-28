<?php
// Cole o que está abaixo no api.php do CRM, logo depois da linha: if ($a === 'me') ...

// Entrada nas conversas de WhatsApp: passe assinado que vale 1 minuto. O conversas.js cuida da troca.
if ($a === 'conversas_passe' && $post) {
  if (!defined('CONVERSAS_URL') || !defined('CONVERSAS_SEGREDO') || strlen(CONVERSAS_SEGREDO) < 32) out(array('erro' => 'As conversas ainda não foram configuradas no config.php.'), 503);
  // lê do banco, e não da sessão: quem foi desativado ou mudou de papel perde o acesso antigo
  $q = db()->prepare('SELECT id, nome, email, papel, trocar_senha FROM crm_usuarios WHERE id = ? AND ativo = 1');
  $q->execute(array($me['id']));
  $u = $q->fetch();
  if (!$u) out(array('erro' => 'Usuário desativado.'), 403);
  if ((int) $u['trocar_senha']) out(array('erro' => 'Troque a senha provisória antes de abrir as conversas.'), 403);
  $corpo = json_encode(array('para' => 'conversas', 'id' => (int) $u['id'], 'nome' => $u['nome'], 'email' => $u['email'], 'papel' => $u['papel'], 'exp' => time() + 60));
  $corpo = rtrim(strtr(base64_encode($corpo), '+/', '-_'), '=');
  out(array('url' => CONVERSAS_URL, 'passe' => $corpo . '.' . hash_hmac('sha256', $corpo, CONVERSAS_SEGREDO)));
}
