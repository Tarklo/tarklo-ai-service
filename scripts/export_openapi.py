"""Write the OpenAPI spec to openapi.json so tarklo-server can generate a Go client from it."""

import json
import pathlib

from app.main import app

out = pathlib.Path(__file__).resolve().parent.parent / "openapi.json"
out.write_text(json.dumps(app.openapi(), indent=2) + "\n")
print(f"wrote {out}")
