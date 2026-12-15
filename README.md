# PoC: MCP + MarkItDown para Módulo 7.5 (Escenario A)

Prueba de concepto aislada para conectar el documento abierto en el navegador (**Módulo 7.5**) con un servidor MCP local usando **MarkItDown**.

## Cómo funciona

1. `server.py` levanta:
   - Un **bridge HTTP local** en `http://127.0.0.1:8765` que recibe un `Blob` (`POST /active-document`) y lo convierte a Markdown con `MarkItDown`.
   - Un **servidor MCP (`stdio`)** con 4 tools:
     - `get_active_document_info`
     - `get_active_document_headings`
     - `read_active_document_markdown`
     - `search_in_active_document`

## 1. Instalar dependencias

```powershell
cd mcp-poc
uv sync
```

## 2. Conectar a tu cliente MCP

Agrega esto a la configuración de tu cliente MCP (por ejemplo `mcp_config.json` o `claude_desktop_config.json`), ajustando la ruta si hace falta:

```json
{
  "mcpServers": {
    "modulo7-active-doc": {
      "command": "uv",
      "args": [
        "--directory",
        "C:\\Users\\Usuario\\Documents\\CODE\\Modulo7.5\\mcp-poc",
        "run",
        "python",
        "server.py"
      ]
    }
  }
}
```

## 3. Probar el bridge con un archivo local (opcional)

Con el servidor MCP iniciado por tu cliente, puedes enviar un archivo de prueba ejecutando:

```powershell
uv run python test_client.py ..\README.md
```

## 4. Conectar desde Módulo 7.5 (`FileViewerPage.tsx`)

Cuando quieras probarlo directo desde la PWA en desarrollo (`pnpm dev:web`), basta con enviar el `Blob` cargado en `FileViewerPage.tsx` hacia `http://127.0.0.1:8765/active-document`:

```ts
await fetch("http://127.0.0.1:8765/active-document", {
  method: "POST",
  headers: {
    "Content-Type": blob.type || "application/octet-stream",
    "X-File-Name": encodeURIComponent(file.display_name),
    "X-File-Id": String(file.id),
  },
  body: blob,
});
```
