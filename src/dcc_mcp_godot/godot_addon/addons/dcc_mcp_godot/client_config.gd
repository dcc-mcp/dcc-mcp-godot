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
	# A previously generated snippet is only valid for the exact client and
	# endpoint it was rendered from. Any input change must invalidate it so the
	# copy button can never copy another client's config.
	_endpoint_input.text_changed.connect(_on_endpoint_changed)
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
	_invalidate_output()
	_refresh_placeholder()


func _on_endpoint_changed(_text: String) -> void:
	_invalidate_output()


func _invalidate_output() -> void:
	# The copy button reads _output.text, so clearing it keeps a snippet from a
	# previous client or endpoint from being copied after the inputs change.
	if _output == null or _output.text.is_empty():
		return
	_output.text = ""
	_status.text = "Inputs changed. Press Generate Config again."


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
	# Mirrors validate_loopback_endpoint() in client_config.py: same accepted
	# schemes, host set and port range, so the panel and the tool agree on what
	# is a usable loopback endpoint.
	var parsed := _parse_endpoint(endpoint)
	if parsed.is_empty() or parsed.has("credentials"):
		return false
	var scheme := str(parsed.get("scheme", ""))
	if scheme != "http" and scheme != "https":
		return false
	var port := int(parsed.get("port", -1))
	if port != -1 and (port < 1 or port > 65535):
		return false
	return _is_loopback_host(str(parsed.get("host", "")))


func _is_loopback_host(host: String) -> bool:
	if host == "localhost":
		return true
	# A "127." prefix alone is not enough: 127.evil.example is not loopback.
	# Only a numeric 127.0.0.0/8 literal or the IPv6 loopback address pass.
	return _is_loopback_ipv4(host) or _is_loopback_ipv6(host)


func _is_loopback_ipv4(host: String) -> bool:
	var parts: PackedStringArray = host.split(".")
	if parts.size() != 4 or parts[0] != "127":
		return false
	for part in parts:
		if part.is_empty() or not part.is_valid_int():
			return false
		if part.length() > 1 and part.begins_with("0"):
			return false  # Python's ipaddress rejects leading zeros too.
		var octet := int(part)
		if octet < 0 or octet > 255:
			return false
	return true


func _is_loopback_ipv6(host: String) -> bool:
	var expanded := _expand_ipv6(host)
	if expanded.is_empty():
		return false
	var groups: PackedStringArray = expanded.split(":")
	if groups.size() != 8:
		return false
	for i in range(groups.size()):
		var group: String = groups[i]
		if not _is_hex_group(group):
			return false
		var value := group.hex_to_int()
		if (i < 7 and value != 0) or (i == 7 and value != 1):
			return false
	return true


func _expand_ipv6(host: String) -> String:
	# Expand the single "::" shorthand to eight hextets so ::1 and its fully
	# written form 0:0:0:0:0:0:0:1 validate identically.
	if not host.contains("::"):
		return host
	var halves: PackedStringArray = host.split("::", true, 2)
	if halves.size() != 2:
		return ""
	var left: PackedStringArray = PackedStringArray()
	var right: PackedStringArray = PackedStringArray()
	if not halves[0].is_empty():
		left = halves[0].split(":")
	if not halves[1].is_empty():
		right = halves[1].split(":")
	var missing := 8 - left.size() - right.size()
	if missing < 1:
		return ""
	var parts: PackedStringArray = PackedStringArray()
	parts.append_array(left)
	for i in range(missing):
		parts.append("0")
	parts.append_array(right)
	return ":".join(parts)


func _is_hex_group(group: String) -> bool:
	if group.is_empty() or group.length() > 4:
		return false
	for ch in group:
		if not "0123456789abcdefABCDEF".contains(ch):
			return false
	return true


func _parse_endpoint(endpoint: String) -> Dictionary:
	# Godot has no URI parser; resolve a minimal scheme://host[:port]/path form
	# into separate host and port fields so host:port and bracketed IPv6 work.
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
	if authority.contains("@"):
		return {"scheme": scheme, "credentials": true, "path": path}
	var host := ""
	var port := -1
	if authority.begins_with("["):
		var close := authority.find("]")
		if close == -1:
			return {}
		host = authority.substr(1, close - 1)
		var tail := authority.substr(close + 1)
		if not tail.is_empty():
			if not tail.begins_with(":"):
				return {}
			port = _parse_port(tail.substr(1))
	else:
		var colon := authority.find(":")
		if colon == -1:
			host = authority
		else:
			host = authority.substr(0, colon)
			port = _parse_port(authority.substr(colon + 1))
	if host.is_empty() or port == -2:
		return {}
	return {"scheme": scheme, "host": host.to_lower(), "port": port, "path": path}


func _parse_port(raw: String) -> int:
	# -1 means no port was supplied; -2 marks a malformed value that
	# _is_loopback rejects. A supplied port is range-checked there as well.
	if raw.is_empty():
		return -1
	if not raw.is_valid_int():
		return -2
	return int(raw)


func _render_snippet(format: String, endpoint: String) -> String:
	if format == "toml":
		return "[mcp_servers.%s]\nurl = %s\n" % [SERVER_NAME, _toml_string(endpoint)]
	var config := {"mcpServers": {SERVER_NAME: {"type": "http", "url": endpoint}}}
	return JSON.stringify(config, "  ") + "\n"


func _toml_string(value: String) -> String:
	return '"' + value.replace("\\", "\\\\").replace("\"", "\\\"") + '"'
