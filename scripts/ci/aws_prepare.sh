#!/usr/bin/env bash
# Pipeline app (module 15.2) : prépare un job GitHub Actions pour Terraform et les scénarios sur AWS.
# Aucun secret dans GitHub : le mot de passe des clients de test est lu dans Secrets Manager, avec le rôle OIDC.
set -euo pipefail
cd "$(dirname "$0")/../.."
printf '%s\n' "$BACKEND_HCL" > infra/backend-aws.hcl                       # variable du dépôt (bucket du state)
password=$(aws secretsmanager get-secret-value --secret-id shopassist/ci/test-password --query SecretString --output text)
echo "::add-mask::$password"
{ echo "TF_VAR_test_password=$password"; echo "TEST_PASSWORD=$password"; } >> "$GITHUB_ENV"
echo "TF_VAR_model_main=$(uv run -q --no-project --with pyyaml python scripts/check_manifests.py --env aws | cut -d= -f2)" >> "$GITHUB_ENV"   # modèle du manifeste
(cd api && uv venv -q .venv && uv pip install -q --prerelease=allow --python .venv/bin/python -e .)
(cd infra/envs/aws && terraform init -backend-config=../../backend-aws.hcl -input=false >/dev/null)
echo "Terraform prêt (state $(grep -c bucket infra/backend-aws.hcl) backend), mot de passe de test lu dans Secrets Manager"
