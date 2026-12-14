# PR 자동 리뷰가 도구 호출 전에 중단된 원인 추적

GitHub PR 이벤트를 받은 리뷰 Lambda가 Knowledge Base 검색을 마친 뒤 AgentCore Harness 호출에서 실패했다. CloudWatch 로그에서 거부된 IAM 작업을 찾아 해당 Harness에 대한 실행 역할 권한을 수정했다. 스택 업데이트 후 같은 PR 이벤트를 재전송해 자동 리뷰 댓글 등록을 확인했다.

## 증상과 원인 분석

테스트 PR에 자동 리뷰 댓글이 달리지 않았다. 사전 점검에서 Webhook 서명 검증과 Gateway 도구 7개 등록은 확인했지만 실제 PR 처리 경로의 호출 권한까지는 검증하지 못했다.

| CloudWatch 지표 | 첫 번째 실행 | 두 번째 실행 |
|---|---:|---:|
| ReviewSuccess | 0 | 0 |
| KBLookups | 2 | 2 |
| ToolCalls | 0 | 0 |
| ReviewSeconds | 1.044초 | 0.843초 |

두 실행 모두 지식 베이스 조회를 두 번 마쳤고 도구 호출은 기록되지 않았다. 이 구간에서 실행되는 코드를 따라가며 리뷰 Lambda의 예외 로그를 확인했다. 위 시간은 실패할 때까지 걸린 시간이며 정상 리뷰의 처리 시간 측정에서는 제외한다.

| 확인 항목 | 로그와 코드에서 찾은 근거 |
|---|---|
| 예외 발생 지점 | [orchestrator.py](../lambda/orchestrator.py)의 `runtime.invoke_harness()` |
| 호출 주체 | 리뷰 Lambda 실행 역할인 `ReviewRole` |
| 거부된 IAM 작업 | `bedrock-agentcore:InvokeAgentRuntime` |
| 대상 리소스 | 이번 스택에서 생성한 Harness ARN |
| 기존 정책 | 해당 ARN에 `bedrock-agentcore:InvokeHarness`만 허용 |

[AWS 권한 참조](https://docs.aws.amazon.com/service-authorization/latest/reference/list_bedrock-agentcore.html)에서 InvokeHarness 호출에 연결된 두 IAM 작업을 확인했다. 별도 테스트 Harness에서 모델 응답을 받았을 때와 실제 리뷰 Lambda의 호출 주체가 달랐다.

## 수정과 검증

[CloudFormation 템플릿](../cloudformation/template.yaml)의 Review 함수 실행 정책에 누락된 작업을 추가했다. 허용 범위는 기존 Harness ARN으로 유지했다.

```yaml
- Effect: Allow
  Action: [bedrock-agentcore:InvokeHarness, bedrock-agentcore:InvokeAgentRuntime]
  Resource: !GetAtt Harness.Arn
```

- **로컬 검증 완료** — [회귀 테스트](../tests/test_v2.py)에서 두 작업과 리소스 범위를 검사한다. 전체 테스트 25개와 CloudFormation 린트가 통과했다. 이 테스트는 템플릿 구성을 검증한다.
- **AWS 재검증 완료** — 스택 업데이트 후 PR #5의 opened 이벤트를 재전송했다. CloudWatch에 ReviewSuccess 1, KBLookups 2, ToolCalls 13, ReviewSeconds 81.322가 기록됐다.
- **[GitHub 봇 댓글](https://github.com/kimbirdwon/codebuddy-agent/pull/5#issuecomment-7713499002) 확인** — 빈 목록의 ZeroDivisionError, PEP 8 함수명 위반, Radon 복잡도 A(1) 및 Jira 키 KAN-5가 포함됐다.
- **Jira 및 Slack 연동 확인** — KAN-5에 PR #5 링크, 오류 재현 코드와 수정 제안이 기록됐다. Slack의 `#codebuddy-alerts`에서도 같은 PR 링크와 KAN-5가 포함된 리뷰 완료 알림을 확인했다.

수정 후 표본은 1건이다. 81.322초와 도구 호출 13회는 실습 목표인 30초 미만과 3~5회를 초과했다. 권한 오류로 조기 종료된 두 건을 포함한 평균 27.736초는 정상 처리 시간을 나타내지 않는다. 호출 합계로는 도구별 성공 여부를 알 수 없다.

## 포트폴리오용 요약

PR 자동 리뷰가 중단된 두 건의 CloudWatch 지표를 비교해 지식 베이스 검색 이후부터 첫 도구 호출 전까지로 조사 범위를 좁혔습니다. 예외 로그와 IAM 정책을 대조해 리뷰 Lambda의 InvokeAgentRuntime 권한 누락을 확인했습니다. 해당 Harness에만 권한을 추가하고, 같은 누락을 배포 전에 발견할 수 있도록 CloudFormation 정책 검사 테스트를 추가했습니다.

수정 후 같은 PR 이벤트를 재전송해 빈 목록 처리 오류와 코드 스타일 위반을 지적하는 자동 리뷰 댓글이 등록되는 것을 확인했습니다.
