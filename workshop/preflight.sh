#!/usr/bin/env bash
set -euo pipefail
export AWS_DEFAULT_REGION=ap-northeast-2 AWS_PAGER=""
bucket="codebuddy-kb-$(aws sts get-caller-identity --query Account --output text)"
for key in style-guides/pep8.txt security/owasp-top10.txt; do
  aws s3api head-object --bucket "$bucket" --key "$key" --query ContentLength
done
aws s3api list-objects-v2 --bucket "$bucket" --query 'Contents[].Key' --output json |
  python3 -c 'import json,sys; keys=json.load(sys.stdin); sys.exit(0 if sorted(keys)==["security/owasp-top10.txt","style-guides/pep8.txt"] else "Use a dedicated bucket containing only the two files")'
for type in BedrockAgentCore::Harness BedrockAgentCore::Gateway BedrockAgentCore::GatewayTarget OpenSearchServerless::Collection Bedrock::KnowledgeBase; do
  aws cloudformation describe-type --type RESOURCE --type-name "AWS::$type" --query TypeName --output text
done
echo "Preflight OK"
