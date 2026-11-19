// Un client n'appelle list_orders que pour lui-même : customer_id de l'outil = claim customer_id de son jeton.
permit(
  principal is AgentCore::OAuthUser,
  action == AgentCore::Action::"orders-tools___list_orders",
  resource == AgentCore::Gateway::"{{GATEWAY_ARN}}"
)
when {
  principal.hasTag("customer_id") &&
  context.input.customer_id == principal.getTag("customer_id")
};
