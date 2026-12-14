# PR 코드 리뷰 성능 개선 실험

PR #5에서 IAM 수정 후 성공한 단일 실행을 기준으로 삼았다. 권한 오류로 조기 종료된 두 실행은 장애 기록에 보존한다.

| 측정 항목 | 기존 v3/agentcore | 목표 | 개선판 AWS 실측 |
|---|---:|---:|---|
| 리뷰 처리 시간 | 81.322초 | 30초 미만 | 62.703초 |
| Harness의 도구 요청 | 13회 | 3~5회 | 11회 |
| 지식 베이스 검색 | 2회 | 2회 유지 | 2회 |
| 리뷰 성공 | 1건 중 1건 | 95% 초과 | 1건 중 1건 |

## 1차 결과와 다음 실험

동일한 PR #5 이벤트를 재전송했다. [기존 댓글](https://github.com/kimbirdwon/codebuddy-agent/pull/5#issuecomment-7713499002)과 [1차 개선 댓글](https://github.com/kimbirdwon/codebuddy-agent/pull/5#issuecomment-7715260304) 모두 빈 목록 오류와 PEP 8 위반을 지적했다. 각 버전의 성공 실행 한 건씩 비교하면 처리 시간은 18.619초(22.9%), 전체 도구 요청은 2회(15.4%) 감소했다. 반복 측정한 평균이나 개별 변경의 인과 효과는 아니다.

1차 개선 실행에서 검색은 0.428초, Harness는 62.205초였다. PR 조회, 통합 분석, Jira 등록, 댓글 작성, Slack 발송 요청은 각각 1회였다. 나머지 6회는 작업 계획을 갱신하는 내장 도구 todo_write였다. 각 요청의 시간 기여도와 두 내부 생성 작업의 성공 여부는 이 로그만으로 확인할 수 없다.

2차 실험은 [AWS 도구 선택 규칙](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/harness-tools.html)에 따라 모델이 선택할 수 있는 도구를 review 대상의 이름 패턴으로 제한한다. 등록된 일곱 도구와 집계 기준을 유지한다. 배포 후 ToolCounts에서 실제 Gateway 호출과 todo_write 제거를 확인하고 댓글, 테스트 제안, Jira와 Slack을 다시 검증한다. 2차 결과는 아직 미측정이다.

## 가설과 변경

기존 지표에는 도구 이름이 없다. 13회 중 중복 호출 수나 가장 오래 걸린 단계는 아직 모른다. Gateway의 24시간 집계는 단일 PR의 ToolCalls와 구분한다.

1. 측정 전용 커밋 `3496357`에서 리뷰 Lambda에 PR 번호, 도구별 요청 수, 검색 및 Harness 구간 시간을 추가했다. 도구 Lambda는 실행 시간과 예외 유형을 기록한다.
2. 두 검색을 동시에 요청하고 기존 순서와 중복 제거 방식을 유지했다.
3. 분석 도구에 선택 인자 `include_suggestions`를 추가했다. 참이면 Radon 분석 후 테스트와 리팩토링을 동시에 생성한다. 두 모델 요청은 그대로 발생한다. 결과 중 하나가 실패해도 나머지를 반환하고 누락된 항목을 표시한다.
4. Harness에 동일 분석 결과를 재사용하고 최종 응답에서 PR 댓글을 반복하지 않도록 지시했다. 등록 도구 7개와 모델은 유지했다.

## 서울 리전 배포 검토

기존 codebuddy 스택 전용이다. CloudShell 홈에 codebuddy-perf.zip을 업로드한 후 실행한다. 새 작업 폴더 경로를 기록한다.

```bash
(
  set -eu
  export AWS_DEFAULT_REGION=ap-northeast-2 AWS_REGION=ap-northeast-2 AWS_PAGER=""
  folder=$(mktemp -d "$HOME/perf.XXXXXX")
  cd "$folder"
  pwd
  unzip -q "$HOME/codebuddy-perf.zip"
  bash preflight.sh
  aws cloudformation describe-stacks --stack-name codebuddy --query 'Stacks[0].StackStatus'
  bucket="codebuddy-artifacts-$(aws sts get-caller-identity --query Account --output text)"
  aws cloudformation package --template-file template.yaml --s3-bucket "$bucket" --s3-prefix codebuddy/perf --output-template-file packaged.yaml
  aws cloudformation deploy --stack-name codebuddy --template-file packaged.yaml --capabilities CAPABILITY_IAM --no-execute-changeset
)
```

CloudFormation의 codebuddy 변경 세트에서 Lambda 코드, Gateway 대상 스키마, Harness 프롬프트 변경을 확인한다. 동일 패키지를 공유하는 Provision 함수도 변경될 수 있다. 컬렉션 또는 KB 삭제·교체가 있다면 실행을 보류한다. 기존 스택 파라미터를 유지한다.

## 재검증

스택 업데이트 후 새 작업 폴더에서 `python3 check_deployment.py`를 실행한다. 성공하면 측정 시작 시간이 기록된다. PR #5의 코드와 이벤트를 유지하고 열린 이벤트를 한 번만 재전송한다. 실제 댓글, Jira 티켓, Slack 알림이 중복 생성될 수 있다. 측정 중 다른 PR을 실행하지 않는다.

`python3 check_deployment.py --results`로 PR 5의 실행별 결과를 기록한다. ToolCounts는 모델이 요청한 횟수다. 도구 Lambda의 tool_execution과 내부 analysis_step은 따로 집계한다. 병렬 구간 시간은 단순 합산하지 않는다. 기본 지표에 과거 데이터가 섞이면 전체 평균을 사용하지 않는다.

빈 목록 결함, PEP 8 근거, 복잡도, pytest 예시, 수정안, Jira 연결과 Slack 수신이 유지되는지 확인한다. 같은 조건에서 여러 번 측정하기 전에는 성공률이나 일반적인 개선율을 단정하지 않는다.
