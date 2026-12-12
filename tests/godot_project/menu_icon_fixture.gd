@tool
extends "res://addons/dcc_mcp_godot/plugin.gd"

# Exercise the real toolbar lifecycle without starting a bridge or a debugger.
func _enter_tree() -> void:
	# Disable and re-enable while the first import may still be pending.
	_setup_menu()
	_teardown_menu()
	print("ICON_PENDING_AFTER_TEARDOWN=", _waiting_for_icon())
	_setup_menu()
	print("ICON_AT_SETUP=", _menu_button.icon != null)


func _waiting_for_icon() -> bool:
	var reimported := get_editor_interface().get_resource_filesystem().resources_reimported
	return reimported.is_connected(_on_menu_resources_reimported)


func _process(_delta: float) -> void:
	pass


func _exit_tree() -> void:
	print("ICON_PENDING_AFTER_IMPORT=", _waiting_for_icon())
	var texture := _menu_button.icon
	if texture != null and _menu_button.has_theme_constant_override("icon_max_width"):
		print("ICON_AFTER_IMPORT=", texture.resource_path)
	_teardown_menu()
