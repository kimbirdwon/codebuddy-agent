# CodeBuddy 처음부터 다시 실행하기

2026-12-15 실습 기준 · 브랜치 `perf/review-optimization` · 서울 리전 `ap-northeast-2`

**읽는 순서** 1~8절은 최종 코드로 재구축하는 절차다. 이미 실험을 마쳤다면 8.1절에서 실제 이력과 증빙을 확인한 뒤 9절로 간다. 이번 측정 스택은 `codebuddy`다. 이전 `codebuddy-agentcore` 스택의 잔존 여부도 따로 확인한다. 이 문서의 `codebuddy-final.zip`은 재구축용 파일명이다. 1차 개선용 `codebuddy-perf.zip`과 구분한다.

| 단계 | 이번 실습에서 확인한 결과 |
|---|---|
| Bedrock 모델 | Claude Sonnet 4.6 응답 OK, Titan V2 임베딩 1,024차원 |
| AgentCore | 별도 CodeBuddyTest Harness가 READY, 호출 결과 CodeBuddy OK |
| 문서 | S3에 PEP 8과 OWASP 파일 두 개 업로드 |
| 외부 서비스 | 개별 연결 테스트 후 PR #5 자동 리뷰로 Jira 버그 KAN-5 생성 및 Slack #codebuddy-alerts 수신 확인 |
| 인증 | Secrets Manager에 네 값 저장. 서명 없는 요청 403, 서명된 ping 200, GitHub App 댓글 등록 확인 |
| 배포 | codebuddy 스택에서 문서 2개 인덱싱, 실패 0개. PEP 8과 OWASP A01 검색 확인. [IAM 수정 후 PR #5 재검증](troubleshooting-invoke-harness.md) 성공 |

이 계정에서 Bedrock Agents Classic의 CreateAgent와 InvokeInlineAgent가 유지 관리 모드로 거절돼 AgentCore를 사용했다. 모델 호출과 Knowledge Base는 각각 따로 확인한다. 아래의 배포는 새 Harness, Gateway, Lambda, API Gateway, OpenSearch Serverless, Knowledge Base 및 데이터 소스를 만든다. **별도 테스트 Harness나 OpenSearch 컬렉션을 미리 만들 필요가 없다.**

## 1. AWS 계정과 모델 확인

AWS 콘솔에서 서울 리전을 선택하고 CloudShell을 연다. 아래에서 Windows라고 표시한 부분 외에는 모두 CloudShell Bash 명령이다. 새 세션마다 이 블록을 다시 실행한다. 실습 전 비용 예산과 알림을 설정하고 테스트용 코드만 사용한다. 글로벌 추론 프로파일은 다른 리전으로 요청을 보낼 수 있다.

```bash
cd "$HOME"
export AWS_REGION=ap-northeast-2 AWS_DEFAULT_REGION=ap-northeast-2 AWS_PAGER=""
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
DOC_BUCKET="codebuddy-kb-$ACCOUNT"
ARTIFACT_BUCKET="codebuddy-artifacts-$ACCOUNT"
STACK=codebuddy
echo "$ACCOUNT" "$AWS_REGION" "$DOC_BUCKET" "$ARTIFACT_BUCKET"
aws --version
python3 -c 'import boto3, requests'
```

계정이 맞는지 확인한다. Python 모듈이 없으면 `python3 -m pip install --user boto3 requests`를 실행한다. 리소스 조회와 생성, 역할 전달, CloudFormation 배포 권한이 필요하다. 오류가 나면 해당 단계에서 멈춰 원인을 확인한다.

아래 조회에서 빈 목록이 나오는 것은 정상이다. 실제 모델 테스트 두 건에는 호출 비용이 든다.

```bash
aws bedrock-agentcore-control list-harnesses
aws bedrock-agentcore-control list-gateways
aws bedrock-agent list-knowledge-bases
python3 - <<'PY'
import boto3, json
c = boto3.client("bedrock-runtime")
r = c.converse(modelId="global.anthropic.claude-sonnet-4-6",
    messages=[{"role":"user","content":[{"text":"Reply only OK"}]}],
    inferenceConfig={"maxTokens":16})
print(r["output"]["message"]["content"])
r = c.invoke_model(modelId="amazon.titan-embed-text-v2:0",
    contentType="application/json", body=json.dumps({"inputText":"Python naming conventions","dimensions":1024}))
print("Dimensions", len(json.load(r["body"])["embedding"]))
PY
```

테스트 당시 별도 Harness에서 ListEvents 거절이 발생했다. 같은 오류가 나면 오류에 표시된 실행 역할과 해당 메모리 ARN의 접근 권한을 확인한다. READY는 생성 완료를 뜻하며 실제 호출 성공은 별도로 확인한다.

## 2. Windows에서 파일 준비

PowerShell에서 저장소 루트로 이동한다. 변경 사항이 있다면 먼저 보존한다. 새 PC에서는 해당 브랜치가 있는 저장소나 백업을 준비한다. 아래는 Python 3과 pip가 있는 환경에서 현재 작업 폴더의 코드를 패키징하는 방법이다. 기존 ZIP이 있으면 별도로 보관한 뒤 실행한다.

```powershell
Set-Location C:\dev\codebuddy-agent
git status -sb
git switch perf/review-optimization
if ($LASTEXITCODE -ne 0) { throw 'Branch unavailable' }
@'
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZIP_DEFLATED
import subprocess, sys
with ZipFile("codebuddy-docs.zip","w",ZIP_DEFLATED) as z:
    for key in ("style-guides/pep8.txt","security/owasp-top10.txt"):
        z.write(Path("knowledge")/key,key)
with TemporaryDirectory() as d:
    root = Path(d)
    deps = root/"deps"
    subprocess.run([sys.executable,"-m","pip","install","--platform","manylinux2014_x86_64",
        "--implementation","cp","--python-version","3.12","--only-binary=:all:",
        "-r","lambda/requirements.txt","-t",str(deps)],check=True)
    with ZipFile(root/"functions.zip","w",ZIP_DEFLATED) as z:
        for p in deps.rglob("*"):
            if p.is_file() and "__pycache__" not in p.parts and p.relative_to(deps).parts[0] != "bin":
                z.write(p,p.relative_to(deps))
        for p in Path("lambda").rglob("*.py"):
            z.write(p,p.relative_to("lambda"))
    template = Path("cloudformation/template.yaml").read_text(encoding="utf8")
    assert "CodeUri: ../lambda/" in template
    with ZipFile("codebuddy-final.zip","w") as z:
        z.write(root/"functions.zip","functions.zip")
        z.writestr("template.yaml",template.replace("CodeUri: ../lambda/","CodeUri: functions.zip"))
        z.writestr("check_deployment.py",Path("workshop/check_deployment.py").read_text(encoding="utf8"))
        z.writestr("preflight.sh",Path("workshop/preflight.sh").read_text(encoding="utf8"))
with ZipFile("codebuddy-final.zip") as z:
    assert z.testzip() is None
    print(z.namelist())
'@ | python -
```

두 ZIP을 CloudShell의 작업 → 파일 업로드로 홈 디렉터리에 올린다. 문서가 이미 S3에 있으면 배포 ZIP만 올린다. Windows용 라이브러리가 섞이지 않도록 Lambda용 Linux 패키지를 따로 받는다. 이 경로에서는 Docker가 필요 없다.

## 3. 지식 문서 전용 S3

처음에만 아래 명령으로 버킷을 만든다. 이미 본인 계정에 있으면 생성은 생략한다. 다른 사람이 소유한 이름이면 중단한다.

```bash
aws s3 mb "s3://$DOC_BUCKET" --region "$AWS_REGION"
```

처음 업로드하거나 문서를 교체할 때만 다음 블록을 실행한다. 두 파일은 저장소의 실습용 요약 자료다.

```bash
unzip "$HOME/codebuddy-docs.zip" -d "$HOME/codebuddy-docs"
for key in style-guides/pep8.txt security/owasp-top10.txt; do
  aws s3 cp "$HOME/codebuddy-docs/$key" "s3://$DOC_BUCKET/$key"
done
aws s3 ls "s3://$DOC_BUCKET/" --recursive
```

두 경로만 있어야 한다. 배포 ZIP, 개인키, 기타 자료는 넣지 않는다. 실제 검색은 7절 이후에 가능하다.

## 4. GitHub, Slack, Jira 준비

### GitHub App

1. [GitHub Apps](https://github.com/settings/apps)에서 기존 앱을 열거나 New GitHub App을 선택한다. 앱 이름과 홈페이지에 사용할 저장소 URL을 입력한다. 배포 전에는 Webhook Active를 꺼 둔다.
2. Repository permissions에서 Pull requests를 Read and write로 설정하고 Pull request 이벤트를 구독한다. 이벤트 선택이 보이지 않으면 8절에서 Active를 켠 다음 설정한다.
3. General의 App ID를 기록한다. Client ID와 구분한다. Private keys → Generate a private key로 PEM을 받고 안전하게 보관한다.
4. Install App에서 내 계정과 Only select repositories를 선택해 테스트 저장소에만 설치한다. 설치 설정 URL의 installations/ 뒤 숫자가 Installation ID다. 설치 범위는 저장소 단위이므로 테스트 중 다른 PR도 처리될 수 있다.
5. PEM을 CloudShell 홈으로 업로드한다. 아래 명령은 **처음 저장할 때만** 실행한다. 숨김 입력 방식으로 만든 Webhook secret은 비밀번호 관리자에서 무작위 64자리 영숫자로 생성하고 8절에서도 같은 값을 쓴다.

```bash
cd "$HOME"
ls -1 *.pem
read -rp 'PEM filename: ' PEM
chmod 600 "$PEM" && openssl pkey -in "$PEM" -check -noout &&
aws secretsmanager create-secret --name codebuddy/github-private-key \
  --secret-string "file://$PEM" --query ARN --output text
```

### Slack과 Jira

- [Slack 앱 관리](https://api.slack.com/apps)에서 워크스페이스의 기존 앱 또는 Create New App → From scratch를 선택한다. Incoming Webhooks를 켜고 Add New Webhook to Workspace에서 전용 채널을 허용한다. 발급된 URL을 준비한다. 이 연동에는 Client Secret이나 Signing Secret이 필요 없다.
- Jira Cloud에서 소프트웨어 프로젝트를 만들고 프로젝트 키를 확인한다. 스페이스 설정 → 업무 유형에서 버그를 추가한다. 버그를 선택한 주소의 issuetypes/ 뒤 숫자를 기록한다. 이번 값은 KAN과 10006이다. 다른 프로젝트에서는 다시 확인한다.
- [Atlassian API 토큰](https://id.atlassian.com/manage-profile/security/api-tokens)에서 사이트 도메인으로 직접 호출할 수 있는 일반 API 토큰을 생성한다. 로그인 이메일과 사이트 호스트명만 준비한다. 예를 들어 team.atlassian.net처럼 경로와 https://는 뺀다.

다음 명령은 세 값 중 없는 것만 묻는다. 기존 값은 덮어쓰지 않는다. GitHub Webhook secret을 앞서 AWS에서 생성했다면 새로 만들지 않는다.

```bash
python3 - <<'PY'
import boto3, json, re
from getpass import getpass
c = boto3.client("secretsmanager")
for name in ("github-webhook","slack-webhook","jira"):
    key = "codebuddy/" + name
    try:
        print("Existing", c.describe_secret(SecretId=key)["ARN"])
        continue
    except c.exceptions.ResourceNotFoundException:
        pass
    if name == "jira":
        site = getpass("Jira host: ").strip()
        if not re.fullmatch(r"[a-zA-Z0-9-]+\.atlassian\.net",site):
            raise SystemExit("Check Jira host")
        value = json.dumps(dict(site=site,email=getpass("Email: ").strip(),token=getpass("Token: ").strip()))
    else:
        value = getpass(name + ": ").strip()
        if not value or (name == "slack-webhook" and not value.startswith("https://hooks.slack.com/services/")):
            raise SystemExit("Check input")
    print(c.create_secret(Name=key,SecretString=value)["ARN"])
PY
```

## 5. 저장 결과와 외부 연동 확인

```bash
for name in github-private-key github-webhook slack-webhook jira; do
  aws secretsmanager describe-secret --secret-id "codebuddy/$name" --query '[Name,DeletedDate]' --output text
done
```

네 이름이 나오고 삭제 예약이 없어야 한다. ResourceExistsException은 같은 이름이 이미 있다는 뜻이다. 값이 틀렸다면 Secrets Manager에서 해당 값만 편집한다. GitHub 공유 비밀을 바꾸면 앱 설정도 맞춘다. 채팅이나 화면 공유에 노출된 Slack URL과 앱 비밀값은 교체하고 새 URL을 저장한다. PEM 원본을 안전하게 백업하고 저장 성공을 확인한 뒤 CloudShell의 임시 복사본은 정리한다.

**선택 사항** 아래 명령은 동의한 경우만 실제 Slack 메시지 한 건과 Jira 버그 한 건을 만든다. 이번 실습에서는 이미 성공했으므로 생략해도 된다. 다른 프로젝트라면 먼저 값을 바꾼다. 1절을 다시 실행한 경우에도 배포 전에 아래 두 변수를 설정한다.

```bash
export JIRA_PROJECT=KAN JIRA_ISSUE_TYPE_ID=10006
```

```bash
python3 - <<'PY'
import boto3, json, os, requests, re
from getpass import getpass
c = boto3.client("secretsmanager")
def secret(name):
    return c.get_secret_value(SecretId="codebuddy/"+name)["SecretString"]
j = json.loads(secret("jira"))
assert re.fullmatch(r"[a-zA-Z0-9-]+\.atlassian\.net",j["site"])
base = "https://" + j["site"]
auth = (j["email"],j["token"])
project, kind = os.environ["JIRA_PROJECT"], os.environ["JIRA_ISSUE_TYPE_ID"]
r = requests.get(f"{base}/rest/api/3/issue/createmeta/{project}/issuetypes/{kind}",
    auth=auth,timeout=15,allow_redirects=False)
print("Jira fields",r.status_code)
if r.status_code != 200: raise SystemExit("Check account, project and type")
data = r.json()
print([f.get("fieldId") for f in data.get("fields",data.get("values",[]))])
if getpass("Send Slack and create Jira issue? Type YES: ") != "YES": raise SystemExit()
url = secret("slack-webhook")
assert url.startswith("https://hooks.slack.com/services/")
try:
    r = requests.post(url,json={"text":"CodeBuddy 연동 테스트"},timeout=15,allow_redirects=False)
except requests.RequestException:
    raise SystemExit("Slack connection failed") from None
print("Slack",r.status_code,r.text.strip()=="ok")
fields = {"project":{"key":project},"issuetype":{"id":kind},
          "summary":"[CodeBuddy] 연동 테스트","description":"CodeBuddy priority: Medium\n테스트용 버그"}
r = requests.post(base+"/rest/api/2/issue",auth=auth,json={"fields":fields},timeout=15,allow_redirects=False)
print("Jira",r.status_code,r.json().get("key") if r.status_code==201 else "Check issue fields")
PY
```

Slack은 200 True와 채널 수신, Jira는 201과 이슈 키를 확인한다. KAN의 버그 생성 필드에 priority가 없어서 리뷰 우선순위는 설명에 기록한다.

## 6. 배포 전 점검

CloudShell 홈에 최신 codebuddy-final.zip이 있어야 한다. 작업 폴더는 매번 새로 만든다.

```bash
WORK=$(mktemp -d "$HOME/codebuddy.XXXXXX")
echo "$WORK"
unzip "$HOME/codebuddy-final.zip" -d "$WORK" && cd "$WORK" && bash preflight.sh
```

문서 두 개의 크기와 리소스 유형 다섯 개, 마지막에 Preflight OK가 보여야 한다. 실패하면 계정, 리전, 버킷 경로, CloudFormation 조회 권한을 확인한다. 이 점검은 실제 생성 권한까지 검증하지 않는다.

## 7. CloudFormation 배포와 검색 테스트

**여기부터 비용에 주의한다.** OpenSearch Serverless는 유휴 중에도 비용이 발생할 수 있다. 이 실습의 컬렉션은 공개 네트워크로 연결되며 데이터 접근은 IAM 및 데이터 정책으로 제한한다. 개인 자료나 고객 코드를 넣지 않는다. 기존 동명 스택이 있으면 업데이트될 수 있으므로 처음 배포할 때는 콘솔에서 이름이 비어 있는지 확인한다.

배포 전용 버킷이 없을 때만 생성한다. 문서 버킷과 분리한다.

```bash
aws s3 mb "s3://$ARTIFACT_BUCKET" --region "$AWS_REGION"
```

6절 작업 폴더에서 실행한다. 세션이 끊겼다면 1절과 5절의 환경변수를 복구하고 6절을 다시 실행한다. 저장소 입력 예시는 kimbirdwon/codebuddy-agent다.

```bash
read -rp 'Repository (owner/repo): ' REPO
read -rp 'GitHub App ID: ' APP_ID
read -rp 'GitHub Installation ID: ' INSTALL_ID
(
  set -eu
  test "$DOC_BUCKET" != "$ARTIFACT_BUCKET"
  : "${JIRA_PROJECT:?}" "${JIRA_ISSUE_TYPE_ID:?}" "${REPO:?}" "${APP_ID:?}" "${INSTALL_ID:?}"
  arn() { aws secretsmanager describe-secret --secret-id "codebuddy/$1" --query ARN --output text; }
  APP_KEY=$(arn github-private-key)
  HOOK=$(arn github-webhook)
  SLACK=$(arn slack-webhook)
  JIRA=$(arn jira)
  aws cloudformation package --template-file template.yaml --s3-bucket "$ARTIFACT_BUCKET" \
    --s3-prefix codebuddy --output-template-file packaged.yaml
  aws cloudformation deploy --template-file packaged.yaml --stack-name "$STACK" \
    --capabilities CAPABILITY_IAM --parameter-overrides \
    HarnessName=CodeBuddyReviewer DocumentBucket="$DOC_BUCKET" Repository="$REPO" AppId="$APP_ID" InstallationId="$INSTALL_ID" \
    JiraProject="$JIRA_PROJECT" JiraIssueTypeId="$JIRA_ISSUE_TYPE_ID" \
    AppKeyArn="$APP_KEY" WebhookSecretArn="$HOOK" SlackSecretArn="$SLACK" JiraSecretArn="$JIRA"
)
```

배포 실패 시 다음 명령으로 최초 실패 리소스와 이유를 확인한다. 실패한 스택을 무작정 다시 배포하지 않는다.

```bash
aws cloudformation describe-stack-events --stack-name "$STACK" \
  --query "StackEvents[?ResourceStatus=='CREATE_FAILED'].[LogicalResourceId,ResourceStatusReason]" --output table
```

배포 성공 후 출력값을 확인한다. 첫 동기화는 스택에서 실행한다.

```bash
aws cloudformation describe-stacks --stack-name "$STACK" --query 'Stacks[0].Outputs' --output table
KB=$(aws cloudformation describe-stacks --stack-name "$STACK" \
  --query "Stacks[0].Outputs[?OutputKey=='KnowledgeBaseId'].OutputValue | [0]" --output text)
for q in '함수명 규칙' '접근 권한 제어 실패'; do
  aws bedrock-agent-runtime retrieve --knowledge-base-id "$KB" --retrieval-query "text=$q" \
    --query 'retrievalResults[].{Source:location.s3Location.uri,Text:content.text}'
done
```

PEP 8의 snake_case와 OWASP A01:2021 근거가 각각 검색되는지 확인한다. 문서를 바꾼 경우 데이터 소스를 다시 동기화한다.

기존 환경에서 전환할 때는 새 스택의 검색 결과를 확인한 다음 새 ReviewApiUrl을 사용한다. 실제 PR 검증 후 9절에서 이전 스택만 정리한다. 두 스택이 공유하는 S3 버킷과 인증 정보는 유지한다.

## 8. GitHub Webhook과 실제 PR

1. GitHub App → General → Webhook에서 Active를 켜고 ReviewApiUrl 전체를 붙인다. 끝에 /Prod/review가 한 번만 들어가야 한다. Content type은 application/json, SSL 검증은 활성화한다.
2. Webhook secret에 4절에서 저장한 공유 비밀을 입력한다. 기존 값을 모르면 AWS Secrets Manager에서 codebuddy/github-webhook의 값을 본인 화면에서만 확인한다. PEM과 혼동하지 않는다. Pull request 이벤트 구독과 변경 저장을 확인한다.
3. 테스트 브랜치를 기준 브랜치로 선택하고 별도 작업 브랜치에서 새 파일에 아래 함수를 추가한다. 기존 파일과 실제 차이가 있어야 한다. main에 병합할 필요가 없다.

```python
def averagePrice(prices):
    return sum(prices) / len(prices)
```

4. 일반 PR을 열거나 Draft를 Ready for review로 전환한다. Draft 상태에서는 처리하지 않는다. GitHub App의 Recent Deliveries에서 pull_request 이벤트가 202인지 본다. 접수 이후 Lambda 로그, PR 리뷰 댓글, Slack 링크와 Jira 이슈를 차례로 확인한다. Jira는 버그가 감지된 경우 확인한다.
5. (선택 사항, 성능 비교 종료 후) 빈 목록 처리와 함수명을 수정하고 다시 push한다. 수정 전후 리뷰와 신규 이슈 유무를 비교한다. 동작이 다르면 PR 번호, 이벤트 시각, 로그를 대조한다.

| 증상 | 먼저 확인할 곳 |
|---|---|
| GitHub 요청이 거절됨 | Webhook secret 일치 여부, 설치 ID, 저장소 이름, App 권한 |
| 202 이후 댓글 없음 | CloudWatch Lambda 오류, Harness 권한, Gateway 도구 호출, PEM과 App ID 조합 |
| InvokeHarness에서 InvokeAgentRuntime 거절 | Review Lambda의 실행 역할에 해당 Harness ARN에 대한 InvokeHarness와 InvokeAgentRuntime을 모두 허용한다. 스택 업데이트 후 열린 PR의 최초 opened 이벤트만 한 번 재전송한다. |
| 검색 결과 없음 | KnowledgeBaseId, 데이터 소스 동기화 완료 상태, S3 경로 |
| Jira 400 | 버그 유형 ID, 필수 필드, 허용되지 않은 필드 |
| Slack 200인데 채널에 안 보임 | Webhook이 연결된 워크스페이스와 채널 |

CloudWatch의 CodeBuddy 네임스페이스에서 같은 저장소와 기간으로 측정한다. 강의 목표는 ReviewSeconds 평균 30초 미만, ReviewSuccess 평균 × 100이 95% 초과, ToolCalls 평균 3~5회다. 실제 표본 수, 측정 기간, PR 링크, 검색 근거, 댓글, Slack, Jira 결과와 비용을 기록한다. 목표와 실측값을 구분하고 화면에서 비밀값을 가린다.

## 8.1 실제 진행 이력

| 단계 | 작업과 확인 결과 |
|---|---|
| 1. 이전 구현 보존 | 6월 실습에서 출발해 Classic 구현을 `v2/bedrock-agents`로 분리했다. 계정에서 CreateAgent와 InvokeInlineAgent 사용이 제한돼 AgentCore로 전환했다. |
| 2. 모델과 권한 확인 | 서울 리전에서 테스트 Harness와 Claude Sonnet 4.6 응답을 확인하고 세션 이벤트 조회 권한을 보완했다. |
| 3. 검색과 인프라 구성 | PEP 8과 OWASP 자료를 S3에 올리고 Bedrock Knowledge Base와 OpenSearch Serverless를 연결했다. CloudFormation에서 리소스 29개를 확인했다. |
| 4. 도구와 외부 서비스 연결 | CodeBuddyReviewer에 Gateway를 연결했다. MCP 대상 review는 Lambda를 사용하고 상태는 Ready였다. GitHub App의 웹훅 주소를 새 스택에 맞추고 Jira와 Slack을 연결했다. |
| 5. 실제 PR 검증 | [PR #5](https://github.com/kimbirdwon/codebuddy-agent/pull/5)는 feature/average-price에서 review/price-calculation으로 보냈다. 초기 권한 오류 두 건을 조사하고 ReviewRole의 호출 권한과 Jira 연동을 수정했다. 기준 버전은 `v3/agentcore`의 `90b0d11`이다. [권한 오류 기록](troubleshooting-invoke-harness.md) |
| 6. 측정 추가 | `3496357`에서 PR 번호, 도구별 요청 수, 검색 시간, Harness 시간과 도구 실행 로그를 추가했다. 측정 코드만 따로 배포한 실험은 없다. |
| 7. 1차 개선 | `dbcd61a`에서 두 문서 검색을 병렬화했다. 복잡도 분석 안에서 테스트와 리팩토링 제안을 병렬 생성하고 결과를 재사용했다. 변경 세트를 검토한 뒤 업데이트하고 같은 PR 이벤트를 재전송했다. |
| 8. 2차 개선 | 1차에서 todo_write가 6회 호출됐다. `14181dd`에서 AllowedTools를 `@*/review___*`로 제한했다. 기존 스택의 나머지 파라미터를 유지해 업데이트하고 같은 이벤트를 재전송했다. |
| 9. 결과 확인 | 세 실행 모두 검색 2회와 리뷰 성공을 기록했다. 최종 실행에서 PR 조회, 복잡도 분석, Jira 생성, PR 댓글, Slack 전송이 각각 한 번 호출됐다. 2차 댓글에서 KAN-7을 확인했다. 최종 Jira 상세와 Slack 수신은 별도 확인 항목이다. |

## 8.2 재측정할 때만 실행

이미 저장된 세 결과를 정리할 때는 PR 생성이나 재전송이 필요 없다. 재전송하면 실제 댓글, 이슈, 알림이 중복될 수 있다.

1. [성능 실험 기록](review-performance.md)의 변경 세트 미리보기는 배포 전 단계다. 대상 스택과 교체 여부를 검토하고 승인한 변경 세트만 실행한다. 업데이트 완료 후 다음 단계로 간다.
2. CloudShell에서 압축을 푼 작업 디렉터리로 이동해 `python3 check_deployment.py`를 한 번 실행한다. `Ready for GitHub PR`이 나오면 측정 시작 시각이 저장된다.
3. GitHub App → Advanced → Recent Deliveries에서 payload의 PR 번호가 5이고 action이 opened인 이벤트를 찾아 한 번만 Redeliver한다. 202는 접수 확인이다.
4. 1~2분 뒤 `python3 check_deployment.py --results`로 조회한다. 결과가 늦으면 같은 조회 명령만 반복한다. 인자 없이 다시 실행하면 측정 시작 시각이 바뀐다. 같은 시간대 다른 PR이 섞이지 않았는지 확인한다.

## 8.3 CloudWatch 비교와 포트폴리오 증빙

CloudWatch Logs Insights에서 로그 그룹 `/aws/lambda/codebuddy-review`를 선택한다. 2026년 12월 15일 04:00~07:30 KST로 지정한다. UTC 화면에서는 12월 14일 19:00~22:30이다. 아래 쿼리를 Logs Insights QL 편집기에 입력한다. 화면에서 자동 생성한 SOURCE 행이 있으면 유지한다.

~~~text
fields @timestamp, ReviewSeconds, ToolCalls, KBLookups, ReviewSuccess,
       ToolCounts.todo_write as TodoWrite, RetrievalSeconds, HarnessSeconds
| filter ReviewSuccess = 1
| sort @timestamp asc
~~~

| 성공 실행 | 처리 시간 | 도구 요청 | todo_write | 검색 시간 | Harness 시간 |
|---|---:|---:|---:|---:|---:|
| 기준 | 81.322초 | 13회 | 미기록 | 미기록 | 미기록 |
| 1차 개선 | 62.703초 | 11회 | 6회 | 0.428초 | 62.205초 |
| 2차 개선 | 49.558초 | 5회 | 0회 | 0.437초 | 49.037초 |

기준 대비 처리 시간은 39.1%, 도구 요청은 61.5% 감소했다. 마지막 행의 todo_write 공란은 전체 도구 목록과 대조해 0회로 확인했다. 기준 행은 세부 측정 추가 전이라 공란을 0으로 해석할 수 없다.

ReviewSeconds는 비동기 리뷰 Lambda에서 검색과 Harness 실행을 포함해 측정한 시간이다. Jira와 Slack 도구 호출이 포함되며 웹훅 접수와 대기 시간은 제외된다. 버전별 성공 사례 한 건씩 비교했다. 성공 필터로는 전체 성공률을 계산할 수 없다. 강의 목표인 평균 30초 미만에는 최종 측정값도 미달했다. 도구 요청은 최종 5회로 목표 범위에 들었다. 전체 처리 60초는 결과 확인 후 제안한 별도 기준이다.

**정리 전 보관할 자료**

- GitHub 리뷰 댓글, Jira KAN-5, Slack 알림과 테스트 PR 링크
- CloudFormation 리소스, Harness 모델과 프롬프트, Gateway 대상과 도구 스키마
- KB 테스트의 PEP 8 결과와 OWASP 검색 근거를 각각 보관한다. PEP 8 화면만으로 OWASP 검색 여부를 판단할 수 없다.
- 권한 오류 로그와 세 실행의 비교표 두 장을 저장한다. 첫 표는 성공과 검색 횟수, 두 번째 표는 도구별 요청과 구간 시간을 보여준다.
- 클립보드 임시 파일을 별도 폴더에 복사하고 공개본에서 계정 번호, ARN, 비밀값을 가린다. 데모 영상이 필요하면 리소스 삭제 전에 녹화한다.
- 작업 브랜치 백업과 원격 공개 여부, AWS 삭제 완료와 잔여 비용은 별도로 확인한다.

## 9. 실습 종료 및 비용 정리

GitHub App Webhook을 먼저 비활성화한다. 아래 조회로 계정과 대상 스택을 검토하고 보관할 결과를 따로 저장한다.

```bash
aws sts get-caller-identity
aws cloudformation list-stack-resources --stack-name "$STACK" --output table
```

**테스트 환경을 폐기할 때만** 다음 명령을 실행한다. 해당 스택의 벡터 인덱스도 삭제된다.

```bash
aws cloudformation delete-stack --stack-name "$STACK" &&
aws cloudformation wait stack-delete-complete --stack-name "$STACK"
```

- CloudFormation 삭제 상태와 OpenSearch Serverless 컬렉션 잔존 여부를 확인한다. DELETE_FAILED이면 스택 이벤트를 점검한다.
- 스택 밖에서 만든 문서 및 배포 버킷은 남는다. 재사용하지 않을 전용 버킷만 내용을 검토하고 비운 뒤 삭제한다.
- 별도 CodeBuddyTest Harness와 관련 메모리, 런타임, CodeBuddyAgentCoreTestRole 및 인라인 정책은 별도로 확인한다. 다른 서비스가 쓰지 않는 실습 리소스만 정리한다.
- 종료 시 Slack Webhook, Jira 토큰, GitHub App 개인키 및 설치를 폐기하고 필요 없는 Secrets Manager 값은 삭제 예약한다. 실습용 Jira 티켓과 CloudWatch 로그 보관 여부도 결정한다.
- 비용 관리 화면에서 서울 리전과 사용 서비스의 잔여 비용을 다시 확인한다. 재실행할 때는 남겨 둔 리소스와 폐기한 인증 정보를 먼저 구분한다.
