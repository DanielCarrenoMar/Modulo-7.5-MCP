"""Script rápido para enviar un archivo local al bridge HTTP y verificar la conversión."""

import json
import sys
import urllib.request
from pathlib import Path
from urllib.parse import quote

BASE_URL = "http://127.0.0.1:8765"
BRIDGE_URL = f"{BASE_URL}/active-document"


def pair_client() -> str:
    req = urllib.request.Request(
        f"{BASE_URL}/pair",
        data=json.dumps({"client_id": "local-test-client"}).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    return str(payload["token"])


def main() -> None:
    if len(sys.argv) < 2:
        print("Uso: uv run python test_client.py <ruta-al-archivo>")
        sys.exit(1)

    path = Path(sys.argv[1])
    data = path.read_bytes()
    token = pair_client()
    auth_header = {"Authorization": f"Bearer {token}"}

    req = urllib.request.Request(
        BRIDGE_URL,
        data=data,
        method="POST",
        headers={
            **auth_header,
            "Content-Type": "application/octet-stream",
            "X-File-Name": quote(path.name),
            "X-File-Id": f"local-{path.name}",
        },
    )
    with urllib.request.urlopen(req) as resp:
        print("POST respuesta:", json.loads(resp.read().decode("utf-8")))

    get_req = urllib.request.Request(BRIDGE_URL, headers=auth_header)
    with urllib.request.urlopen(get_req) as resp:
        print("GET estado:", json.loads(resp.read().decode("utf-8")))


if __name__ == "__main__":
    main()
