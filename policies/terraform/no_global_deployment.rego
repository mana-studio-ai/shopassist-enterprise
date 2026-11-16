package terraform.azure

import rego.v1

# Résidence des données : aucun déploiement de modèle Azure hors Data Zone (UE) — module 14.3
deny contains msg if {
	some r in input.resource_changes
	r.type == "azurerm_cognitive_deployment"
	some sku in r.change.after.sku
	sku.name != "DataZoneStandard"
	msg := sprintf("%s : les déploiements doivent rester en Data Zone (UE)", [r.address])
}
