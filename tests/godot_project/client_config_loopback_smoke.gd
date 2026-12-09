extends SceneTree
## Real-Godot behaviour check for the editor panel's loopback validation.
## Instantiates client_config.gd and calls its validator; prints one
## "CASE <bool> <endpoint>" line per case, then exits. The Python probe parses
## those lines, so a parse error or a crash shows up as missing cases.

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


func _initialize() -> void:
	var script: GDScript = load("res://client_config.gd") as GDScript
	assert(script != null, "client_config.gd must load")
	var panel: Object = script.new()
	for endpoint in CASES:
		var loopback: bool = panel.call("_is_loopback", endpoint)
		print("CASE %s %s" % [str(loopback), endpoint])
	quit()
