# 쉽앤핑 T54·T59 최종 검수 — PR #51 (e8d86f7) → PR #54 (3ff1a0a, T54 위) (Codex 다른 세션, 코드 수정 금지)

너는 검수 에이전트(Codex)다. **코드를 고치지 말고 지적만** 한다. 명령은 경로를 그대로 하나씩, 파일은 Read 도구로. 웹은 로컬, Rust·DB는 `gh pr checks 51`·`gh pr checks 54`. 이전 검수에서 나머지는 확인됐다. **아래 수정분과 회귀만** 본다.

## PR #51 (feat/T54-profile-resources, e8d86f7)
- 정상 이름 오탐 해소(PyTorch·TensorFlow·NestJS·Socket.IO·spring-boot-starter-web·google-cloud-storage·Django REST framework 등)와 동시에 **자격증명 거부가 약해지지 않았는지**(공백·탭 분리 Bearer, sk 접두사+긴 값, Base64·퍼센트·전각, 긴 무작위 토큰 — 몇 가지 우회를 직접 시도)
- 390px 주간 서버 카드 툴팁 겹침 해소(기본·200%), server_series QA 응답

## PR #54 (feat/T59-queue-time, 3ff1a0a) — `git diff origin/feat/T54-profile-resources...origin/feat/T59-queue-time`
- 대기 표본 없이 열린 사건의 거짓 해결: 개설 시점 방식·기준선 고정(재현: 127ms 기준선, v1 700ms 10회 개설 → 대기 포함 1건 + v2 핸들러 700ms 5건 → 해결 안 됨)
- 동시 수집 부하에서 첫 판정 5.7초·반복 0.69초가 서비스 RPC 8초 시간 제한 안인지, cron 순차 지연
- T54 최신 병합으로 깨진 곳

## 보고
PR별 결론(높음 없으면 통과)·지적(심각도·파일:줄·재현)·CI를 `orca orchestration worker_done` 한 번에. 배포 순서(마이그레이션 파일 목록) 포함. PR 댓글 금지.
