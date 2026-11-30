# T80 시연 영상 3판 — 실제 휴대폰 알림·앱 화면 + 내레이션 + 배경음악 (브랜치 docs/T80-demo-video, PR #76, 머지 금지)

너는 작업 에이전트(Claude Code)다. PR #76의 2판 영상(74초, `docs/presentation/demo/shipandping-demo.mp4`, 녹화 스크립트 `web/qa/t80-demo-video.mjs`)을 3판으로 바꾼다.
셸 변수·명령 치환·인터프리터 실행 대신 경로를 그대로 쓰고 Read·Write 도구를 사용하세요(sed -i·heredoc 금지, 커밋 메시지는 Write로 파일에 쓰고 `git commit -F`). 가드에 막히는 명령(예: npm run qa:t80)은 `orca orchestration ask`로 매니저에게 실행을 부탁하라. 일반 push → worker_done. **병합 금지.** 유료 도구 금지.

## 사용자 요청(그대로)
- "영상에 웹뿐만 아니라 앱에서도 확인이 가능하고 서로 연동된다는 것도 알려주면 좋을거 같은데 앱 시뮬레이터로 녹화해서. 이왕 알림이 뜨는것도 확인해주면 좋을 거 같고."
- "소리랑 나레이션을 넣고 싶은데 기계적인 목소리 말고 bgm이랑 넣어줘" → 목소리 "인준", 음악 Technology Upbeat로 확정.

## 재료 (읽기만, 원본은 고치지 말 것)
| 파일 | 내용 |
|---|---|
| `/Users/gimtaehyeong/orca/presentation-assets/phone-push-s2.mov` | 사용자의 실제 iPhone 화면 녹화 10초(1180×2556, 소리 있음 — 소리는 쓰지 말 것). 0~1초 trova 개요 → 약 1.5초 상단에 실제 쉽앤핑 알림 배너 "[쉽앤핑] trova · 장소 목록 보기가 느려졌… 평소 약 0.1초 → 지금 약 3.0초" → 알림을 눌러 문제 상세 |
| `/Users/gimtaehyeong/orca/presentation-assets/app-open.mp4` | iOS 시뮬레이터: 홈 화면 영문 Ship&Ping 아이콘을 누르면 주소창 없이 앱(PWA)이 열림, 약 5초 |
| `/Users/gimtaehyeong/orca/presentation-assets/app-incident.mp4` | iOS 시뮬레이터 앱: 개요(열린 문제 1개) → 문제 탭 → "장소 목록 보기가 느려졌어요" 상세 → AI 조사 요청문 복사. 86초짜리지만 앞뒤로 멈춘 구간이 많다 — 움직이는 부분만 잘라 쓸 것(ffmpeg freezedetect 등) |
| `/Users/gimtaehyeong/Downloads/the_mountain-technology-upbeat-199140.mp3` | 배경음악 Technology Upbeat (Pixabay 콘텐츠 라이선스, 저작자 표기 불필요. YouTube Content ID 등록 곡 — README에 적어 둘 것) |
| `/Users/gimtaehyeong/orca/tools/edge-tts-7.3.1/bin/edge-tts` | 내레이션용 음성 합성(보안 검토 후 전용 가상환경에 설치됨). 목소리 `ko-KR-InJoonNeural`. 사용 예: `edge-tts --voice ko-KR-InJoonNeural --rate=+5% --text "<문장>" --write-media <출력.mp3>`. 대본 문장 외의 데이터(키·개인정보)는 넣지 말 것(문장이 Microsoft 서버로 감) |

재료 파일은 커밋하지 말고(용량), 영상 만들 때 작업 폴더 밖 경로에서 직접 읽어라. 최종 mp4와 대표 프레임, README, 스크립트만 커밋한다.

## 바꿀 것
1. 길이 **80초 이하**(목표 72~78초). 기존 8장면 흐름(훅 → 감지 → 알림 → 요청문 → AI → 해결 → 이점 → CTA)은 유지하되 아래를 넣는다.
2. **실제 휴대폰 알림**: 기존 03(휴대폰 틀 안 예시 알림) 대신 `phone-push-s2.mov`의 알림 배너가 뜨는 순간과 눌러서 상세로 가는 구간을 쓴다. 자막 예: "휴대폰에 바로 알림 — 실제 화면". 세로 영상은 1920×1080 안에 기기 틀이나 둥근 모서리 카드로 넣고, 옆 빈 곳에 양·짧은 문구.
3. **웹과 앱 연동** 장면 하나(7~9초): 왼쪽 PC 웹 문제 화면(기존 녹화), 오른쪽 `app-incident.mp4`의 앱 문제 화면을 나란히 — 자막 "웹에서도, 앱에서도 같은 문제를 바로". 앞에 `app-open.mp4`로 "홈 화면 아이콘 → 앱처럼 열림"을 2~3초 넣어도 된다.
4. **내레이션**: 장면마다 한두 문장, 인준 목소리. 말이 자막보다 길면 안 된다 — 각 mp3 길이를 ffprobe로 재서 장면 길이 안에 들어가게 문장을 다듬는다(장면 시작 0.3초 뒤 시작, 끝 0.3초 전 끝). 자막과 내레이션은 같은 내용이되 내레이션은 말투로 자연스럽게. 숫자는 실제 시험 값만(감지 2분, 알림 2초, AI 원인 판단 45초). 지어낸 경험담·과장 금지.
5. **배경음악**: 전체에 깔고 앞 1초 페이드인, 끝 2초 페이드아웃. 내레이션이 나올 때는 음악을 충분히 줄인다(ffmpeg `sidechaincompress` 또는 구간별 볼륨). 말이 또렷이 들려야 한다. 음량은 최종 -16 LUFS 근처(`loudnorm`).
6. 소리를 넣은 최종본을 같은 경로 `shipandping-demo.mp4`에 덮어쓰고(AAC 소리 포함), 대표 프레임과 README 장면 표(구간·자막·내레이션·화면·출처: 실제 녹화/예시 데이터)를 갱신한다. 내레이션 대본은 `docs/presentation/demo/narration.md`로 남긴다.

## 확인
- `ffprobe`로 길이 ≤ 80초, 영상·소리 스트림 둘 다 있는지.
- 장면별 대표 프레임을 눈으로 확인(자막 겹침·잘림·빈 화면 없음).
- 내레이션 구간과 자막 구간이 어긋나지 않는지(장면별 시작·끝 시각 표).

## 보고 (worker_done)
길이, 장면 표(구간·자막·내레이션 첫 몇 단어·화면 출처), 음악 줄임 방식, 커밋·PR, 못 한 것.
