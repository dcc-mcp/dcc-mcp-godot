import runpy
import sys
from types import ModuleType
from unittest.mock import Mock

import pytest

from dcc_mcp_godot import install_contract

SCHEMA_ERRORS = (KeyError, OSError, RuntimeError, TypeError, ValueError)


@pytest.mark.parametrize("value", [7, "7"])
def test_document_version_prefers_core(monkeypatch, value):
    loader = Mock()
    monkeypatch.setattr(install_contract, "install_sop_report_schema_version", lambda: value)
    monkeypatch.setattr(install_contract, "load_install_sop_schema", loader)

    assert install_contract._document_schema_version() == 7
    loader.assert_not_called()


@pytest.mark.parametrize("error", SCHEMA_ERRORS)
def test_document_version_core_failure_reads_schema(monkeypatch, error):
    loader = Mock(return_value={"properties": {"schema_version": {"const": "7"}}})
    monkeypatch.setattr(
        install_contract, "install_sop_report_schema_version", Mock(side_effect=error("schema"))
    )
    monkeypatch.setattr(install_contract, "load_install_sop_schema", loader)

    assert install_contract._document_schema_version() == 7
    loader.assert_called_once_with()


@pytest.mark.parametrize("core_error", SCHEMA_ERRORS)
@pytest.mark.parametrize("local_error", SCHEMA_ERRORS)
def test_document_version_both_readers_fail(monkeypatch, core_error, local_error):
    monkeypatch.setattr(
        install_contract, "install_sop_report_schema_version", Mock(side_effect=core_error())
    )
    monkeypatch.setattr(
        install_contract, "load_install_sop_schema", Mock(side_effect=local_error())
    )

    assert install_contract._document_schema_version() == 1


@pytest.mark.parametrize(
    "schema",
    [{}, {"properties": {}}, {"properties": {"schema_version": {}}}],
)
def test_document_version_missing_schema_fields(monkeypatch, schema):
    monkeypatch.setattr(install_contract, "install_sop_report_schema_version", None)
    monkeypatch.setattr(install_contract, "load_install_sop_schema", lambda: schema)

    assert install_contract._document_schema_version() == 1


def test_document_version_without_core_helper(monkeypatch):
    monkeypatch.setattr(install_contract, "install_sop_report_schema_version", None)
    monkeypatch.setattr(
        install_contract,
        "load_install_sop_schema",
        lambda: {"properties": {"schema_version": {"const": 7}}},
    )

    assert install_contract._document_schema_version() == 7


def test_document_version_without_core_readers(monkeypatch):
    monkeypatch.setattr(install_contract, "install_sop_report_schema_version", None)
    monkeypatch.setattr(install_contract, "load_install_sop_schema", None)

    assert install_contract._document_schema_version() == 1


@pytest.mark.parametrize("core_error", [KeyError, OSError])
@pytest.mark.parametrize("local_failure", [False, True])
def test_import_resolves_document_version_without_escaping(monkeypatch, core_error, local_failure):
    deployment = ModuleType("dcc_mcp_core.deployment")
    deployment.install_sop_report_schema_version = Mock(side_effect=core_error())
    sop = ModuleType("dcc_mcp_core.deployment.install_sop")
    for name in (
        "INSTALL_EXIT_INSTALL",
        "INSTALL_EXIT_OK",
        "INSTALL_EXIT_PREFLIGHT",
        "INSTALL_EXIT_REQUIRES_RESTART",
        "INSTALL_EXIT_VERIFY",
    ):
        setattr(sop, name, getattr(install_contract, name))
    loader = Mock(return_value={"properties": {"schema_version": {"const": 7}}})
    if local_failure:
        loader.side_effect = OSError("unreadable schema")
    sop.load_install_sop_schema = loader
    monkeypatch.setitem(sys.modules, "dcc_mcp_core.deployment", deployment)
    monkeypatch.setitem(sys.modules, "dcc_mcp_core.deployment.install_sop", sop)

    namespace = runpy.run_path(
        install_contract.__file__, run_name="dcc_mcp_godot._install_contract_probe"
    )

    assert namespace["INSTALL_SOP_DOCUMENT_SCHEMA_VERSION"] == (1 if local_failure else 7)
    deployment.install_sop_report_schema_version.assert_called_once_with()
    loader.assert_called_once_with()
