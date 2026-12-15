// Stock d'un produit : information publique, ouverte à tout jeton de l'annuaire (claim scope toujours présent).
// Sans condition, AgentCore refuse la politique (constat « Overly Permissive »).
permit(
  principal is AgentCore::OAuthUser,
  action == AgentCore::Action::"orders-tools___check_stock",
  resource == AgentCore::Gateway::"{{GATEWAY_ARN}}"
)
when {
  principal.hasTag("scope")
};
