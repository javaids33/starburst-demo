import importlib

import pytest

jr = importlib.import_module('console_api.features.jobs.router')


class _Ctx:
    class log:
        @staticmethod
        def warning(*a, **k): ...

    class registry:
        @staticmethod
        def service(name):
            class L:
                async def check(self, statements, catalog, schema):
                    d = {"idx": 0, "severity": "warning", "message": "DELETE without WHERE"}
                    return {"diagnostics": [d], "io": []}
            return L()


@pytest.mark.asyncio
async def test_lint_reads_sql_lint_diagnostics():
    out = await jr._lint(_Ctx(), [{"kind": "sql", "sql": "DELETE FROM t"}], None, None)
    assert out and out[0]["message"] == "DELETE without WHERE"
