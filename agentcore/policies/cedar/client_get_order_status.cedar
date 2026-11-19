// Un client n'appelle get_order_status que pour lui-même : customer_id de l'outil = claim customer_id de son jeton.
permit(
  principal is AgentCore::OAuthUser,
  action == AgentCore::Action::"orders-tools___get_order_status",
  resource == AgentCore::Gateway::"{{GATEWAY_ARN}}"
)
when {
  principal.hasTag("customer_id") &&
  context.input.customer_id == principal.getTag("customer_id")
};
