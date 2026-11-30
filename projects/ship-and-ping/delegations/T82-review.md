# 쉽앤핑 T82 검수 — PR #77 앱 아이콘 영문 워드마크 교체 (Claude 다른 세션, 코드 수정 금지)
너는 검수 에이전트다. 지적만 한다. PR: https://github.com/ship-and-ping/ship-and-ping-backend/pull/77. 파일은 Read 도구로(이미지도 Read로 볼 수 있음). CI `gh pr checks 77`. 로컬 빌드 금지. PR 댓글 금지. 빠르게(10분 안) 본다.
1. manifest.webmanifest icons(크기·purpose·경로), index.html apple-touch-icon·favicon 링크, sw.js 알림 아이콘 경로가 모두 존재하는 새 파일을 가리키는지. 지운 옛 파일(apple-touch-icon.png·sheep-512.png·sheep-maskable.png)을 다른 곳(코드·메일 템플릿·worker/src 알림·docs·README·Landing 등)에서 아직 참조하지 않는지 레포 전체 grep.
2. 새 아이콘 이미지들을 열어 글자가 잘리지 않는지(maskable 안전 영역), 32px에서 읽히는지.
3. 캐시: 파일 이름이 바뀌어 옛 아이콘이 남지 않는지.
보고: `orca orchestration worker_done` — 결론(높음 없으면 통과), 지적, CI.
