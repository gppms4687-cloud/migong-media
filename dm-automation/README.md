# 댓글 키워드 DM 폴링 (실행 저장소)

댓글에 키워드를 남긴 사람에게 정리본 링크를 비공개 답장(DM)으로 보낸다.
웹훅 서버 없이 GitHub Actions가 15분마다 댓글을 확인하는 폴링 방식이다.

## 왜 실행이 이 저장소인가

- `IG_USER_ID` / `IG_ACCESS_TOKEN` 시크릿이 이미 이 저장소(migong-media)에 있다.
  비공개 저장소에는 IG 시크릿이 없어, 토큰을 옮기지 않고 실행만 여기로 옮겼다
  (2026-12-12 결정).
- 키워드 규칙, 정리본 링크, 발송 상태는 비공개 저장소
  `migong-content-topics`의 `dm-automation/`에 그대로 둔다.
  정리본 링크와 댓글 ID 기록을 공개 저장소에 남기지 않기 위해서다.
- 워크플로는 `TOPICS_TOKEN`으로 비공개 저장소를 체크아웃해 규칙을 읽고,
  발송 뒤 상태 파일(`dm-state.json`)만 그 저장소에 되돌려 커밋한다.

## 파일

| 파일 | 역할 |
|---|---|
| `tools/dm_poll.py` | 폴링·매칭·발송 스크립트 (표준 라이브러리만 사용) |
| `tools/test_dm_poll.py` | 단위 테스트 (실제 발송 없음) |
| `dm-automation/dm-keyword-poll.yml.example` | 워크플로 원본. `.github/workflows/dm-keyword-poll.yml`로 복사해야 동작 |
| 비공개 저장소 `dm-automation/dm-keywords.json` | 규칙: 주제번호, 키워드, 대상 게시물, DM 본문, enabled |
| 비공개 저장소 `dm-automation/dm-state.json` | 보낸/불확실한 댓글 ID 기록 (중복 발송 방지) |
| 비공개 저장소 `dm-automation/dm-template.md` | 정리본 DM 템플릿과 광고 고지 |

## 안전 기본값 (전부 꺼짐)

- 이 저장소 Variable `DM_AUTOMATION_ENABLED`가 `yes`가 아니면 예약 실행이 돌지 않는다.
- `DM_DRY_RUN` 기본값은 켜짐이다. `no`로 바꿀 때만 실제 DM이 나간다.
- 규칙마다 `enabled: false`가 기본이다.
- `dm_text`에 `{자리표시자}`가 남아 있으면 발송하지 않는다.
- 내 댓글, 7일 지난 댓글, 이미 보낸 댓글, 결과가 불확실했던 댓글은 건너뛴다.
- 발송 결과가 불확실하거나 API 오류가 나면 그 실행을 중단하고 자동 재시도하지 않는다.
- 실제 발송 전에는 상태 파일을 비공개 저장소에 쓸 수 있는지 `git push --dry-run`으로
  먼저 확인한다. 못 쓰면 DM을 보내지 않고 중단한다 (중복 발송 방지).
- 실행당 최대 20건 (`DM_MAX_SEND_PER_RUN` 변수로 조정).
- 공개 답글은 `DM_PUBLIC_REPLY_ENABLED=yes`일 때만 나간다.
- 동시 실행은 concurrency 그룹으로 막는다.

## 켜는 순서

0. 워크플로 파일 설치 (한 번만, 사람이 직접)
   - 몽실이 GitHub 앱에는 워크플로 파일 쓰기 권한이 없어
     `.github/workflows/`에 직접 넣지 못할 수 있다 (403).
   - GitHub 웹에서 migong-media > Add file > Create new file로
     `.github/workflows/dm-keyword-poll.yml`을 만들고,
     `dm-automation/dm-keyword-poll.yml.example` 내용을 그대로 붙여 넣는다.
   - 또는 GitHub 앱 설치 설정에서 Workflows 권한을 허용하면 몽실이가 넣을 수 있다.

1. Meta 개발자 앱 권한 확인
   - 필요한 권한: `instagram_business_basic`,
     `instagram_business_manage_comments`,
     `instagram_business_manage_messages` (인스타그램 로그인 방식 기준).
   - 기존 토큰 스코프에는 게시·메시지 권한이 있고 댓글 권한이 없을 수 있다.
     댓글 권한이 없으면 앱에 추가하고 장기 토큰을 재발급해
     이 저장소의 `IG_ACCESS_TOKEN` 시크릿을 교체한다. 토큰은 채팅·커밋·로그에
     붙여넣지 않는다.
   - 테스터가 아닌 일반 댓글 작성자에게 보내려면 Advanced Access,
     즉 앱 검토(App Review)와 비즈니스 인증이 필요할 수 있다.
2. `TOPICS_TOKEN` 범위 확인
   - 비공개 저장소 체크아웃과 `dm-state.json` 커밋·푸시가 가능해야 한다
     (Contents Read and write). 읽기만 가능하면 실제 발송 단계에서
     push dry-run 검사가 실패해 DM이 나가지 않는다.
3. 이 저장소(migong-media) Variables 등록
   - `DM_AUTOMATION_ENABLED=yes` (폴링 시작, 아직 dry-run)
   - `DM_DRY_RUN=no` (실제 발송 시작. 마지막 단계)
   - 선택: `IG_LOGIN_TYPE`, `GRAPH_API_VERSION`,
     `DM_PUBLIC_REPLY_ENABLED`, `DM_MAX_SEND_PER_RUN`
   - IG 시크릿은 이미 이 저장소에 있으므로 새로 넣지 않는다.
4. 규칙 활성화 (비공개 저장소)
   - 게시 후 media ID와 정리본 링크를 `dm-keywords.json`에 넣고 `enabled: true`.
5. 확인
   - Actions에서 `dm-keyword-poll`을 dry_run=true로 수동 실행해
     "보낼 예정" 로그를 확인한 뒤, `DM_DRY_RUN=no`로 바꾼다.

## 한계

- 폴링이라 실시간이 아니다. 댓글 후 최대 15분 + GitHub cron 지연만큼 늦을 수 있다.
- 비공개 답장은 댓글당 1통, 댓글 후 7일 안에만 보낼 수 있다.
  팔로우하지 않은 사람에게는 DM이 요청함으로 갈 수 있다.
- 장기 토큰은 약 60일마다 갱신이 필요하다.
- 비공개 저장소의 옛 워크플로(`.github/workflows/dm-keyword-poll.yml`)는
  IG 시크릿이 없어 동작하지 않으므로 제거했다. 실행은 이 저장소에서만 한다.
