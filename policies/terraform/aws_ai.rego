package terraform.aws

import rego.v1

# Module 15.3 : règles que ni un relecteur pressé ni une pull request ne peuvent contourner.

# Le filtre d'attaques de prompt du garde-fou Bedrock reste au niveau HIGH (modules 11.4 et 11.5)
deny contains msg if {
	some r in input.resource_changes
	r.type == "aws_bedrock_guardrail"
	some c in r.change.after.content_policy_config
	some f in c.filters_config
	f.type == "PROMPT_ATTACK"
	f.input_strength != "HIGH"
	msg := sprintf("%s : le filtre PROMPT_ATTACK doit rester à HIGH (demandé : %s)", [r.address, f.input_strength])
}

# Aucun bucket S3 du projet ne peut être rendu public
deny contains msg if {
	some r in input.resource_changes
	r.type == "aws_s3_bucket_public_access_block"
	some k in ["block_public_acls", "block_public_policy", "ignore_public_acls", "restrict_public_buckets"]
	r.change.after[k] == false
	msg := sprintf("%s : %s doit rester à true", [r.address, k])
}
