# CodeBuddy v2 · GitHub PR 리뷰 실습

2026년 6월의 [기본 구현](../../tree/7f1bf20)을 바탕으로 12월에 GitHub App 인증과 기존 Knowledge Base 연결을 추가한 브랜치입니다. 로컬 검증은 모의 호출로 진행하며 실제 AWS 배포 결과와 구분합니다.

## 리뷰 한 건의 흐름

1. GitHub App이 PR 이벤트를 API Gateway의 POST /review로 전송합니다.
2. Orchestrator Lambda가 원문 서명, 설치 ID, 저장소를 확인합니다. 열린 PR, 새 커밋, 다시 열린 PR, 리뷰 준비 완료 이벤트를 받아 비동기로 자신을 호출하고 202를 반환합니다. 초안은 건너뜁니다.
3. Bedrock Agent가 변경 내역을 조회하고 연결된 Knowledge Base에서 팀 규칙을 찾도록 지시합니다. 실제 검색 여부와 도구 선택은 모델에 따라 달라지므로 실행 추적으로 확인합니다.
4. Tools Lambda가 설치 토큰을 발급받아 지정한 저장소와 해당 PR 범위에서 작업합니다. Slack 알림 내용은 서버에서 PR 링크로 고정합니다.

[7개 도구의 OpenAPI 정의](docs/api-spec.yaml) · [검토 지침](docs/agent-instructions.md) · [배포 구성](cloudformation/template.yaml)

## 계정 없이 진행하는 실습

Python 3.12 가상환경에서 프로젝트 루트를 기준으로 실행합니다.

~~~powershell
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
~~~

[실습 파일](tests/test_v2.py)의 delivery 함수에서 PR 번호를 7에서 8로 바꾸고 첫 테스트를 다시 실행해 보세요. 실패한 단언에서 Agent 세션에 전달된 번호를 확인합니다. 값을 되돌린 뒤 서명 후 본문에 공백을 추가한 테스트와 다른 PR에 댓글을 시도한 테스트를 비교합니다. 첫 사례는 수신 단계에서 403을 반환하고 두 번째는 도구 단계에서 댓글 호출을 차단합니다. 실제 GitHub와 AWS는 호출하지 않습니다.

## 별도 테스트 스택 배포

[Bedrock Agents Classic 이용 조건](https://docs.aws.amazon.com/bedrock/latest/userguide/agents-classic-maintenance-mode.html)을 먼저 확인하세요. 2026년 7월 30일부터 신규 고객에게 제공되지 않습니다. 기존 사용 계정에서 서울 리전의 모델 접근 권한과 Agent 사용 가능 여부를 확인합니다.

- 같은 리전에 스타일·보안 규칙 문서를 동기화한 Bedrock Knowledge Base를 준비합니다. 예시 규칙은 “PY-01 함수명에는 snake_case를 사용한다”입니다. KnowledgeBaseId에는 해당 KB ID를 입력합니다.
- GitHub App에 Pull requests 읽기 및 쓰기 권한을 주고 Pull request 이벤트를 구독합니다. 테스트 저장소에 설치한 뒤 Repository(owner/repo), AppId, InstallationId를 준비합니다.
- AWS Secrets Manager에 PEM 개인키, Webhook 공유 비밀, Slack 수신 URL을 각각 일반 문자열로 저장합니다. AppKeyArn, WebhookSecretArn, SlackSecretArn에는 전체 ARN을 입력합니다. 실제 키와 URL은 저장소에 넣지 않습니다.
- AWS SAM CLI와 Docker가 필요합니다. 기존 6월 스택을 덮어쓰지 않도록 새 스택 이름을 사용합니다. AWS 사용료가 발생할 수 있습니다.

~~~powershell
sam build --use-container --template-file cloudformation/template.yaml
sam deploy --guided --stack-name codebuddy-v2 --region ap-northeast-2 --capabilities CAPABILITY_IAM
~~~

출력된 ReviewApiUrl을 GitHub App Webhook URL로 설정하고 JSON 형식을 선택합니다. 테스트 PR에 getUserName 함수를 추가합니다. GitHub 전송 기록의 202, Lambda 실행 로그, PR 댓글의 PY-01 근거, Slack 링크를 차례로 확인합니다. 202는 요청 접수만 뜻합니다. 규칙이 보이지 않으면 Bedrock 콘솔에서 같은 입력으로 Agent 추적을 열어 검색 결과를 확인합니다.

## 검토 범위와 제한

- 패치는 첫 20개 파일, 합계 10,000자까지 전달합니다. 누락되면 incomplete 값으로 표시합니다.
- PR 댓글 및 Slack 전송은 Agent의 도구 선택에 달려 있습니다. 재전송이나 재시도 시 중복 방지 기능은 없습니다. 실습 전용 저장소와 채널을 사용하세요.
- 배포 템플릿에 포함한 OpenAPI 스키마와 docs/api-spec.yaml은 함께 수정합니다. 테스트가 두 파일의 일치 여부를 확인합니다.
