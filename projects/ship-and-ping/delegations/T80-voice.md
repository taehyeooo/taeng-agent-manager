# T80 영상 내레이션 또렷하게 (브랜치 docs/T80-demo-video, PR #76, 머지 금지)

너는 작업 에이전트(Claude Code)다. PR #76의 3판 영상(`docs/presentation/demo/shipandping-demo.mp4`, 스크립트 `web/qa/t80-demo-video.mjs`, 31e007a)에서 **소리만** 고친다. 장면·자막·화면은 그대로.
셸 변수·명령 치환·인터프리터 실행 대신 경로를 그대로 쓰고 Read·Write 도구를 사용하세요(sed -i·heredoc 금지, 커밋 메시지는 Write로 파일에 쓰고 `git commit -F`). 영상 생성 명령은 가드에 막히니 `orca orchestration ask`로 매니저에게 실행을 부탁하라(지난번과 같은 인수: `--assets=/Users/gimtaehyeong/orca/presentation-assets '--resolved=/Users/gimtaehyeong/Downloads/ScreenRecording_11-30-2026 17-42-50_1.mov' --bgm=/Users/gimtaehyeong/Downloads/the_mountain-technology-upbeat-199140.mp3 --tts=/Users/gimtaehyeong/orca/tools/edge-tts-7.3.1/bin/edge-tts`). 일반 push → worker_done. **병합 금지.**

## 사용자 요청(그대로)
"나레이션 조금더 또렷하게 해줘"

## 바꿀 것
1. 내레이션 속도 `--rate=+5%` → `--rate=+0%`(조금 천천히). 장면 길이 검사는 그대로 통과해야 한다 — 넘치면 그 장면 문장만 짧게 다듬되 뜻은 유지.
2. 목소리 처리: 내레이션에 `highpass=f=90`, 말소리 대역을 살짝 올리는 `equalizer=f=3000:t=q:w=1:g=3`, 가벼운 `acompressor`(예: threshold -20dB, ratio 3, attack 5, release 120)를 걸어 음량을 고르게.
3. 음악: 기본 음량을 지금보다 낮추고(예: 내레이션 없는 구간 기준 지금보다 약 4dB 낮게), 내레이션 구간 줄임을 약 10dB → 약 15dB로 키운다(sidechaincompress threshold·ratio 조정). 페이드·loudnorm(-16 LUFS)은 유지.
4. 확인: 내레이션 구간과 음악만 있는 구간의 평균 음량 차이를 `ffmpeg ... volumedetect` 또는 `ebur128`로 재서 README에 "내레이션 구간 음악 대비 +N dB" 한 줄로 적는다. narration.md의 길이 표도 갱신.

## 보고 (worker_done)
바꾼 값(속도·EQ·압축·음악 줄임), 음량 측정값 전/후, 길이, 커밋.
