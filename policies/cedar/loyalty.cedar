// Solution de référence (module 16) : AgentCore Policy sur la passerelle.
// L'outil grant_gesture n'est autorisé qu'en dessous de 20 €, ou si une approbation humaine accompagne l'appel.
permit (
  principal is AgentCore::OAuthUser,
  action == AgentCore::Action::"loyalty-tools___grant_gesture",
  resource == AgentCore::Gateway::"shopassist-gateway"
)
when {
  context.input.amount <= 20 ||
  (context.input has approval_id && context.input.approval_id != "")
};
