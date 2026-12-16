// Défi final (module 18) : AgentCore Policy sur la passerelle, cible loyalty-tools.
// Un client ne lit que son propre solde de points.
permit(
  principal is AgentCore::OAuthUser,
  action == AgentCore::Action::"loyalty-tools___get_points",
  resource == AgentCore::Gateway::"{{GATEWAY_ARN}}"
)
when {
  principal.hasTag("customer_id") &&
  context.input.customer_id == principal.getTag("customer_id")
};
