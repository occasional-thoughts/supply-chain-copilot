"""Write the OpenAPI specifications of both services to docs/.

Run from the project folder:
    .venv/bin/python scripts/export_openapi.py

FastAPI builds the specification from the code, so it can never drift from what
the API really does. Tools like Postman and Swagger can import these files.
"""

import json
import sys
from pathlib import Path

import httpx

# mock_erp sits in the project root, which is not on the path when a script is run directly.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from copilot.api.app import create_app as create_copilot_app
from copilot.api.erp_client import ErpClient
from copilot.api.repository import Repository
from mock_erp.app import create_app as create_erp_app

DOCS = Path(__file__).resolve().parent.parent / "docs"


def main() -> None:
    erp = create_erp_app(api_key="placeholder")
    copilot = create_copilot_app(
        jwt_secret="placeholder-" + "x" * 32,
        erp_client=ErpClient(httpx.Client(base_url="http://localhost"), "placeholder"),
        repository=Repository(),
    )
    for name, app in (("openapi-erp.json", erp), ("openapi-copilot.json", copilot)):
        spec = app.openapi()
        (DOCS / name).write_text(json.dumps(spec, indent=2) + "\n")
        print(f"wrote docs/{name}: {len(spec['paths'])} paths")


if __name__ == "__main__":
    main()
