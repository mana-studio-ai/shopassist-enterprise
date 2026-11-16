"""Crée le corpus RAG Engine et importe les documents du bucket (module 8.4). Idempotent.

Dépendance : pip install google-cloud-aiplatform (SDK `vertexai`, toujours compatible avec Agent Platform).
"""
import argparse

import vertexai
from vertexai import rag

ap = argparse.ArgumentParser()
for a in ("--project", "--region", "--bucket", "--name"):
    ap.add_argument(a, required=True)
args = ap.parse_args()
vertexai.init(project=args.project, location=args.region)
existing = [c for c in rag.list_corpora() if c.display_name == args.name]
corpus = existing[0] if existing else rag.create_corpus(display_name=args.name)
rag.import_files(corpus.name, [f"gs://{args.bucket}/"],
                 transformation_config=rag.TransformationConfig(
                     chunking_config=rag.ChunkingConfig(chunk_size=512, chunk_overlap=100)))
print(f"Corpus prêt : {corpus.name}")
