"""Reserve external writes per PR revision. A pending write needs reconciliation."""
import json
import os
import time

import boto3
from botocore.exceptions import ClientError


def delivered(attrs, kind):
    table = boto3.resource("dynamodb").Table(os.environ["DELIVERY_TABLE"])
    key = {"id": f"{attrs['pr']}:{attrs['sha']}:{kind}"}
    return "receipt" in table.get_item(Key=key, ConsistentRead=True).get("Item", {})


def once(attrs, kind, send):
    if kind == "slack" and not delivered(attrs, "comment"):
        raise ValueError("Post the review first")
    table = boto3.resource("dynamodb").Table(os.environ["DELIVERY_TABLE"])
    key = {"id": f"{attrs['pr']}:{attrs['sha']}:{kind}"}
    try:
        table.put_item(Item={**key, "expires": int(time.time()) + 86400},
                       ConditionExpression="attribute_not_exists(id)")
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
        item = table.get_item(Key=key, ConsistentRead=True)["Item"]
        if "receipt" not in item:
            raise RuntimeError("Delivery pending, verify destination before retrying")
        return json.loads(item["receipt"])
    result = send()
    table.update_item(Key=key, UpdateExpression="SET receipt = :r",
                      ExpressionAttributeValues={":r": json.dumps(result)})
    return result
