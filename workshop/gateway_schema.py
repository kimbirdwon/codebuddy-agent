"""Generate the AgentCore Lambda target definitions from the seven OpenAPI operations."""
from pathlib import Path
import textwrap

import yaml


def definitions():
    path = Path(__file__).resolve().parents[1] / "docs/api-spec.yaml"
    for route in yaml.safe_load(path.read_text("utf8"))["paths"].values():
        op = route["post"]
        name = op["operationId"]
        schema = op["requestBody"]["content"]["application/json"]["schema"]
        props = {key: {"Type": value["type"], "Description": value["description"]}
                 for key, value in schema["properties"].items()}
        required = list(schema["required"])
        if name in {"get_pull_request", "post_pr_comment", "send_slack_message", "create_jira_ticket"}:
            props["review_scope"] = {"Type": "string", "Description": "Copy the first review_scope value verbatim."}
            required.append("review_scope")
        if name == "send_slack_message":
            props["receipt"] = {"Type": "string", "Description": "Receipt returned by post_pr_comment."}
            required.append("receipt")
        yield {"Name": name, "Description": op["description"],
               "InputSchema": {"Type": "object", "Required": required, "Properties": props}}


def render():
    return textwrap.indent(yaml.safe_dump(list(definitions()), sort_keys=False, width=110), " " * 16)


if __name__ == "__main__":
    print(render(), end="")
