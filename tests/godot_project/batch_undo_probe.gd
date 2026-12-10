@tool
extends RefCounted

# Editor-side observations for the atomic batch rollback regressions. These read
# the editor UndoRedoManager's own mirror stacks, which a raw UndoRedo.undo()
# leaves stale. Kept as a tool script so the probe can drive it over MCP.

func snapshot(_arguments: Dictionary) -> Dictionary:
	var manager = EditorInterface.get_editor_undo_redo()
	var root = EditorInterface.get_edited_scene_root()
	var history_id: int = (
		manager.get_object_history_id(root)
		if root != null
		else manager.GLOBAL_HISTORY
	)
	var history = manager.get_history_undo_redo(history_id)
	return {
		"history_id": history_id,
		"history_count": history.get_history_count(),
		"current_action": history.get_current_action(),
		"version": history.get_version(),
	}


# Report the owner path of a node and every descendant. remove_child clears owner
# on the whole subtree, so this is used to verify that a rolled-back delete
# restores ownership for descendants (not just the deleted node itself).
func subtree_owners(arguments: Dictionary) -> Dictionary:
	var root = EditorInterface.get_edited_scene_root()
	var node = root.get_node_or_null(NodePath(str(arguments.get("node_path", ""))))
	if node == null:
		return {"__error__": "Node not found"}
	var owners := {}
	_collect_owners(node, String(node.name), owners)
	return {"owners": owners}


func _collect_owners(node: Node, rel: String, output: Dictionary) -> void:
	output[rel] = node.owner.get_path() if node.owner != null else ""
	for child in node.get_children():
		_collect_owners(child, rel + "/" + String(child.name), output)


# Resolve the editor manager's history id for any scene node. Used to confirm a
# replayed batch stays on the scene history when its first target was deleted.
func history_id_for(arguments: Dictionary) -> Dictionary:
	var manager = EditorInterface.get_editor_undo_redo()
	var root = EditorInterface.get_edited_scene_root()
	var node = root.get_node_or_null(NodePath(str(arguments.get("node_path", "."))))
	if node == null:
		return {"__error__": "Node not found"}
	return {"history_id": manager.get_object_history_id(node)}
