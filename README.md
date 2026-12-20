<a>
    <img src="https://github.com/DanielCarrenoMar/Snake-XPR_UCAB/assets/144462396/d30c8055-4d82-4a05-b0f3-5f74c85ffb7f" alt="Logo" title="Logo" align="right" height="70" />
</a>

# ![Python](https://img.shields.io/badge/Python-%233776AB.svg?style=for-the-badge&logo=python&logoColor=white) Módulo 7 MCP

[![status: active](https://github.com/GIScience/badges/raw/master/status/active.svg)](https://github.com/GIScience/badges#active)
![MCP](https://img.shields.io/badge/MCP-stdio-5A0FC8?style=flat)
![MarkItDown](https://img.shields.io/badge/MarkItDown-PDF%20%7C%20DOCX%20%7C%20PPTX%20%7C%20XLSX-0F766E?style=flat)
![Local-First](https://img.shields.io/badge/Bridge-127.0.0.1%3A8765-20232a?style=flat)

Servidor **MCP (`stdio`)** local con [MarkItDown](https://github.com/microsoft/markitdown) que conecta tus cursos, calendario y documentos de [Módulo 7](https://github.com/DanielCarrenoMar/Modulo-7.5) directamente con tu asistente o agente de código favorito. Todo se procesa en tu computadora mediante un bridge HTTP local, sin subir tus archivos a servidores externos.

> Requiere la PWA [Módulo 7](https://modulo-7-5-web.danielcm.workers.dev/) abierta en tu navegador para sincronizar tu biblioteca y el documento activo.

## Características ⭐

- **Documento activo en tiempo real:** Lee el archivo que tienes abierto en Módulo 7, consulta sus metadatos, lista encabezados, navega por página o busca texto específico.
- **Biblioteca local sincronizada:** Lista tus materias (incluyendo filtro por favoritos), módulos, archivos descargados y eventos del calendario.
- **Conversión automática a Markdown:** Convierte archivos PDF, DOCX, PPTX y XLSX a Markdown con [MarkItDown](https://github.com/microsoft/markitdown) y los almacena en caché local (`.cache/`).
- **Pairing seguro por defecto:** El bridge HTTP solo escucha en `127.0.0.1`, valida orígenes permitidos (allowlist + `localhost`) y exige pairing (`POST /pair`) para las operaciones de sincronización.
- **Modo proxy automático:** Si varios clientes MCP arrancan a la vez, el primero levanta el bridge en el puerto `8765` y los demás se conectan automáticamente en modo proxy.

### Herramientas MCP incluidas (`11`)

| Grupo | Herramientas |
| --- | --- |
| Documento activo | `get_active_document_info`, `get_active_document_headings`, `read_active_document_markdown`, `search_in_active_document` |
| Cursos y módulos | `list_courses`, `list_modules` |
| Archivos descargados | `list_downloaded_files`, `get_downloaded_file_headings`, `read_downloaded_file`, `search_in_downloaded_files` |
| Calendario | `list_calendar_events` |

## Cómo funciona

- **Bridge HTTP local (`127.0.0.1:8765`):** Recibe el catálogo, el calendario y los archivos (`Blob`) enviados desde la PWA de Módulo 7.
- **Almacenamiento local (`.cache/`):** Guarda el catálogo sincronizado, los archivos, el caché de Markdown y los clientes emparejados (`paired_clients.json`).
- **Servidor MCP (`stdio`):** Expone las 11 herramientas a cualquier cliente MCP compatible (Claude Desktop, Claude Code, Cursor, VS Code, Codex, Windsurf, Antigravity / Gemini CLI, etc.).
- **Estructura del repositorio:**

```text
Modulo-7.5-MCP/
├── server.py          # Servidor MCP (stdio) + bridge HTTP local + pairing
├── library_store.py   # Almacén local de cursos, módulos, archivos y calendario
├── test_client.py     # Script de prueba rápida para enviar un archivo al bridge
├── test_pairing.py    # Script de prueba del flujo de pairing y autorización
├── pyproject.toml     # Dependencias y configuración de Python (uv)
└── uv.lock            # Lockfile reproducible de dependencias
```

## Tecnologías Utilizadas 💻

- Python `>=3.11`
- `uv` (gestión de entorno y dependencias)
- `mcp` (`MCPServer` sobre `stdio`)
- `markitdown[pdf,docx,pptx,xlsx]` + `pdfminer.six`
- HTTP stdlib (`ThreadingHTTPServer`) con HMAC/tokens de pairing local

---

# Instalación

> **Requisitos:** Python `>=3.11`, `git` y [`uv`](https://docs.astral.sh/uv/getting-started/installation/).

## Prompt sugerido de instalación

Si usas un agente de código con acceso a terminal, pega este prompt para que lo instale y configure por ti:

```text
Instala y configura el servidor MCP de Módulo 7 desde https://github.com/DanielCarrenoMar/Modulo-7.5-MCP.git en este equipo:
1. Verifica que `git` y `uv` estén instalados (si falta `uv`, indícame cómo instalarlo o instálalo).
2. Clona el repositorio en una carpeta estable de mi usuario (por ejemplo `~/mcp/Modulo-7.5-MCP` o `%USERPROFILE%\mcp\Modulo-7.5-MCP`) y ejecuta `uv sync`.
3. Registra el servidor MCP con el nombre `modulo7-active-doc` en la configuración de este cliente/agente usando:
   - command: `uv`
   - args: `["--directory", "<RUTA_ABSOLUTA_DEL_REPO>", "run", "python", "server.py"]`
4. Comprueba que la configuración quedó válida y dime qué debo reiniciar o recargar para activar el MCP.
```

## Instalación manual (base para todos los clientes)

```bash
git clone https://github.com/DanielCarrenoMar/Modulo-7.5-MCP.git
cd Modulo-7.5-MCP
uv sync
```

> Guarda la ruta absoluta donde clonaste el repositorio; la usarás como `<RUTA_AL_REPO>` en los ejemplos de abajo.
> - Ejemplo Windows: `C:\\Users\\TuUsuario\\Documents\\CODE\\Modulo-7.5-MCP`
> - Ejemplo macOS / Linux: `/Users/tu-usuario/mcp/Modulo-7.5-MCP`

## Configuración en diferentes agentes de código

### Claude Desktop

Edita `claude_desktop_config.json`:
- **Windows:** `%APPDATA%\Claude\claude_desktop_config.json`
- **macOS:** `~/Library/Application Support/Claude/claude_desktop_config.json`

```json
{
  "mcpServers": {
    "modulo7-active-doc": {
      "command": "uv",
      "args": [
        "--directory",
        "<RUTA_AL_REPO>",
        "run",
        "python",
        "server.py"
      ]
    }
  }
}
```

### Claude Code

Por CLI (global para tu usuario):

```bash
claude mcp add modulo7-active-doc --scope user -- uv --directory "<RUTA_AL_REPO>" run python server.py
```

O en el archivo `.mcp.json` del proyecto:

```json
{
  "mcpServers": {
    "modulo7-active-doc": {
      "command": "uv",
      "args": [
        "--directory",
        "<RUTA_AL_REPO>",
        "run",
        "python",
        "server.py"
      ]
    }
  }
}
```

### Cursor

Agrega el servidor en `~/.cursor/mcp.json` (global) o `.cursor/mcp.json` (por proyecto):

```json
{
  "mcpServers": {
    "modulo7-active-doc": {
      "command": "uv",
      "args": [
        "--directory",
        "<RUTA_AL_REPO>",
        "run",
        "python",
        "server.py"
      ]
    }
  }
}
```

### VS Code (GitHub Copilot)

Agrega el servidor en `.vscode/mcp.json` (en VS Code la clave raíz es `servers`, no `mcpServers`):

```json
{
  "servers": {
    "modulo7-active-doc": {
      "type": "stdio",
      "command": "uv",
      "args": [
        "--directory",
        "<RUTA_AL_REPO>",
        "run",
        "python",
        "server.py"
      ]
    }
  }
}
```

### OpenAI Codex CLI

Por CLI:

```bash
codex mcp add modulo7-active-doc -- uv --directory "<RUTA_AL_REPO>" run python server.py
```

O manualmente en `~/.codex/config.toml`:

```toml
[mcp_servers.modulo7-active-doc]
command = "uv"
args = ["--directory", "<RUTA_AL_REPO>", "run", "python", "server.py"]
```

### Windsurf

Agrega el servidor en `~/.codeium/windsurf/mcp_config.json`:

```json
{
  "mcpServers": {
    "modulo7-active-doc": {
      "command": "uv",
      "args": [
        "--directory",
        "<RUTA_AL_REPO>",
        "run",
        "python",
        "server.py"
      ]
    }
  }
}
```

### Gemini CLI / Antigravity

Agrega el servidor en `~/.gemini/settings.json` (Gemini CLI) o en tu `mcp_config.json` (Antigravity):

```json
{
  "mcpServers": {
    "modulo7-active-doc": {
      "command": "uv",
      "args": [
        "--directory",
        "<RUTA_AL_REPO>",
        "run",
        "python",
        "server.py"
      ]
    }
  }
}
```

---

# Para desarrolladores

## Comandos principales

```bash
uv sync                                     # Instalar dependencias desde uv.lock
uv run python server.py                     # Iniciar servidor MCP (stdio) + bridge HTTP en :8765
uv run python server.py --bridge-only       # Iniciar solo el bridge HTTP (sin stdio)
uv run python server.py --port 9000         # Usar un puerto distinto para el bridge
```

## Variables de entorno

| Variable | Por defecto | Descripción |
| --- | --- | --- |
| `MCP_BRIDGE_PORT` | `8765` | Puerto del bridge HTTP en `127.0.0.1` |
| `MCP_ALLOWED_ORIGINS` | *(vacío)* | Orígenes adicionales permitidos (separados por coma) además de los dominios de Módulo 7 y `localhost` |

## Pruebas locales

Probar el envío de un documento al bridge:

```bash
uv run python test_client.py README.md
```

Probar el flujo de pairing y autorización:

```bash
uv run python test_pairing.py
```

## Endpoints del bridge HTTP

- `GET /health` — Estado del bridge y del documento activo.
- `GET /sync/status` — Estado de la sincronización local.
- `GET /active-document` — Metadatos del documento activo.
- `GET /active-document/content` — Contenido Markdown del documento activo.
- `POST /pair` — Emisión de token local para un cliente autorizado.
- `POST /sync/catalog` — Sincronización de cursos, módulos y eventos de calendario.
- `POST /sync/file` — Subida y conversión de archivos a Markdown.
- `POST /active-document/page` — Actualización de la página actual del visor.

## Documentación 📖

- [Repositorio principal de Módulo 7](https://github.com/DanielCarrenoMar/Modulo-7.5)
- [Aplicación web de Módulo 7](https://modulo-7-5-web.danielcm.workers.dev/)
