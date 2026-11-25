# 가드 개선 — 작업자가 읽기 명령 때문에 사람 확인 창에 멈추지 않게

너는 Orca 작업 에이전트다. taeng-agent-manager 레포의 새 작업 폴더에서 일하고 PR까지 만든다. **머지하지 않는다.**

## 배경 (2026-11-25 사용자 지시 "고쳐")
서비스 레포(ship-and-ping-backend)의 Orca 워커(Claude Code)가 읽기만 하는 명령에서 `am guard`의 "무엇이 실행될지 미리 확인할 수 없는 명령 — 사람이 직접 판단" 확인 창에 계속 멈췄다. 그 창은 워커 터미널에만 뜨고, Orca는 매니저에게 '거절'만 허용하며 1분쯤 뒤 닫혀서 **사용자가 매번 워커 터미널에 가서 눌러야 했다.** 사용자: "승인은 여기 매니저 에이전트에서 하는 거 아니야? 왜 내가 가서 누르고 있어".

실제로 멈춘 명령(전부 읽기 전용):
1. `run=$(bash "<…>/reviewflow/0.1.0/scripts/review.sh" collect 1); echo "$run"; cat "$run/meta.json"; ls "$run"; wc -c "$run"/*`
2. `tail -30 docs/위임로그/김태형.md && ls prompts && grep -n -i "디자인\|D1\|design" docs/plans/x.md | head -40; cat .claude/settings.json; B="/abs/path/brand"; file "$B"/*; ls -la "$B"`
3. `S="/abs/.../search.py"; echo skip`
4. `f=docs/specs/2026-11-24-ship-and-ping-feature-spec.md; grep -n "^#" $f | head -60; awk '/^## 0/,/^## 2/' $f | head -80`
5. `python3 "/Users/gimtaehyeong/.claude/plugins/cache/ui-ux-pro-max-skill/ui-ux-pro-max/2.15.0/.claude/skills/ui-ux-pro-max/scripts/search.py" "monitoring dashboard friendly status alerts" --design-system --density 5 -f markdown` (그 밖에 `--domain ux -n 3` 형태 여러 번)

## 먼저 읽기
- `AGENTS.md`의 '실행 시점 강제 — am guard', '알려진 한계', 승인 정책
- `am/guard.py` 전체 구조: `classify_command`, opaque 판정(`환경 변수 접두`, `_script_run_verdict`, `_readonly_tail`, `_reviewflow_collect`·`_plugin_script` — reviewflow 0.1.0을 '검토한 고정 버전'으로 허용한 방식), `_opaque_policy`, 감사 로그
- `tests/test_guard.py`의 원칙 표(`USER_FOLDER_TABLE` 등)와 훅 테스트 방식

## 할 일 — 테스트 먼저
1. **리터럴 셸 변수 치환**: 값이 순수 리터럴(따옴표 문자열·경로, `$`·백틱·`$(...)`·글롭 확장 없음)인 `NAME=값` 대입 뒤, 같은 줄의 이후 단계에서 `$NAME`/`"$NAME"`/`${NAME}`를 그 값으로 바꿔 놓고 **기존 규칙으로 그대로 판정**한다. 대입 자체는 opaque 사유가 아니다. 위 2·3·4번이 (그 밖에 위험 신호가 없으면) 확인 없이 통과해야 한다. `export`·명령 앞 환경 변수 접두(`FOO=1 cmd`)는 지금처럼 위험으로 본다. 값이 동적이면(치환·다른 변수 참조) 지금처럼 확인.
2. **명령 치환 결과를 담는 변수(1번)**: `run=$(<허용된 읽기 명령>)` 뒤 `"$run"`을 읽기 명령 인수로만 쓰면 허용할 수 있는지 판단해 구현하거나, 어렵다면 그대로 두고 PR 본문에 이유를 쓴다. (reviewflow collect 자체는 이미 허용 대상)
3. **awk 범위 패턴**: `awk '/a/,/b/' 파일`처럼 출력 리다이렉트·`system`·`getline`·파이프·`print >` 없는 순수 필터는 읽기 전용으로 허용(이미 '단순 필터'를 아는 부분을 넓힌다).
4. **검토한 디자인 스킬 검색 도구**: `ui-ux-pro-max` 2.15.0의 `scripts/search.py`를 reviewflow 0.1.0처럼 **고정 버전·경로**로 허용한다. 먼저 search.py(와 그것이 import하는 같은 폴더 파일)를 직접 읽고 PR 본문에 근거를 적는다: 파일 쓰기·네트워크·하위 프로세스가 있는지, 있다면 어떤 옵션에서인지(예: 결과를 파일로 저장하는 옵션). **읽기 전용 옵션 조합만** 허용하고 쓰기 옵션은 지금처럼 확인. 파일 내용이 바뀌면(해시 고정 등 reviewflow와 같은 방식) 허용하지 않는다.
5. **Orca 워커에서는 '확인 창' 대신 '차단 + 안내'**: 가드가 Claude 워커에서 opaque 사유로만 확인(ask)을 내려야 할 때, 그 세션이 Orca 워커이면(Orca가 워커 터미널에 넣는 환경 변수를 실제로 확인해서 판별 — 추측 금지, 근거를 PR 본문에) 확인 창 대신 **차단(exit 2)** 하고 메시지로 대안을 알려 준다: "사람 확인이 필요한 명령이라 워커에서는 실행하지 않습니다. 변수·명령 치환 없이 경로를 그대로 써서 나눠 실행하거나, 꼭 필요하면 `orca orchestration ask`로 매니저에게 물으세요." 승인 관문(gate)·금지 판정은 지금과 같다(더 느슨하게 만들지 않는다). 매니저 세션(워커가 아님)과 사람이 직접 쓰는 세션은 지금처럼 확인 창.
6. **AGENTS.md 갱신**: 가드 절에 위 1·3·4·5를 짧게, '위임' 절에 "지시문에 '셸 변수·명령 치환·인터프리터 실행 대신 경로를 그대로 쓰고 Read·Write 도구 사용'을 넣는다" 한 줄. 알려진 한계에 남는 것(2번을 못 했으면 그것) 기록.

## 지킬 것
- 더 위험하게 만들지 않는다: 쓰기·삭제·배포·외부 전송·비밀값·승인 조작·사용자 폴더(`~/.config/agent-manager`) 보호 판정은 그대로. 기존 테스트는 모두 통과해야 하고, 바뀐 기대값이 있으면 PR 본문에 하나씩 이유를 적는다.
- 변형 검사: 새 허용 규칙마다 "살짝 바꾸면 다시 확인/차단돼야 하는" 반례 테스트(값에 `$(` 포함, awk에 `system(`, search.py 경로·버전 다름, 쓰기 옵션, 워커 판별 변수 없음)를 함께 넣는다.
- 의존성 추가 금지(표준 라이브러리만). 상태 파일(`projects/*/project.json`, `.am/`) 직접 수정 금지.
- 이 작업 중에도 셸 변수·명령 치환을 쓰지 말고 경로를 그대로 써라(가드에 걸린다).

## 확인
- `python -m unittest discover -s tests` 전부 통과(결과 줄 수 첨부).
- 위 '실제로 멈춘 명령' 1~5를 `python -m am guard` 판정(테스트 또는 직접 실행)으로 전/후 결과 표.

## PR
- 브랜치 `fix/guard-worker-readonly`, 커밋 `fix: …`/`test: …`/`docs: …`.
- PR 제목 `fix: 워커가 읽기 명령에서 사람 확인 창에 멈추지 않게`, 본문: 바뀐 판정 표(전/후), search.py 검토 근거, Orca 워커 판별 근거, 남은 한계.
- `gh pr checks`로 CI(Ubuntu·Windows) 결과까지 확인. **머지 금지.** git 쓰기가 막히면 막힌 명령과 오류를 그대로 보고한다.

## 보고 (마지막 메시지, 한국어)
PR 주소, 바뀐 파일, 테스트 결과, 전/후 판정 표, CI 결과, 못 한 것과 이유.
