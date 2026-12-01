"""Package the canonical schema verbatim; never edit the generated copy."""

import argparse
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("--check", action="store_true")
args = parser.parse_args()
package = Path(__file__).resolve().parents[1]
source = package.parents[1] / "docs/architecture/schemas/product-knowledge/crow-engine.schema.json"
target = package / "src/cubica_knowledge_engine/crow-engine.schema.json"
if args.check:
    if not target.exists() or target.read_bytes() != source.read_bytes():
        raise SystemExit("Generated Python protocol schema is stale")
else:
    target.write_bytes(source.read_bytes())
