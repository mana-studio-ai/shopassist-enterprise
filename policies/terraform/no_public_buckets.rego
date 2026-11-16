package terraform.storage

import rego.v1

deny contains msg if {
	some r in input.resource_changes
	r.type == "google_storage_bucket"
	r.change.after.public_access_prevention != "enforced"
	msg := sprintf("%s : accès public non bloqué", [r.address])
}
