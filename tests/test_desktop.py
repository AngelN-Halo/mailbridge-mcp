import asyncio, sys
from pathlib import Path
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mailbridge import setup


@pytest.mark.parametrize(
    "name,host",
    [
        ("icloud", ""),
        ("gmail", ""),
        ("yahoo", ""),
        ("mailinabox", "box.example.invalid"),
        ("imap", "mail.example.invalid"),
    ],
)
def test_stdio(tmp_path, name, host):
    path = tmp_path / "new"
    setup.create(
        path,
        "fixture@example.invalid",
        "synthetic",
        48121,
        set(),
        provider=name,
        host=host,
    )

    async def exercise():
        cfg = StdioServerParameters(
            command=sys.executable,
            args=[
                "-I",
                str(Path(__file__).resolve().parents[1] / "desktop.py"),
                str(path),
            ],
        )
        async with stdio_client(cfg) as (r, w), ClientSession(r, w) as session:
            assert (await session.initialize()).serverInfo.name == "MailBridge"
            tools = {t.name for t in (await session.list_tools()).tools}
            assert "list_folders" in tools and "draft_forward" not in tools
            import json

            response = await session.call_tool("get_capabilities", {})
            assert not response.isError
            policy = (
                response.structuredContent
                if response.structuredContent is not None
                else json.loads(response.content[0].text)
            )
            assert (
                policy["provider"] == name
                and policy["read_only"]
                and not policy["send"]
            )
            assert (await session.call_tool("draft_forward", {})).isError

    asyncio.run(asyncio.wait_for(exercise(), 15))
