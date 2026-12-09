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
