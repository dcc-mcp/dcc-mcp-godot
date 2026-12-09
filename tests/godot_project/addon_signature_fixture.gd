extends SceneTree

# Proves the in-editor verifier checks the HMAC when a signature is required.
# A "signed": true flag without a matching key must never be accepted.
# Always quits so an assertion failure cannot hang the headless main loop.

func _initialize() -> void:
	var capability = load("res://addons/dcc_mcp_godot/capabilities.gd").new(null)
	var checks := 0
	var failures: Array[String] = []

	# Manifest claims signed=true but the caller supplies the wrong key.
	var wrong_key: Dictionary = capability.execute("verify_addon_integrity", {
		"require_signature": true, "signing_key": "wrong-key"
	})
	if not wrong_key.has("__error__"): failures.append("wrong_key_accepted")
	checks += 1

	# With the correct key the signature verifies and checksums still pass.
	var correct_key: Dictionary = capability.execute("verify_addon_integrity", {
		"require_signature": true, "signing_key": "release-secret"
	})
	if correct_key.get("ok") != true or correct_key.get("signature_verified") != true:
		failures.append("correct_key_rejected:%s" % str(correct_key))
	checks += 1

	# Without require_signature, checksum verification still succeeds.
	var checksum_only: Dictionary = capability.execute("verify_addon_integrity", {})
	if checksum_only.get("ok") != true: failures.append("checksum_only_rejected:%s" % str(checksum_only))
	checks += 1

	if failures.is_empty():
		print("ADDON_SIGNATURE_CHECKS=%d" % checks)
		quit(0)
	else:
		print("ADDON_SIGNATURE_FAILURES=%s" % ",".join(failures))
		quit(1)
