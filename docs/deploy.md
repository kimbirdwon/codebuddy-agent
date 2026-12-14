# CloudShell 배포 절차

서울 리전 전용 실습입니다. GitHub App 설치와 네 가지 비밀값을 먼저 준비합니다. [README](../README.md)의 준비 항목을 확인하세요. 이 스택은 기존 테스트 Harness를 변경하지 않습니다.

## 1. 사전 확인

CloudShell에서 codebuddy-agentcore.zip을 업로드하고 새 폴더에 풉니다.

~~~bash
unzip codebuddy-agentcore.zip -d codebuddy-agentcore
cd codebuddy-agentcore
bash preflight.sh
~~~

스크립트는 현재 계정의 codebuddy-kb-계정번호 버킷과 CloudFormation 유형만 조회합니다. 성공해도 리소스 생성 권한이나 전체 배포 성공을 보장하지 않습니다.

## 2. 배포

OpenSearch Serverless는 요청이 없어도 비용이 발생할 수 있습니다. 스택은 실습용 단일 복제 구성입니다. 컬렉션 엔드포인트는 Lambda 접근을 위해 공개 네트워크에서 연결 가능하며 데이터 접근은 IAM과 데이터 정책으로 인덱스 생성 역할 및 KB 역할에 한정합니다. 실제 고객 문서를 넣지 마세요.

서울 리전에 별도로 준비한 배포 전용 S3 버킷 이름을 ARTIFACT_BUCKET에 지정합니다. 문서 버킷을 지정하지 마세요. 배포 템플릿과 Lambda 코드만 업로드합니다.

~~~bash
export AWS_DEFAULT_REGION=ap-northeast-2
DOC_BUCKET="codebuddy-kb-$(aws sts get-caller-identity --query Account --output text)"
read -rp 'Artifact bucket: ' ARTIFACT_BUCKET
test -n "$ARTIFACT_BUCKET" && test "$DOC_BUCKET" != "$ARTIFACT_BUCKET" &&
aws cloudformation package --template-file template.yaml --s3-bucket "$ARTIFACT_BUCKET" --s3-prefix codebuddy --output-template-file packaged.yaml
~~~

패키징 성공 후 아래 명령의 대괄호 부분을 실제 값으로 바꿉니다. 비밀값 대신 서울 리전 Secrets Manager의 전체 ARN을 사용합니다. 기존 스택과 같은 이름을 사용하지 마세요.

~~~bash
aws cloudformation deploy --template-file packaged.yaml --stack-name codebuddy \
  --capabilities CAPABILITY_IAM --region ap-northeast-2 \
  --parameter-overrides HarnessName=CodeBuddyReviewer DocumentBucket="$DOC_BUCKET" Repository="[owner/repo]" \
  AppId="[app-id]" InstallationId="[installation-id]" JiraProject="[project-key]" JiraIssueTypeId="[bug-type-id]" \
  AppKeyArn="[pem-arn]" WebhookSecretArn="[webhook-arn]" \
  SlackSecretArn="[slack-arn]" JiraSecretArn="[jira-arn]"
aws cloudformation describe-stacks --stack-name codebuddy --query 'Stacks[0].Outputs'
~~~

테스트용 스택 이름은 소문자로 유지합니다. 기존 CodeBuddyReview와 구분하려고 새 Harness 이름은 CodeBuddyReviewer로 지정합니다. 먼저 Knowledge Base에서 두 문서를 검색하고 ReviewApiUrl을 GitHub App에 연결합니다. [시연 체크리스트](workshop.md)를 따라 댓글, Jira, Slack을 확인합니다.

## 3. 종료

테스트 후 GitHub Webhook을 끄고 삭제 대상이 테스트 스택인지 확인합니다. 아래 명령은 새 스택과 벡터 인덱스를 삭제합니다. 기존 S3 버킷, Secrets Manager, 배포 산출물과 별도로 만든 CodeBuddyTest 및 IAM 역할은 남습니다.

~~~bash
aws cloudformation delete-stack --stack-name codebuddy --region ap-northeast-2
aws cloudformation wait stack-delete-complete --stack-name codebuddy --region ap-northeast-2
~~~

삭제 실패 시 스택 이벤트와 OpenSearch 컬렉션 잔존 여부를 확인합니다. 동기화가 15분을 넘기면 배포가 실패할 수 있습니다. 코드 수정 후에는 이전 ZIP을 재사용하지 말고 README의 SAM 빌드를 실행하세요.
