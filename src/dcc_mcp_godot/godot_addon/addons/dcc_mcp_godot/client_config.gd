@tool
extends PanelContainer
## Editor dock that generates a loopback-only MCP client config from a selection.
## Kept independent of the bridge: it needs no running game or native editor call.

signal config_generated(client_name: String, snippet: String)

const SERVER_NAME := "dcc-mcp-godot"
const DEFAULT_GATEWAY_PORT := 9765
const GATEWAY_PORT_ENV := "DCC_MCP_GATEWAY_PORT"
const MCP_PATH := "/mcp"

# Single source of truth mirrored from dcc_mcp_godot/client_config.py. The
# Python contract test keeps these IDs, names, targets and formats in sync.
const CLIENTS: Array[Dictionary] = [
	{"id": "claude-code", "name": "Claude Code", "target": ".mcp.json", "format": "json"},
	{"id": "codex", "name": "Codex", "target": "~/.codex/config.toml", "format": "toml"},
	{"id": "cursor", "name": "Cursor", "target": ".cursor/mcp.json", "format": "json"},
]

var _client_option: OptionButton
var _endpoint_input: LineEdit
var _output: TextEdit
var _status: Label
var _selected_index := 0


func _init() -> void:
	custom_minimum_size = Vector2(360, 0)


func _ready() -> void:
	var container := VBoxContainer.new()
	container.set_anchors_preset(Control.PRESET_FULL_RECT)
	container.add_theme_constant_override("separation", 8)
	add_child(container)

	var title := Label.new()
	title.text = "MCP Client Configuration"
	title.add_theme_font_size_override("font_size", 16)
	container.add_child(title)

	var hint := Label.new()
	hint.text = "Point a supported client at this project's loopback gateway."
	hint.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	container.add_child(hint)

	var form := GridContainer.new()
	form.columns = 2
	container.add_child(form)

	form.add_child(Label.new())
	var _spacer := Label.new()
	_spacer.text = ""
	form.add_child(_spacer)

	var client_label := Label.new()
	client_label.text = "Client"
	form.add_child(client_label)
	_client_option = OptionButton.new()
	_client_option.custom_minimum_size = Vector2(220, 0)
	for i in CLIENTS.size():
		_client_option.add_item(str(CLIENTS[i].get("name", "")), i)
	_client_option.item_selected.connect(_on_client_selected)
	form.add_child(_client_option)

	var endpoint_label := Label.new()
	endpoint_label.text = "Endpoint"
	form.add_child(endpoint_label)
	_endpoint_input = LineEdit.new()
	_endpoint_input.custom_minimum_size = Vector2(220, 0)
	_endpoint_input.placeholder_text = _default_endpoint()
	_endpoint_input.tooltip_text = "Loopback only (http://127.0.0.1 or localhost). Leave blank for the gateway."
	form.add_child(_endpoint_input)

	var generate_button := Button.new()
	generate_button.text = "Generate Config"
	generate_button.pressed.connect(_on_generate_pressed)
	container.add_child(generate_button)

	var copy_button := Button.new()
	copy_button.text = "Copy to Clipboard"
	copy_button.pressed.connect(_on_copy_pressed)
	container.add_child(copy_button)

	var output_label := Label.new()
	output_label.text = "Config snippet"
	container.add_child(output_label)
	_output = TextEdit.new()
	_output.custom_minimum_size = Vector2(0, 180)
	_output.editable = false
	_output.placeholder_text = "Select a client and press Generate Config."
	container.add_child(_output)

	_status = Label.new()
	_status.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	container.add_child(_status)

	_refresh_placeholder()


func _on_client_selected(index: int) -> void:
	_selected_index = index
	_refresh_placeholder()


func _refresh_placeholder() -> void:
	_endpoint_input.placeholder_text = _default_endpoint()


func _default_endpoint() -> String:
	var port := DEFAULT_GATEWAY_PORT
	var raw := OS.get_environment(GATEWAY_PORT_ENV).strip_edges()
	if not raw.is_empty() and raw.is_valid_int():
		var parsed := int(raw)
		if parsed > 0 and parsed < 65536:
			port = parsed
	return "http://127.0.0.1:%d%s" % [port, MCP_PATH]


func _endpoint_text() -> String:
	var typed := _endpoint_input.text.strip_edges()
	return typed if not typed.is_empty() else _default_endpoint()


func _on_generate_pressed() -> void:
	var client: Dictionary = CLIENTS[_selected_index]
	var endpoint := _endpoint_text()
	if not _is_loopback(endpoint):
		_status.text = "Only loopback endpoints (127.0.0.1 / localhost) are allowed."
		_output.text = ""
		return
	var snippet := _render_snippet(str(client.get("format", "json")), endpoint)
	_output.text = snippet
	var name := str(client.get("name", "client"))
	_status.text = "Save to %s, then restart %s." % [str(client.get("target", "")), name]
	config_generated.emit(name, snippet)


func _on_copy_pressed() -> void:
	if _output.text.is_empty():
		_status.text = "Generate a config before copying."
		return
	DisplayServer.clipboard_set(_output.text)
	_status.text = "Copied to clipboard."


func _is_loopback(endpoint: String) -> bool:
	var parsed := _parse_endpoint(endpoint)
	if parsed.is_empty() or parsed.has("@"):
		return false
	var scheme := str(parsed.get("scheme", "")).to_lower()
	if scheme != "http" and scheme != "https":
		return false
	var host := str(parsed.get("host", "")).to_lower()
	if host == "localhost":
		return true
	# Literal IPv4/IPv6 loopback only. Reject trailing-dot and hostname lookalikes.
	return host == "127.0.0.1" or host == "::1" or host.begins_with("127.")


func _parse_endpoint(endpoint: String) -> Dictionary:
	# Godot has no URI parser; resolve a minimal scheme://host[:port]/path form.
	var rest := endpoint
	var scheme := ""
	if rest.begins_with("http://"):
		scheme = "http"
		rest = rest.substr(7)
	elif rest.begins_with("https://"):
		scheme = "https"
		rest = rest.substr(8)
	else:
		return {}
	var authority_end := rest.find("/")
	var authority := rest if authority_end == -1 else rest.substr(0, authority_end)
	var path := "" if authority_end == -1 else rest.substr(authority_end)
	if authority.is_empty():
		return {}
	return {"scheme": scheme, "host": authority, "path": path}


func _render_snippet(format: String, endpoint: String) -> String:
	if format == "toml":
		return "[mcp_servers.%s]\nurl = %s\n" % [SERVER_NAME, _toml_string(endpoint)]
	var config := {"mcpServers": {SERVER_NAME: {"type": "http", "url": endpoint}}}
	return JSON.stringify(config, "  ") + "\n"


func _toml_string(value: String) -> String:
	return '"' + value.replace("\\", "\\\\").replace("\"", "\\\"") + '"'
