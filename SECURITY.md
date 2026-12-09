# Security Policy

## Supported versions

Security fixes are applied to the latest published release of `dcc-mcp-godot`.
Older releases receive fixes only when a published advisory explicitly says so.

## Reporting a vulnerability

Please report suspected vulnerabilities through a **private** channel, never in
a public GitHub issue, pull request, or discussion:

- Use GitHub's **private vulnerability reporting** ("Report a vulnerability")
  on this repository when it is enabled, or
- email the maintainer privately using the address published on the project's
  GitHub profile.

Include the affected version, the host platform and Godot version, a minimal
reproduction, the impact you observed, and any suggested fix. You should receive
an acknowledgement within five working days. We will coordinate disclosure and
credit with you before publishing an advisory.

## Local security model

The adapter binds its editor bridge and MCP gateway to loopback only. An
optional rotating token (enabled by default) authenticates the editor's bridge
connection; rotating or revoking it drops idle sessions as well as active ones,
and a background watcher applies cross-process changes without waiting for the
editor to send another message. Token files are accepted only from a regular,
non-linked, owner-only file; a credential supplied through the environment
cannot be "rotated" by rewriting the file, and those commands refuse instead of
reporting a change that did not happen. A write-confinement denylist forbids
AI-facing write tools from touching `project.godot`, `override.cfg`, and
`.godot/`; targets are resolved before the check and any symlink component is
refused, so a `res://` path cannot redirect a write outside the project. Addon
installs are owned by SHA-256 receipts, and release artifacts carry a checksum
manifest that the in-editor verifier checks before accepting an update. A
release install fails closed when its shipped manifest is missing or invalid
rather than re-generating a digest from the content being installed; preserved
unowned files are tolerated so upgrades still complete. Godot-generated `.uid`
metadata is excluded because it is derived on import. In-editor reload is gated
on a passing full-tree integrity check, and when a signing key is configured a
valid HMAC signature is required before an update is accepted. These controls
reduce risk but are not a sandbox; run the editor with the privileges you would
accept for any local scripting tool.

## Disclosure process

1. The maintainer confirms the report, determines affected versions, and
   prepares a fix on a private branch.
2. A GitHub Security Advisory is drafted with a CVE request where appropriate.
3. Once the fix is released, the advisory is published with reproduction,
   impact, affected/fixed versions, and contributor credit.
4. Users should upgrade to the fixed release before the advisory's public
   disclosure date.

## Scope

In scope: the loopback bridge, the installer and receipt system, the addon
verifier and update path, and the write-confinement policy. Out of scope:
vulnerabilities in Godot itself, in third-party addons installed by the user,
or in a project's own scripts.
