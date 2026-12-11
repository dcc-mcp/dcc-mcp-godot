extends SceneTree

func _initialize() -> void:
	var capability = load("res://addons/dcc_mcp_godot/capabilities.gd").new(null)
	var protected := [
		"res://project.godot",
		"res://override.cfg",
		"res://.godot/imported/evil.gd",
		"res://scenes/project.godot",
		"res://nested/OVERRIDE.CFG",
	]
	var checks := 0
	for path in protected:
		for action in ["create_script", "create_shader", "create_resource", "create_theme"]:
			var result: Dictionary = capability.execute(action, {"path": path})
			assert(result.has("__error__"), "%s must reject %s" % [action, path])
			checks += 1
	# A new VFX directory under a protected root must also be refused.
	var vfx: Dictionary = capability.execute("install_combat_vfx_library", {"directory": "res://.godot/injected"})
	assert(vfx.has("__error__"))
	checks += 1
	# The in-editor verifier must fail closed when the manifest is absent.
	var verify: Dictionary = capability.execute("verify_addon_integrity", {})
	assert(verify.has("__error__"))
	checks += 1
	print("WRITE_CONFINEMENT_CHECKS=%d" % checks)
	quit(0)
