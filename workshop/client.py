import asyncio
from pathlib import Path
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def demo():
    here = Path(__file__).resolve().parent
    source = (here.parent / "samples/review.py").read_text("utf8")
    params = StdioServerParameters(command=sys.executable, args=[str(here / "server.py")])
    async with stdio_client(params) as streams, ClientSession(*streams) as session:
        await session.initialize()
        print([tool.name for tool in (await session.list_tools()).tools])
        for tool, args in [("analyze_complexity", {"code": source}), ("find_rule", {"rule_id": "SEC-01"})]:
            result = await session.call_tool(tool, args)
            if result.isError:
                raise RuntimeError(result.content)
            print(result.content[0].text)


if __name__ == "__main__":
    asyncio.run(demo())
