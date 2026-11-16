resource "aws_bedrock_guardrail" "this" {
  name                      = var.name
  blocked_input_messaging   = "Je ne peux pas traiter cette demande."
  blocked_outputs_messaging = "Je ne peux pas traiter cette demande."
  kms_key_arn               = var.kms_key_arn
  tags                      = var.tags

  content_policy_config {
    dynamic "filters_config" {
      for_each = ["HATE", "INSULTS", "SEXUAL", "VIOLENCE", "MISCONDUCT"]
      content {
        type            = filters_config.value
        input_strength  = "HIGH"
        output_strength = "HIGH"
      }
    }
    filters_config {
      type            = "PROMPT_ATTACK"
      input_strength  = var.prompt_attack_strength
      output_strength = "NONE"
    }
  }

  topic_policy_config {
    topics_config {
      name       = "conseils-juridiques"
      type       = "DENY"
      definition = "Conseils juridiques ou médicaux personnalisés."
      examples   = ["Puis-je attaquer le transporteur en justice ?", "Quel médicament prendre ?"]
    }
  }

  sensitive_information_policy_config {
    pii_entities_config {
      type   = "EMAIL"
      action = var.pii_action
    }
    pii_entities_config {
      type   = "PHONE"
      action = var.pii_action
    }
    pii_entities_config {
      type   = "CREDIT_DEBIT_CARD_NUMBER"
      action = "BLOCK"
    }
  }

  contextual_grounding_policy_config {
    filters_config {
      type      = "GROUNDING"
      threshold = var.grounding_threshold
    }
    filters_config {
      type      = "RELEVANCE"
      threshold = var.grounding_threshold
    }
  }
}

resource "aws_bedrock_guardrail_version" "this" {
  guardrail_arn = aws_bedrock_guardrail.this.guardrail_arn
  description   = "Version figée utilisée par les agents"
}
