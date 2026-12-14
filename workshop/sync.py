"""Explicitly upload the two workshop documents to an existing S3 data source."""
import argparse
from pathlib import Path
from urllib.parse import urlparse

import boto3


def main():
    args = argparse.ArgumentParser()
    args.add_argument("knowledge_base")
    args.add_argument("data_source")
    args.add_argument("destination", help="s3://bucket/prefix")
    cfg = args.parse_args()
    dest = urlparse(cfg.destination)
    if dest.scheme != "s3" or not dest.netloc:
        args.error("Expected s3://bucket/prefix")
    agent = boto3.client("bedrock-agent")
    ids = dict(knowledgeBaseId=cfg.knowledge_base, dataSourceId=cfg.data_source)
    source = agent.get_data_source(**ids)["dataSource"]["dataSourceConfiguration"]["s3Configuration"]
    prefix = (dest.path.strip("/") + "/codebuddy/").lstrip("/")
    if not source["bucketArn"].endswith(":::" + dest.netloc) or not any(
        prefix.startswith(p) for p in source.get("inclusionPrefixes") or [""]
    ):
        args.error("Destination outside this knowledge base data source")
    s3 = boto3.client("s3")
    for file in sorted((Path(__file__).resolve().parents[1] / "knowledge").glob("*.md")):
        s3.put_object(Bucket=dest.netloc, Key=prefix + file.name, Body=file.read_bytes())
    print(agent.start_ingestion_job(**ids)["ingestionJob"]["ingestionJobId"])


if __name__ == "__main__":
    main()
