# MCP client configuration

`dcc-mcp-godot` lets an agent configure a supported MCP client without hand-writing
the endpoint. There are two equivalent ways to get a ready-to-copy config:

- **In the editor**: open the **DCC-MCP** toolbar menu and choose
  **Configure MCP client…**. Pick a client, optionally enter a loopback endpoint,
  press **Generate Config**, then **Copy to Clipboard**. Save the snippet to the
  target file and restart the client.
- **From an agent**: call the `client_config` MCP tool with a `client` id. It
  returns the same snippet as structured `config` and copyable `snippet` fields,
  plus the conventional `target` file.

```bash
dccmcp call client_config --dcc-type godot --json '{"client":"claude-code"}'
dccmcp call client_config --dcc-type godot --json '{"client":"codex"}'
dccmcp call client_config --dcc-type godot --json '{"client":"cursor"}'
```

Always pass `--dcc-type godot`. The `client_config` tool is provided by the Godot
host; when several hosts are online, a bare tool name can be routed to another
host and return `ACTION_NOT_FOUND`. Scoping the call to `godot` selects a live
Godot instance. Where the CLI requires an explicit instance, add
`--instance-id <id>` from `dccmcp list` (or use the gateway's dotted slug form).

## Supported clients

| Client | `client` id | Config target | Format |
|---|---|---|---|
| Claude Code | `claude-code` | `.mcp.json` | JSON |
| Codex | `codex` | `~/.codex/config.toml` | TOML |
| Cursor | `cursor` | `.cursor/mcp.json` | JSON |

Generated snippets use the server name `dcc-mcp-godot`. Claude Code's entry
includes `"type": "http"`; Codex uses a `[mcp_servers.dcc-mcp-godot]` table;
Cursor uses an `mcpServers` object. Merge the snippet into an existing file
rather than replacing unrelated entries. Restart the client after saving.

## Endpoint selection

The default endpoint is the stable loopback gateway:

```
http://127.0.0.1:9765/mcp
```

Override it in two ways:

- Set `DCC_MCP_GATEWAY_PORT` before starting the adapter (the panel's placeholder
  and the `client_config` tool both honour it). An unset or invalid value falls
  back to `9765`.
- Pass `endpoint` to the `client_config` tool, or type it into the editor panel,
  to point at a per-instance endpoint.

## Loopback-only guarantee

Every generated endpoint is validated before rendering. A config is emitted only
when the URL uses `http`/`https` and its host is `localhost` or a literal loopback
IP address (`127.0.0.1`, `::1`, other `127.*`). The following are rejected with a
clear error, never written into a snippet:

- non-loopback hosts (`example.com`, `192.168.1.5`);
- hostname lookalikes (`localhost.example.com`, `127.0.0.1.evil`);
- non-HTTP schemes (`ftp://`);
- embedded credentials (`http://user@127.0.0.1`).

The shared gateway and the existing discovery flow are unchanged. The in-editor
panel needs no running game or editor bridge connection, and it never writes a
config file on the user's behalf — it only generates and copies the snippet.

## Manual equivalent

If you prefer to write the config yourself, add the HTTP server entry for your
client:

```json
{
  "mcpServers": {
    "dcc-mcp-godot": {
      "type": "http",
      "url": "http://127.0.0.1:9765/mcp"
    }
  }
}
```

Codex uses the TOML form:

```toml
[mcp_servers.dcc-mcp-godot]
url = "http://127.0.0.1:9765/mcp"
```

Keep the endpoint on the loopback interface; do not substitute a LAN address,
container hostname, or public URL.
