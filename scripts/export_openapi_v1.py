"""Export only the externally supported /api/open/v1 operations and reachable schemas."""
import json
import sys
from copy import deepcopy

from backend.main import app


def export_v1():
    source = app.openapi()
    paths = {path: deepcopy(operations) for path, operations in source["paths"].items()
             if path.startswith("/api/open/v1/")}
    schemas = {}

    def collect(node):
        if isinstance(node, dict):
            ref = node.get("$ref")
            if ref:
                if not ref.startswith("#/components/schemas/"):
                    raise ValueError(f"Unsupported component reference {ref}")
                name = ref.rsplit("/", 1)[-1]
                if name not in schemas:
                    schemas[name] = source["components"]["schemas"][name]
                    collect(schemas[name])
            for item in node.values():
                collect(item)
        elif isinstance(node, list):
            for item in node:
                collect(item)

    for operations in paths.values():
        for operation in operations.values():
            if operation["security"] != [{"HTTPBearer": []}]:
                raise ValueError(f"Unexpected auth for {operation['operationId']}")
            operation["summary"] = operation["responses"]["200"]["description"]
    collect(paths)
    return {
        "openapi": source["openapi"],
        "info": {
            "title": "林小梦 OpenAPI v1", "version": "1.0.0",
            "description": "使用本人 API Key。JSON 响应同时检查 HTTP 状态和 code。星语整批清理仅在 H5 设置操作。",
        },
        "paths": paths,
        "components": {
            "securitySchemes": {"HTTPBearer": {
                **source["components"]["securitySchemes"]["HTTPBearer"],
                "bearerFormat": "API Key",
            }},
            "schemas": dict(sorted(schemas.items())),
        },
    }


if __name__ == "__main__":
    json.dump(export_v1(), sys.stdout, ensure_ascii=False, indent=2)
    print()
