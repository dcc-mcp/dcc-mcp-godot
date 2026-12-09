extends SceneTree

# Proves the host refuses writes that traverse a symlink, even when the
# spelling stays inside res:// and no protected component appears in the path.
# The OUTSIDE dest is created by the Python test with DirAccess.make_link_absolute.

var failure := ""
var _capability


func _expect_symlink_denial(action: String, params: Dictionary) -> void:
	var result: Dictionary = _capability.execute(action, params)
	var message := str(result.get("__error__", ""))
	if not message.contains("symbolic link"):
		failure = "%s: expected symlink denial, got %s" % [action, message]


func _initialize() -> void:
	_capability = load("res://addons/dcc_mcp_godot/capabilities.gd").new(null)
	var checks := 0
	# A symlinked directory at res://linked points outside the project. Use a
	# valid extension for each action so rejection proves symlink protection,
	# not merely extension validation.
	_expect_symlink_denial("create_script", {"path": "res://linked/escape.gd"})
	_expect_symlink_denial("create_shader", {"path": "res://linked/escape.gdshader"})
	_expect_symlink_denial("create_resource", {"path": "res://linked/escape.tres"})
	_expect_symlink_denial("create_theme", {"path": "res://linked/escape.tres"})
	checks += 4
	# A symlinked file itself must also be refused as an edit target.
	_expect_symlink_denial("edit_script", {"path": "res://linked_file.gd", "source": "extends Node\n"})
	checks += 1
	# A normal nested path must still be permitted by the symlink walk. Check
	# the confinement decision directly so this headless fixture does not depend
	# on EditorInterface's resource filesystem scan (unavailable headless).
	if not _capability._write_is_confined("res://ordinary.gd"):
		failure = "ordinary path was refused: %s" % _capability._write_confinement_error("res://ordinary.gd")
	checks += 1
	if failure.is_empty():
		print("WRITE_CONFINEMENT_SYMLINK_CHECKS=%d" % checks)
		quit(0)
	else:
		print("WRITE_CONFINEMENT_SYMLINK_FAILURE=%s" % failure)
		quit(1)
