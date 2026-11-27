# 쉽앤핑 T45 검수 — PR #43 걸린 시간 정확도 (Codex 다른 세션, 코드 수정 금지)

PR https://github.com/ship-and-ping/ship-and-ping-backend/pull/43 (브랜치 fix/T45-duration-accuracy), 지시문 `prompts/tasks/T45.md`. Windows라 cargo 실행 불가 — Rust·DB는 `gh pr checks 43`. 명령은 경로를 그대로 하나씩, 파일은 Read 도구로.

## 볼 것
1. 정확성: 3~7.5초 구간 세분화와 기존 16칸 hist 호환(옛 행 읽기·합치기 `private.sum_hist`·`hist_percentile`·`duration_bin`), 수집(Worker)이 새 칸으로 쓰고 DB가 옛/새를 섞어 합칠 때 칸 어긋남 없음, 5초 기준·기준선 2배 판정 경계가 바뀌지 않음, evaluate_all·baselines·기능 화면 API·메일·요청문 표시('약').
2. **배포 순서 위험**: 마이그레이션과 Worker 배포 사이(어느 쪽이 먼저든) 수집·판정이 깨지지 않는지. 운영 반영 순서를 권고로 적어라.
3. 마이그레이션: 새 타임스탬프 파일, 기존 파일 미수정, 권한·search_path, 큰 테이블 잠금 시간.
4. 테스트가 실측 재현(6.25→6.3, 3.30→3.3)과 경계를 고정하는지, 변형 검사. 비밀값.

## 보고
worker_done: 결론(통과/미통과), 지적(심각도·파일:줄·재현), 배포 순서 권고. PR 댓글 금지.
