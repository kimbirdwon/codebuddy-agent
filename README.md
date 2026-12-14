# CodeBuddy · AgentCore 기반 GitHub PR 리뷰

6월 실습을 바탕으로 12월에 AgentCore로 전환했습니다. 서울 리전에서 PR #5를 기준으로 각 버전을 한 번씩 성공 실행한 결과, 처리 시간이 81.322초에서 49.558초로 줄었고 도구 요청은 13회에서 5회로 줄었습니다.

[배포부터 실험·증빙·정리까지](docs/setup-ko.md) · [성능 측정과 한계](docs/review-performance.md)

~~~text
GitHub App → API Gateway → Review Lambda → Bedrock Knowledge Base → OpenSearch Serverless
                               ↓
                       AgentCore Harness → IAM Gateway → Tools Lambda → GitHub / Jira / Slack
~~~

## 리뷰 한 건의 흐름

1. GitHub App이 PR 이벤트를 API Gateway의 POST /review로 전송합니다.
2. Orchestrator Lambda가 원문 서명, 설치 ID, 저장소를 확인합니다. 열린 PR, 새 커밋, 다시 열린 PR, 리뷰 준비 완료 이벤트를 받아 비동기로 자신을 호출하고 202를 반환합니다. 초안은 건너뜁니다.
3. Lambda가 Python 스타일과 보안 규칙을 두 번 검색하고 문서명과 발췌문을 Harness에 전달합니다. 검색에는 기존 S3의 문서와 Titan Text Embeddings V2(1024차원)를 사용합니다. Harness는 PR마다 고유 세션을 사용하고 별도 장기 메모리는 사용하지 않습니다.
4. 변경점에서 추적할 결함을 발견하면 Agent가 Jira에 이슈를 요청합니다. 정상 코드나 스타일 제안만 있는 경우에는 이슈를 만들지 않도록 지시합니다. 댓글 등록 후 Slack에는 PR 링크, 상태, 최대 200자의 리뷰 요약을 보냅니다. 일부 인증정보 패턴이나 링크를 감지하면 요약을 생략합니다. 필터가 모든 민감정보를 식별하지는 못합니다. PR 번호는 10분간 유효한 서명으로 검증하고 Slack은 댓글 도구가 발급한 확인값을 요구합니다.

| 10장 기준 | 구현 위치 |
|---|---|
| GitHub 조회와 댓글, Slack, 복잡도, 테스트, 리팩터링 | [기본 도구 6개와 Jira 스키마](docs/api-spec.yaml) |
| 추가 미션 | [Jira Cloud Bug 생성](lambda/tools/jira.py) |
| PEP 8·보안 지식 검색 | [규칙 문서](knowledge/)와 [KB 동기화](workshop/sync.py) |
| 서버리스 배포와 호출 제한 | [CloudFormation 및 SAM](cloudformation/template.yaml) |
| 엣지 케이스, 측정, 시연 | [실습 및 검증 안내](docs/workshop.md) |

기본 6개는 10장 최종 아키텍처에 맞췄습니다. 6장의 저장소 나열은 제외했습니다. AgentCore Harness가 상황에 따라 도구를 선택합니다.

## 8장 코드 분석 도구

- Radon의 cc_visit과 cc_rank로 Python 복잡도를 계산합니다. 평균과 최대값, 10을 초과한 항목, 등급 및 줄 범위를 반환합니다. 분석에는 diff 기호가 없는 온전한 Python 코드가 필요합니다.
- 테스트 생성은 pytest의 정상·경계·예외 사례를 요청합니다. 결과 필드는 test_code입니다.
- 리팩터링은 focus에 따라 문제점, 수정 코드와 이유를 요청합니다. 기본값은 maintainability이며 결과 필드는 suggestion입니다.

## 계정 없이 진행하는 실습

Python 3.12 가상환경에서 프로젝트 루트를 기준으로 실행합니다.

~~~powershell
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
~~~

[서명 검증 테스트](tests/test_v2.py)와 [10장 통합 시나리오](tests/test_mission.py)는 외부 API를 모의 호출합니다. 실제 댓글과 알림은 배포 후 확인합니다.

## 별도 테스트 스택 배포

[CloudShell 배포 안내](docs/deploy.md) 또는 아래 SAM 방식 중 하나를 사용합니다. 기존 CodeBuddyTest와 별개로 새 Harness, IAM Gateway, OpenSearch Serverless 컬렉션과 인덱스, KB 및 데이터 소스를 생성하고 첫 동기화를 실행합니다. 배포 순간부터 OpenSearch 비용이 발생할 수 있습니다.

- DocumentBucket에는 서울 리전의 강의 문서 전용 S3 버킷 이름만 입력합니다. 버킷 전체를 읽으므로 다른 문서나 배포 패키지를 두지 마세요. 문서를 바꾼 뒤에는 DocumentRevision을 증가시켜 재배포하거나 workshop/sync.py를 실행합니다.
- GitHub App에 Pull requests 읽기 및 쓰기 권한을 주고 Pull request 이벤트를 구독합니다. 테스트 저장소에 설치한 뒤 Repository(owner/repo), AppId, InstallationId를 준비합니다.
- AWS Secrets Manager에 PEM 개인키, Webhook 공유 비밀, Slack 수신 URL을 각각 일반 문자열로 저장합니다. AppKeyArn, WebhookSecretArn, SlackSecretArn에는 전체 ARN을 입력합니다. 실제 키와 URL은 저장소에 넣지 않습니다.
- Jira Cloud 테스트 프로젝트에 버그 유형을 준비합니다. JiraIssueTypeId는 해당 유형의 ID입니다(KAN 기준 기본값 10006). 리뷰 우선순위(Low, Medium, High)는 설명에 기록합니다. JiraProject는 프로젝트 키입니다. JiraSecretArn에는 Secrets Manager에 저장한 JSON 문자열의 ARN을 입력합니다. 키는 site(예시 team.atlassian.net), email, token입니다. 해당 프로젝트에 이슈를 생성할 수 있는 전용 계정을 사용합니다.
- AWS SAM CLI와 Docker가 필요합니다. 기존 6월 스택을 덮어쓰지 않도록 새 스택 이름을 사용합니다. AWS 사용료가 발생할 수 있습니다.

~~~powershell
sam build --use-container --template-file cloudformation/template.yaml
sam deploy --guided --stack-name codebuddy --parameter-overrides HarnessName=CodeBuddyReviewer --region ap-northeast-2 --capabilities CAPABILITY_IAM
~~~

출력된 ReviewApiUrl을 GitHub App Webhook URL로 설정하고 JSON 형식을 선택합니다. 테스트 PR에 [샘플 함수](samples/review.py)를 추가합니다. GitHub 전송 기록의 202, Lambda 실행 로그, PR 댓글의 PEP 8 근거, Slack 링크를 차례로 확인합니다. 202는 요청 접수만 뜻합니다. 규칙이 보이지 않으면 Bedrock 콘솔에서 같은 입력으로 Knowledge Base 검색 테스트로 검색 결과를 확인합니다.

## API 및 운영

- GitHub App은 POST /review를 사용합니다. X-Hub-Signature-256으로 본문을 검증합니다. POST /replay는 동일한 서명과 이벤트 헤더에 추가로 x-api-key를 요구하는 수동 재전송 경로입니다. API Gateway 기본 제한은 초당 5회, 순간 10회입니다.
- 200은 무시한 이벤트, 202는 비동기 접수, 400은 잘못된 본문, 403은 인증 또는 저장소 불일치입니다. 테스트 스택에서만 시연하세요.
- 첫 100개 파일을 조회하고 패치 없는 항목은 건너뜁니다. 한 응답은 최대 20개 조각, 1만 자입니다. next_chunk로 후속 요청을 하도록 지시하며 누락 여부는 incomplete에 표시합니다. 실제 리뷰에서 모든 조각의 검토 여부를 확인해야 합니다.
- 동일한 이벤트를 다시 전송하면 댓글, 알림 또는 Jira 이슈가 중복될 수 있습니다.
- PR과 KB 문서는 신뢰할 수 없는 입력입니다. 모델이 잘못된 Jira 이슈나 댓글을 쓸 수 있으니 테스트 전용 프로젝트와 채널에서 확인하세요.
