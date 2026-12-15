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

# Suppression fiable (vidéo 5.7) : dès DeleteGuardrail, Bedrock retire ses autorisations sur la clé KMS, et un
# GetGuardrail sur le garde-fou en cours de suppression répond 403 au lieu de 404. Le provider (6.73) s'arrête sur ce
# 403. Au destroy, cette ressource supprime donc le garde-fou elle-même et attend le 404 ; le provider trouve ensuite
# un garde-fou absent et termine sans erreur. Ordre : version, puis cette ressource, puis le garde-fou.
resource "terraform_data" "suppression" {
  input = { id = aws_bedrock_guardrail.this.guardrail_id, region = data.aws_region.current.region }

  provisioner "local-exec" {
    when    = destroy
    command = "${path.module}/supprimer.sh ${self.input.id} ${self.input.region}"
  }
}

resource "aws_bedrock_guardrail_version" "this" {
  guardrail_arn = aws_bedrock_guardrail.this.guardrail_arn
  description   = "Version figée utilisée par les agents"
  depends_on    = [terraform_data.suppression]
}

data "aws_region" "current" {}
