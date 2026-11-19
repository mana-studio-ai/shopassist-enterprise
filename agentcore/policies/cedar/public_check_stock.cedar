// Stock d'un produit : information publique, ouverte à tout utilisateur authentifié.
permit(
  principal is AgentCore::OAuthUser,
  action == AgentCore::Action::"orders-tools___check_stock",
  resource == AgentCore::Gateway::"{{GATEWAY_ARN}}"
);
