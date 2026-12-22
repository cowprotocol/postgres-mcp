"""Bound the text returned by restricted execute_sql without discarding the pool."""

import pytest
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import TextContent

import postgres_mcp.server as server
from postgres_mcp.sql.sql_driver import DbConnPool


@pytest.mark.asyncio
async def test_restricted_result_limits(test_postgres_connection_string, monkeypatch):
    url, _ = test_postgres_connection_string
    db = DbConnPool(url)
    monkeypatch.setattr(server, "db_connection", db)
    monkeypatch.setattr(server, "current_access_mode", server.AccessMode.RESTRICTED)

    async def query(sql: str) -> str:
        result = (await server.execute_sql(sql))[0]
        assert isinstance(result, TextContent)
        return result.text

    try:
        pool = await db.pool_connect()
        result = await query("SELECT generate_series(1, 5000) AS n")
        assert result.count("'n':") == 5000
        with pytest.raises(ToolError, match="5000 rows"):
            await server.execute_sql("SELECT generate_series(1, 5001) AS n")

        # Include brackets, repr formatting and a multi-byte character in the byte budget.
        remaining = 1024 * 1024 - len(str([{"s": "é"}]).encode())
        result = await query(f"SELECT 'é' || repeat('x', {remaining}) AS s")
        assert len(result.encode()) == 1024 * 1024
        with pytest.raises(ToolError, match="1 MiB"):
            await server.execute_sql(f"SELECT 'é' || repeat('x', {remaining + 1}) AS s")
        with pytest.raises(ToolError, match="1 MiB"):
            await server.execute_sql("SELECT repeat('x', 1024) AS s FROM generate_series(1, 2000)")

        assert await query("SELECT '[1,2]'::json AS j, '[3]'::jsonb AS b") == "[{'j': [1, 2], 'b': [3]}]"
        for aggregate in ("json_agg", "jsonb_agg"):
            with pytest.raises(ToolError, match="JSON value exceeds 1 MiB"):
                await server.execute_sql(f"SELECT {aggregate}(repeat('x', 1024)) FROM generate_series(1, 1024)")

        assert await query("SELECT 42 AS n") == "[{'n': 42}]"
        assert await db.pool_connect() is pool

        monkeypatch.setattr(server, "current_access_mode", server.AccessMode.UNRESTRICTED)
        # Reusing the pool in unrestricted mode must not retain the cursor-specific JSON guard.
        assert len(await query("SELECT to_json(repeat('x', 1048576)) AS s")) > 1024 * 1024
        result = await query("SELECT generate_series(1, 5001) AS n")
        assert result.count("'n':") == 5001
    finally:
        await db.close()
