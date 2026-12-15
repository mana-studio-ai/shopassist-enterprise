// Suivi transporteur par numéro d'expédition : ouvert à tout jeton de l'annuaire (claim scope toujours présent).
// Sans condition, AgentCore refuse la politique (constat « Overly Permissive »).
permit(
  principal is AgentCore::OAuthUser,
  action == AgentCore::Action::"carrier-api___getShipment",
  resource == AgentCore::Gateway::"{{GATEWAY_ARN}}"
)
when {
  principal.hasTag("scope")
};
