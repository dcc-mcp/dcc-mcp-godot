@tool
extends RefCounted

## Test fixture for the targeted 2D capture smoke case. Reports the live 2D
## editor canvas matrix so the caller can prove a capture restored pan/zoom.

func run(_arguments: Dictionary) -> Dictionary:
	var viewport: SubViewport = EditorInterface.get_editor_viewport_2d()
	if viewport == null:
		return {"available": false}
	var transform: Transform2D = viewport.get_canvas_transform()
	var x: Vector2 = transform.x
	var y: Vector2 = transform.y
	var origin: Vector2 = transform.origin
	return {
		"available": true,
		"transform": [x.x, x.y, y.x, y.y, origin.x, origin.y],
	}
