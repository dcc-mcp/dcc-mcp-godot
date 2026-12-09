"""Host-free coverage for the resource-preview probe's workspace byte counter.

The windowed probe polls the editor's workspace while it runs. Transient shader
cache files can be evicted between directory enumeration and stat, so a normal
cache cleanup must not crash the probe (which would skip every later CI lane).
"""

from __future__ import annotations

from pathlib import Path

import probe_resource_previews as probe


def test_sum_file_sizes_totals_regular_files(tmp_path: Path) -> None:
    (tmp_path / "a.bin").write_bytes(b"12345")
    (tmp_path / "b.bin").write_bytes(b"123")
    assert probe.sum_file_sizes([tmp_path]) == 8


def test_sum_file_sizes_skips_files_evicted_mid_walk(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "stable.bin").write_bytes(b"12345")
    gone = tmp_path / "evicted.tmp"
    gone.write_bytes(b"123")

    real_stat = Path.stat

    def stat_skipping_evicted(self: Path, *args, **kwargs):
        if self == gone:
            raise FileNotFoundError(self)
        return real_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", stat_skipping_evicted)
    # The vanished shader-cache file must be ignored, not crash the probe.
    assert probe.sum_file_sizes([tmp_path]) == 5
