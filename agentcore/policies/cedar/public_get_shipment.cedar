// Suivi transporteur par numéro d'expédition : ouvert à tout utilisateur authentifié.
permit(
  principal is AgentCore::OAuthUser,
  action == AgentCore::Action::"carrier-api___getShipment",
  resource == AgentCore::Gateway::"{{GATEWAY_ARN}}"
);
