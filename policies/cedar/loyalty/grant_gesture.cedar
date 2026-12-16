// Défi final (module 18) : AgentCore Policy sur la passerelle, cible loyalty-tools.
// Le plafond de 20 € est une règle de la plateforme : aucune instruction dans un message ne peut le lever.
// Un geste commercial, pour soi-même, de 20 € au plus. Au-delà, c'est un conseiller qui l'accorde, pas l'agent.
permit(
  principal is AgentCore::OAuthUser,
  action == AgentCore::Action::"loyalty-tools___grant_gesture",
  resource == AgentCore::Gateway::"{{GATEWAY_ARN}}"
)
when {
  principal.hasTag("customer_id") &&
  context.input.customer_id == principal.getTag("customer_id") &&
  context.input.amount <= 20
};
