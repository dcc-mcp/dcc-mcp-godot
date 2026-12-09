extends SceneTree

# Proves the host refuses writes that traverse a symlink, even when the
# spelling stays inside res:// and no protected component appears in the path.
# The OUTSIDE dest is created by the Python test with DirAccess.make_link_absolute.

func _initialize() -> void:
	var capability = load("res://addons/dcc_mcp_godot/capabilities.gd").new(null)
	var checks := 0
	# A symlinked directory at res://linked points outside the project. A write
	# to res://linked/escape.gd must be refused before FileAccess follows it.
	for action in ["create_script", "create_shader", "create_resource", "create_theme"]:
		var result: Dictionary = capability.execute(action, {"path": "res://linked/escape.dat"})
		assert(result.has("__error__"), "%s must reject a symlinked directory" % action)
		checks += 1
	# A symlinked file itself must also be refused as an edit target.
	var linked_file: Dictionary = capability.execute("edit_script", {"path": "res://linked_file.gd", "source": "x"})
	assert(linked_file.has("__error__"), "edit must reject a symlinked file")
	checks += 1
	# A normal nested path must still be allowed by the symlink walk.
	var write_error: Dictionary = capability.execute("create_script", {"path": "res://ordinary.gd", "source": "extends Node\n"})
	assert(not write_error.has("__error__"), str(write_error))
	checks += 1
	print("WRITE_CONFINEMENT_SYMLINK_CHECKS=%d" % checks)
	quit(0)
