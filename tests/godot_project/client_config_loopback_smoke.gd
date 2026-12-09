extends SceneTree
## Real-Godot behaviour check for the editor panel's loopback validation and
## stale-snippet invalidation. Instantiates client_config.gd, drives its UI
## callbacks, and prints "CASE <name> <bool>" lines the Python probe parses.
## A parse error or a crash shows up as missing cases.

const CASES: Array[String] = [
	"http://localhost:9765/mcp",
	"http://localhost:9100/mcp",
	"http://127.0.0.1:9765/mcp",
	"http://127.0.0.1:9100/mcp",
	"https://127.1.2.3/mcp",
	"http://[::1]:9765/mcp",
	"http://[0:0:0:0:0:0:0:1]/mcp",
	# Non-loopback hosts and hostname lookalikes must be rejected.
	"http://127.evil.example/mcp",
	"http://localhost.evil.com/mcp",
	"http://127.0.0.1./mcp",
	"http://192.168.1.5/mcp",
	"http://127.0.0.01/mcp",
	"http://127.999.0.1/mcp",
	# Out-of-range ports and malformed IPv6 must be rejected.
	"http://127.0.0.1:0/mcp",
	"http://127.0.0.1:99999/mcp",
	"http://[::1:9765/mcp",
	# Credentials, wrong scheme and malformed values must be rejected.
	"http://user@127.0.0.1/mcp",
	"ftp://127.0.0.1/mcp",
	"not-a-url",
]


func _report(name: String, value: bool) -> void:
	print("CASE %s %s" % [name, str(value)])


func _initialize() -> void:
	var script: GDScript = load("res://client_config.gd") as GDScript
	assert(script != null, "client_config.gd must load")
	var panel: Object = script.new()
	for endpoint in CASES:
		var loopback: bool = panel.call("_is_loopback", endpoint)
		_report("loopback:%s" % endpoint, loopback)
	_stale_snippet_cases(panel)
	quit()


## Generating for one client must not leave a copyable snippet behind after the
## client selection or the endpoint text changes. Both callbacks invalidate it.
func _stale_snippet_cases(panel: Object) -> void:
	# _ready() is not called for a detached instance, so build the UI manually.
	panel.call("_ready")
	panel.call("_on_client_selected", 0)
	panel.call("_on_generate_pressed")
	var generated: String = panel.get("_output").text
	_report("generate_produces_snippet", not generated.is_empty())

	# Switching clients must clear the previously generated snippet.
	panel.call("_on_client_selected", 1)
	_report("client_switch_clears_snippet", panel.get("_output").text.is_empty())

	# Editing the endpoint must clear a freshly generated snippet too.
	panel.call("_on_client_selected", 0)
	panel.call("_on_generate_pressed")
	panel.call("_on_endpoint_changed", "http://127.0.0.1:9100/mcp")
	_report("endpoint_edit_clears_snippet", panel.get("_output").text.is_empty())
