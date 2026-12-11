extends SceneTree

func _initialize() -> void:
	var capability = load("res://addons/dcc_mcp_godot/capabilities.gd").new(null)
	var clean: Dictionary = capability.execute("verify_addon_integrity", {})
	assert(clean.get("ok") == true, str(clean))
	assert(int(clean.get("verified_files", 0)) > 0)
	# Tamper with a declared addon file; the verifier must fail closed.
	var path := "res://addons/dcc_mcp_godot/plugin.cfg"
	var original := FileAccess.get_file_as_string(path)
	FileAccess.open(path, FileAccess.WRITE).store_string("[plugin]\nname=TAMPERED\n")
	var tampered: Dictionary = capability.execute("verify_addon_integrity", {})
	assert(tampered.get("ok") == false, str(tampered))
	var problems: Array = tampered.get("problems", [])
	var mismatch := false
	for problem in problems:
		if str(problem).begins_with("digest_mismatch:"): mismatch = true
	assert(mismatch)
	FileAccess.open(path, FileAccess.WRITE).store_string(original)
	print("ADDON_INTEGRITY_CHECKS=OK")
	quit(0)
