import re

import pytest

from console_api.core.trino import QueryResult, TrinoError


class StatefulTrino:
    """Tiny fake of a Trino with dynamic catalogs. CREATE fails when the SQL contains 'jdbc:bad'."""

    def __init__(self, live=("system", "jmx", "tpch")):
        self.live = {c: "x" for c in live}
        self.sql: list[str] = []

    async def execute(self, sql, **kw):
        self.sql.append(sql)
        m = re.match(r'DROP CATALOG IF EXISTS "(\w+)"', sql)
        if m:
            self.live.pop(m.group(1), None)
            return QueryResult(state="FINISHED")
        m = re.match(r'CREATE CATALOG "(\w+)" USING (\w+)', sql)
        if m:
            if "jdbc:bad" in sql:
                return QueryResult(state="FAILED", error=TrinoError("Invalid JDBC URL: jdbc:bad", "X", "USER_ERROR"))
            self.live[m.group(1)] = m.group(2)
            return QueryResult(state="FINISHED")
        if "system.metadata.catalogs" in sql:
            return QueryResult(state="FINISHED", rows=[[k, v] for k, v in self.live.items()])
        if sql.startswith("SHOW SCHEMAS"):
            return QueryResult(state="FINISHED", rows=[["default"], ["information_schema"]])
        return QueryResult(state="FINISHED")


@pytest.fixture
def trino():
    return StatefulTrino()
