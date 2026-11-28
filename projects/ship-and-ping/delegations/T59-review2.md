# 쉽앤핑 T59 재검수 — PR #54 (커밋 5f3c2a2) 대기 시간·응답 멈춤 (Codex 다른 세션, 코드 수정 금지)

너는 검수 에이전트(Codex)다. **코드를 고치지 말고 지적만** 한다. PR: https://github.com/ship-and-ping/ship-and-ping-backend/pull/54 (브랜치 feat/T59-queue-time, 기준 feat/T54-profile-resources). 지시문: 레포 `prompts/tasks/T59.md`. T54와의 차이만 본다(`git diff origin/feat/T54-profile-resources...HEAD`).
명령은 경로를 그대로 하나씩, 파일은 Read 도구로. Rust·DB 결과는 `gh pr checks 54`.

## 이전 검수 지적 (각각 재현 시나리오로 고쳐졌는지 확인)
[높음1] 해결 직후 같은 5분 버킷에서 다시 멈추면 s.version=NULL → opened_version NOT NULL 위반으로 evaluate_all 전체 롤백(12:01 해결·12:02 멈춤·12:03 판정)
[높음2] T46 기준선 전환 없음 → 핸들러 기준 127ms 기준선과 대기 포함 727ms 비교로 상대 느림 오탐
[높음3] 30초 배치 도착 전에 10초 창 확정 → 여러 인스턴스 배치 지연으로 멈춤 오탐
[높음4] ingest.rs 구 계측 성공이 flow에서 빠짐 → 순차 배포 중 오탐
[높음5] flow에 버전 없음 → v1·v2 공존 시 잘못된 열린 버전, 해결 증거 누락
[중간] 브라우저·공개 키 요청 대기 합산, queue_ms=-1+11000ms 200 처리 순서, timeout_ms 600000 경계 불일치, Worker→DB→요청문 통합 재생·5분 경계 테스트

## 함께 볼 것
- 수정으로 새로 생긴 회귀: 기존 앱(대기 값 없음) 판정 불변, T46 해결 판정·quiet 종료, evaluate_all 실행 시간(인덱스·전체 스캔), 한 앱의 잘못된 데이터가 다른 앱 판정을 막지 않는지.
- 마이그레이션이 새 파일만·권한 규칙 유지. T55·T56 범위 침범 없음.
- 300명 시험에서 기대: 대기 비중 큰 느림 → 경보 + 요청문이 CPU/대기 지목, 10초 멈춤 → 경보, 정상 구간 → 경보 없음. 이 세 가지가 테스트로 고정됐는지.

## 보고
`orca orchestration worker_done`(또는 send)으로: 결론(통과/미통과), 지적 목록(심각도·파일:줄·이유·재현), CI 결과. PR에 댓글 쓰지 않는다.
