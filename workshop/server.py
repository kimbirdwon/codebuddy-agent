"""Local, read-only stdio tools. No credentials or cloud calls."""
from pathlib import Path
import sys

from mcp.server.fastmcp import FastMCP

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lambda"))
from shared.review import estimate_complexity

server = FastMCP("CodeBuddy")


@server.tool()
def analyze_complexity(code: str) -> dict:
    """Measure Python function branching without executing source."""
    if len(code) > 20000:
        raise ValueError("Split code into smaller functions")
    return estimate_complexity(code)


@server.tool()
def find_rule(rule_id: str) -> str:
    """Look up a workshop rule by its ID, PY-01 or SEC-01."""
    for file in sorted((ROOT / "knowledge").glob("*.md")):
        rule = file.read_text("utf8")
        if rule_id in rule.splitlines()[0].split():
            return rule
    return "No matching rule"


if __name__ == "__main__":
    server.run(transport="stdio")
