# CodeBuddy · Amazon Bedrock 기반 PR 리뷰 자동화 에이전트

CodeBuddy는 GitHub Pull Request의 변경 코드를 팀의 개발 규칙에 따라 검토하고, **GitHub에 리뷰를 남기고 수정이 필요한 버그를 Jira에 등록한 뒤 Slack으로 결과를 공유합니다.**

[소스 코드](https://github.com/kimbirdwon/codebuddy-agent/tree/54cef68419440bc246fce631e4a2b58b8ac9c4d5) · [리뷰 사례](#리뷰-사례) · [전체 아키텍처](#전체-아키텍처) · [로컬 테스트](#로컬-테스트)

## 설계 배경

GitHub로 코드를 관리하고 Jira와 Slack으로 협업하는 개발팀을 가정했습니다. 리뷰어마다 검토 기준이 달라질 수 있고, 발견한 문제를 여러 도구에 옮겨 적는 과정에서 후속 조치가 누락될 수 있습니다.

- **리뷰 기준의 일관성** — 에이전트가 팀의 코드 작성 규칙과 보안 기준을 검색하고, 변경 코드에 해당하는 근거를 리뷰에 제시하도록 설계했습니다.
- **후속 업무 자동화** — 사소한 스타일 제안까지 티켓으로 만들면 관리할 일이 늘어납니다. 스타일 개선은 PR 댓글로 안내하고, 별도 추적이 필요한 버그만 Jira에 등록하도록 도구 호출 조건을 정했습니다.

## 리뷰 사례

[PR #5 · 상품 가격 목록의 평균 계산 함수 추가](https://github.com/kimbirdwon/codebuddy-agent/pull/5)에서 검토한 코드는 두 줄입니다.

```python
def averagePrice(prices):
    return sum(prices) / len(prices)
```

`[10, 20]`을 입력하면 `15.0`을 반환하지만, 빈 목록을 입력하면 분모가 0이 됩니다. 아래 세 화면은 같은 PR의 처리 결과로, 두 가지 지적 사항을 어떻게 구분했는지 보여줍니다.

### GitHub · 코드 리뷰

빈 목록에서 발생하는 `ZeroDivisionError`를 위험도 **High**로 분류했습니다. PEP 8에 맞춰 함수명을 `average_price`로 바꾸라는 제안은 리뷰 댓글에만 남겼습니다.

![PR 5 리뷰 댓글에 표시된 빈 목록 오류와 함수명 개선 제안](docs/images/github-review.png)

### Jira · 버그 추적

빈 목록 오류에 대해 **KAN-5**를 생성했습니다. 담당자가 문제를 재현할 수 있도록 원본 PR 링크와 파일 경로, 영향 범위, 재현 코드를 기록했습니다.

![Jira KAN-5에 기록된 averagePrice 빈 목록 오류와 재현 코드](docs/images/jira-issue.png)

### Slack · 결과 공유

`#codebuddy-alerts`에 PR 링크와 리뷰 요약, Jira 이슈 키를 공유했습니다. 메시지의 `success`는 리뷰 작업이 완료됐다는 뜻이며, 코드에 대한 병합 권고는 요약에서 별도로 확인할 수 있습니다.

![Slack에 전송된 PR 5 리뷰 요약과 KAN-5 수정 권고](docs/images/slack-notification.png)

## 전체 아키텍처

[![GitHub Webhook에서 API Gateway와 Lambda를 거쳐 Bedrock Agent가 개발 규칙을 검색하고 협업 도구를 호출하는 구조](docs/images/architecture.png)](docs/images/architecture.png)

1. **이벤트 수신** — GitHub App이 PR 이벤트를 API Gateway의 `POST /review`로 보냅니다. [Orchestrator Lambda](https://github.com/kimbirdwon/codebuddy-agent/blob/54cef68419440bc246fce631e4a2b58b8ac9c4d5/lambda/orchestrator.py)가 Webhook 서명, 설치 ID와 저장소를 확인하고 초안 PR은 건너뜁니다.
2. **비동기 처리** — Lambda가 자신을 비동기로 호출하고 GitHub에 HTTP 202를 반환합니다. 별도 실행에서 Amazon Bedrock Agent가 리뷰를 진행합니다.
3. **규칙 검색 및 코드 분석** — 에이전트가 PR 변경 내역을 조회하고 Knowledge Base에서 관련 규칙을 검색합니다. 필요한 분석과 후속 작업은 Action Group을 통해 [도구 실행 Lambda](https://github.com/kimbirdwon/codebuddy-agent/blob/54cef68419440bc246fce631e4a2b58b8ac9c4d5/lambda/tools_executor.py)에 요청합니다.
4. **협업 도구 연동** — Python으로 GitHub·Jira REST API와 Slack Incoming Webhook을 호출합니다. 버그 이슈를 생성한 경우 해당 키를 리뷰에 포함해 PR에서 후속 작업을 추적할 수 있습니다.

### RAG 기반 리뷰 기준

S3에 보관한 [개발 규칙 문서](https://github.com/kimbirdwon/codebuddy-agent/tree/54cef68419440bc246fce631e4a2b58b8ac9c4d5/knowledge)를 Amazon Bedrock Knowledge Bases와 동기화하고, OpenSearch Serverless를 벡터 저장소로 사용합니다. PEP 8은 Python 코드 작성 기준으로, OWASP Top 10은 보안 위험을 검토할 때 참고합니다. 검색한 문서에서 근거를 확인한 규칙만 인용하도록 에이전트에 지시합니다.

### 도구 선택과 실행

[OpenAPI 스키마](https://github.com/kimbirdwon/codebuddy-agent/blob/54cef68419440bc246fce631e4a2b58b8ac9c4d5/docs/api-spec.yaml)에 7개 도구를 정의했습니다. 에이전트는 변경 내용과 분석 결과에 따라 필요한 도구를 선택합니다.

| 작업 | 도구 | 역할 |
| --- | --- | --- |
| PR 조회 | `get_pull_request` | PR 정보와 변경 코드 조회 |
| 복잡도 분석 | `analyze_complexity` | Radon으로 Python 코드의 순환 복잡도 계산 |
| 리팩터링 | `suggest_refactor` | 개선할 코드와 수정 이유 제안 |
| 테스트 생성 | `generate_unit_test` | 정상·경계·예외 입력을 다루는 pytest 코드 생성 |
| 이슈 등록 | `create_jira_ticket` | 추적할 버그를 Jira에 등록하고 이슈 키 반환 |
| 리뷰 등록 | `post_pr_comment` | GitHub PR에 리뷰 댓글 작성 |
| 알림 전송 | `send_slack_message` | Slack 채널에 PR 링크와 처리 결과 공유 |

## 인프라 배포와 권한 관리

[AWS SAM 및 CloudFormation 템플릿](https://github.com/kimbirdwon/codebuddy-agent/blob/54cef68419440bc246fce631e4a2b58b8ac9c4d5/cloudformation/template.yaml)으로 API Gateway, 두 Lambda 함수, Bedrock Agent와 별칭, IAM 역할을 정의했습니다. 기존 Knowledge Base의 ID와 AWS Secrets Manager의 시크릿 ARN을 배포 시 전달합니다. 각 함수가 맡은 작업에 필요한 인증 정보만 읽을 수 있도록 권한을 구분했습니다.

## 로컬 테스트

위에서 소개한 [소스 코드](https://github.com/kimbirdwon/codebuddy-agent/archive/54cef68419440bc246fce631e4a2b58b8ac9c4d5.zip)를 내려받아 압축을 풀고 프로젝트 루트에서 Python 3.12로 실행합니다. 테스트는 외부 API 호출을 모의 처리하므로 실제 PR 댓글, Jira 이슈, Slack 알림을 생성하지 않습니다.

```bash
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
```

실제 AWS 환경에 배포하려면 [배포 안내](https://github.com/kimbirdwon/codebuddy-agent/blob/54cef68419440bc246fce631e4a2b58b8ac9c4d5/README.md)와 [연동 검증 절차](https://github.com/kimbirdwon/codebuddy-agent/blob/54cef68419440bc246fce631e4a2b58b8ac9c4d5/docs/workshop.md)를 참고하세요.
