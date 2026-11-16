"""Configuration centrale (module 2.6) : l'environnement d'abord, puis le gestionnaire de secrets du cloud.

Le code applicatif appelle `load_secret("carrier-api-key")` sans savoir où le secret est stocké.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache


@dataclass(frozen=True)
class Settings:
    cloud: str = field(default_factory=lambda: os.getenv("CLOUD", "local"))          # local, aws, azure, gcp
    llm_provider: str = field(default_factory=lambda: os.getenv("LLM_PROVIDER", "fake"))
    strict_identity: bool = field(default_factory=lambda: os.getenv("STRICT_IDENTITY", "true") == "true")
    mcp_url: str = field(default_factory=lambda: os.getenv("MCP_URL", "http://127.0.0.1:8100/mcp"))
    key_vault_url: str = field(default_factory=lambda: os.getenv("KEY_VAULT_URL", ""))
    gcp_project: str = field(default_factory=lambda: os.getenv("GOOGLE_CLOUD_PROJECT", ""))


@lru_cache
def get_settings() -> Settings:
    return Settings()


@lru_cache
def load_secret(name: str) -> str:
    """Lit un secret : variable d'environnement en local, gestionnaire de secrets en cloud (identité managée)."""
    s = get_settings()
    env_name = name.upper().replace("-", "_")
    if s.cloud == "local" or os.getenv(env_name):
        return os.environ[env_name]
    if s.cloud == "aws":
        import boto3
        return boto3.client("secretsmanager").get_secret_value(SecretId=f"shopassist/{name}")["SecretString"]
    if s.cloud == "azure":
        from azure.identity import DefaultAzureCredential
        from azure.keyvault.secrets import SecretClient
        return SecretClient(s.key_vault_url, DefaultAzureCredential()).get_secret(name).value
    if s.cloud == "gcp":
        from google.cloud import secretmanager
        path = f"projects/{s.gcp_project}/secrets/{name}/versions/latest"
        return secretmanager.SecretManagerServiceClient().access_secret_version(name=path).payload.data.decode()
    raise ValueError(f"Cloud inconnu : {s.cloud}")
