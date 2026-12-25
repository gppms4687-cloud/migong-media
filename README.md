# insta-auto · @migongmom_on_the_road 게시 자동화

인스타그램 캐러셀·릴스와 스레드 게시를 **공식 API만으로** 자동화하는 코드입니다.
사람이 하는 일은 ① 사진·문구 준비 ② 결과물 눈으로 검수 ③ `approved: true` 로 바꾸기, 세 가지뿐이고 나머지는 코드가 합니다.

> 안전장치: 기본값은 **dry-run(아무것도 안 보냄)** 입니다. 실제 게시는 `--live` 옵션과 환경변수 `LIVE_PUBLISH=yes` 가 **둘 다** 있어야만 일어납니다.

> **운영 원칙(2026-12-07): 실제 게시·재게시·삭제는 이 저장소의 GitHub Actions와 Meta 공식 API로만 실행합니다. 인스타그램·스레드 앱/웹 브라우저에서 직접 올리거나 지우지 않습니다. 로컬 `--live` 실행은 코드에서 차단됩니다.**

**인스타그램 게시 형식**

주제 다섯 개를 이미지 한 장씩에 담아 프로필 기본 그리드에 5장짜리 캐러셀 한 건을 게시합니다. 같은 내용의 릴스 한 건은 `share_to_feed: false`로 게시해 릴스 탭에 표시합니다. 한쪽만 게시된 경우에는 기존 게시 번호를 보존하고 누락된 형식만 올립니다.

---

## v3 정규 제작

2026-12-11 한국 날짜부터 신규 승인에는 해시로 고정된 비공개 editorial.json이 필요합니다. 비공개 저장소의 GPT_PROMPT.md와 AUTOMATION_HANDOFF.md가 우선합니다. prepare_bundle.py가 studio.py를 통해 4:5 카드 5장과 21초 또는 48초 릴스를 만들고 검수 이후에만 전달합니다. 카드 규격과 첫 2초 움직임, 길이, 제휴 고지, 공개 등록 확인 기록을 검사합니다. 인포크 등록 결과는 정규 작업에서 공개 화면과 대조합니다. 기존 승인 자료를 재생성하지 마세요. 아래 예전 예제와 로컬 명령은 과거 자료의 오프라인 점검용입니다.

## 1. 무엇을 자동으로 하나요?

| 단계 | 코드 | 하는 일 |
|---|---|---|
| 메타데이터 제거 | `insta_auto/metadata.py` | 사진의 EXIF(촬영일·기기명)·GPS·XMP·ICC를 지우고 sRGB JPEG로 저장. 영상은 ffmpeg로 태그 제거 |
| 캐러셀 렌더링 | `insta_auto/render.py` | 1080×1350 JPEG 5장. 첫 장부터 정보 제공, 크림색 점무늬·웃는 꽃·둥근 라벨. 글자는 가장자리에서 64px 안쪽(규칙 최소 5px) |
| 릴스 렌더링 | `insta_auto/render.py` | v3 원본 영상 또는 사진과 별도 자막 장면으로 1080×1920(9:16) MP4. `01 ·` 번호 굵은 자막 + 반투명 크림 바, H.264/AAC 30fps |
| 캡션 | `insta_auto/captions.py` | 4줄(훅 / 요약 / 👉저장·공유 / 해시태그 3~5개). 쿠팡 상품이면 대가성 문구 자동 추가 |
| 스레드 본문 | `insta_auto/captions.py` | 신규 승인분은 전용 사진과 다정한 짧은 본문을 사용하고 상품 확인 시에만 첫 답글에 인포크 링크를 쓴다. |
| 규칙 검사 | `insta_auto/pipeline.py` `check` | 크기·포맷·장수·ALT·출처·캡션 규칙·메타데이터 잔존·업로드 시간(01:00·04:00·08:00·11:00·14:00·17:00·21:00)·위치태그 없음 |
| 게시 | `insta_auto/api.py` | 인스타 캐러셀 → 인스타 릴스 → 새 승인분의 스레드 전용 이미지와 첫 답글 순서. 중간 실패 시 이미 올라간 것은 다시 올리지 않음 |
| 예약 | `.github/workflows/publish.yml` | 하루 7회 GitHub Actions가 `due` 명령 실행. 빠진 회차는 `publish-retry.yml`이 3시간 안에 다시 실행 |
| 댓글 | `insta_auto/comments.py` | **내 게시물** 댓글에 대한 답글 *초안*만 출력 (자동 게시 안 함) |

---

## 2. 설치 (내 컴퓨터)

```bash
# Python 3.10 이상, ffmpeg 필요
#   맥: brew install ffmpeg python
#   윈도우: winget install ffmpeg  (또는 https://ffmpeg.org 다운로드)
cd insta-auto
python -m venv .venv && source .venv/bin/activate     # 윈도우: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env
```

**한글 폰트**: 구글 폰트에서 *Noto Sans KR*(무료, OFL 라이선스)를 내려받아 `fonts/` 폴더에 넣으세요.
파일명에 `Bold`/`700`이 있는 파일은 제목용, `Regular`/`400`은 본문용으로 자동 선택됩니다.

설치 확인 (실제 계정에 아무것도 안 보냄):
```bash
python -m pytest -q
python -m insta_auto build content/2026-12-03_0930_example
python -m insta_auto check content/2026-12-03_0930_example
python -m insta_auto publish content/2026-12-03_0930_example     # 로컬은 항상 dry-run: 보낼 요청만 출력
```

---

## 3. 게시물 하나 만들기

1. `content/2026-12-03_0930_example` 폴더를 복사해 `content/<날짜>_<시간>_<주제>` 로 이름을 바꿉니다.
2. `src/` 에 사진을 넣습니다. 표지 이미지는 외부 AI 도구로 만든 *파스텔 3D 클레이* 이미지를 `src/cover.png` 로 넣습니다(이 코드는 이미지를 생성하지 않습니다).
3. `post.json` 을 채웁니다.

| 필드 | 설명 |
|---|---|
| `slot` | `"2026-12-10 09:00"` 형식, KST. 01:00·04:00·08:00·11:00·14:00·17:00·21:00 외에는 거부 |
| `approved` | 육안 검수 후 `true`. `false` 면 예약 시간이 돼도 게시 안 함 |
| `ai_generated` | 실사풍 AI 이미지가 들어가면 `true` → API의 AI 표시 파라미터로 전달 (아래 5장 참고) |
| `slides[]` | `type`: `cover` / `photo` / `card`. 표지 외에는 `credit`(출처) 필수, 모든 장에 `alt`(키워드 포함) 필수 |
| `reel` | `enabled`, `seconds_per_slide`, `subtitles`(없으면 소제목을 `01 ·` 번호로 자동 사용) |
| `caption` | `hook`, `summary`, `hashtags`(3~5개), `cta`(선택) |
| `threads` | `title`, `when`, `hashtags`, `body`(선택) |
| `coupang` | `enabled`, `partners_link`(인포크에 등록할 쿠팡 파트너스 링크) |

4. 빌드 → 검사 → **out/ 폴더를 열어 눈으로 확인** → `approved: true`

```bash
python -m insta_auto build content/2026-12-05_2030_겨울간식
python -m insta_auto check content/2026-12-05_2030_겨울간식
```

---

## 4. 계정·토큰 준비 (처음 한 번)

### 4-1. 인스타그램
1. 인스타 앱 → 설정 → 계정 유형 → **프로페셔널 계정(크리에이터 또는 비즈니스)** 로 전환. Graph API는 개인 계정을 지원하지 않습니다.
2. [Meta for Developers](https://developers.facebook.com/) 로그인 → **앱 만들기** → 사용 사례에서 Instagram API 선택.
3. 로그인 방식 선택 (둘 중 하나)
   - **인스타그램 로그인 방식(권장, `IG_LOGIN_TYPE=instagram`)**: 2024년 7월 공개. 페이스북 페이지 연결이 필요 없습니다. 권한 `instagram_business_basic`, `instagram_business_content_publish`. 호스트 `graph.instagram.com`.
   - **페이스북 로그인 방식(`IG_LOGIN_TYPE=facebook`)**: 인스타 계정을 페이스북 페이지에 연결해야 합니다. 권한 `instagram_basic`, `instagram_content_publish`, `instagram_manage_contents`, `pages_read_engagement`. 게시물 삭제에는 `instagram_manage_contents`가 추가로 필요합니다. 호스트 `graph.facebook.com`.
4. 앱 대시보드의 Instagram 설정에서 내 계정을 추가하고 **액세스 토큰 생성** → 장기 토큰(60일)과 IG 사용자 ID를 `.env` 에 입력.
   - 대시보드 버튼 대신 코드로 받고 싶으면: `.env` 에 `IG_APP_ID`, `IG_APP_SECRET`, `IG_REDIRECT_URI` 를 넣고
     `python -m insta_auto auth-url` → 브라우저에서 허용 → 이동한 주소의 `code=` 값을 복사 →
     `python -m insta_auto auth-exchange <code>` (code는 1시간 유효·1회용). 결과는 `.tokens.refreshed` 에 저장됩니다.
   - 본인이 소유·관리하는 계정만 쓰면 공식 문서상 *Standard Access* 대상입니다. 남의 계정까지 쓰는 앱이면 Advanced Access(앱 검수)가 필요합니다.
5. 본인 계정에만 쓰는 경우 앱을 개발 모드로 두고 본인을 테스터/관리자로 등록해 쓸 수 있습니다. 다른 사람 계정에 쓰려면 앱 검수가 필요합니다.

### 4-2. 스레드
1. 같은 Meta 개발자 계정에서 **Threads API** 사용 사례로 앱 생성(또는 추가).
2. 권한 `threads_basic`, `threads_content_publish`. 고급 액세스 승인 전에는 *스레드 테스터로 등록된 계정*에만 게시됩니다.
3. 앱 역할에서 본인 스레드 계정을 테스터로 추가 → 스레드 앱 설정의 *웹사이트 권한 → 초대*에서 수락.
4. 토큰 생성 후 장기 토큰으로 교환 → `THREADS_ACCESS_TOKEN`, `THREADS_USER_ID` 입력.

### 4-3. 이미지 공개 주소 (필수)
인스타 이미지와 스레드 이미지·영상은 **API가 공개 URL에서 파일을 직접 가져가는 방식**이라 파일을 인터넷에 올려둘 곳이 필요합니다.
- 추천: Cloudflare R2 또는 AWS S3 (`MEDIA_HOST=s3`). 코드가 게시 직전에 업로드하고 1시간짜리 서명 URL을 만듭니다. `pip install boto3` 필요.
- 인스타 **릴스 영상은 재개 가능 업로드(rupload.facebook.com)** 로 파일을 직접 보내므로 영상 호스팅은 필요 없습니다.

### 4-4. 토큰 갱신
장기 토큰은 60일 뒤 만료됩니다. 50일쯤에 내 컴퓨터에서 `python -m insta_auto refresh-tokens` 를 실행하면 새 토큰이 `.tokens.refreshed` 파일(저장소 제외, 본인만 읽기 권한)에 저장됩니다. 그 값으로 `.env` 와 GitHub Secrets를 바꾼 뒤 파일을 지우세요. 토큰 값은 화면에 출력하지 않습니다.

---

## 5. 공식 API로 **할 수 없는 것 / 확인이 필요한 것**

| 항목 | 사실 | 대응 |
|---|---|---|
| AI 라벨 | IG 미디어 생성 API 레퍼런스에 `is_ai_generated` 파라미터가 있습니다(자율 공개용). **캐러셀 자식 이미지에는 사용 불가**라 캐러셀 본체와 릴스에만 보냅니다. 이 내용은 페이스북 로그인 방식 레퍼런스에서 확인했고, 인스타 로그인 방식에서 동일하게 동작하는지는 실제 계정으로 1회 확인이 필요합니다. 스레드 API 문서에서는 AI 라벨 항목을 찾지 못했습니다. | 첫 실게시 후 앱에서 라벨이 붙었는지 확인. 안 붙으면 앱에서 수동 |
| ALT 텍스트 | 인스타: 이미지(단일·캐러셀 안 이미지)만 지원, 최대 1000자, 2025-03-24 추가. **릴스는 미지원.** | 스레드 ALT는 공식 문서에서 확인하지 못해 보내지 않음 |
| 9:16 세로 | 인스타 **피드 이미지**는 API상 4:5~1.91:1만 허용 → 9:16은 **릴스**(권장 비율 9:16)나 **스토리**(`media_type=STORIES`)로 올려야 합니다. API로 올리면 웹 업로드 화면의 '1:1 자르기' 단계 자체가 없어 1080×1920 파일 비율 그대로 올라갑니다. | 릴스 자동, 스토리는 `post.json` 에 `"story": {"enabled": true}` |
| 이미지 형식 | 인스타 API 이미지 게시는 **JPEG만**, 8MB 이하, sRGB, 비율 4:5~1.91:1 | 코드가 JPEG·sRGB로 강제 변환 |
| 캐러셀 장수 | 인스타 미디어 레퍼런스는 최대 20장, 게시 가이드 페이지는 10장으로 적혀 있어 문서끼리 다름(10장 이하가 안전), 스레드 2~20장. 릴스는 캐러셀에 넣을 수 없음 | 검사 단계에서 차단 |
| 게시 한도 | 스레드 24시간 250건. 인스타는 컨테이너 생성 24시간 400개 제한이 있고, 게시 한도는 `content_publishing_limit` 로 조회 | 하루 7회(캐러셀 7건·릴스 7건). `limits` 명령으로 확인 |
| 스레드 해시태그 | 공식 문서상 게시물당 **토픽 태그는 1개만** 인정(첫 번째 유효 태그). 본문 속 #태그는 하위호환용 | 첫 해시태그를 `topic_tag` 로 보내고 나머지는 본문에 글자로 남김 |
| 스레드 글자수 | 500자, 이모지는 UTF-8 바이트로 계산 | 검사 단계에서 보수적으로 계산 |
| 위치 태그 | API에 `location_id` 가 있지만 규칙상 사용 안 함 | 코드에서 보내지 않음, `location` 필드 있으면 검사 실패 |
| 음악·스티커·필터 | 게시 API에 해당 파라미터가 없음 | 필요하면 앱에서 수동 |
| 인포크링크 | 공개된 개발자 API 문서를 찾지 못했습니다(2026-12-02 검색 기준) | 코드가 900×900 썸네일(`out/inpock_N.jpg`)과 붙여넣기용 `out/inpock.md` 를 만들어 줌. 등록 클릭만 수동 |
| 쿠팡 파트너스 링크 | 단축 링크는 파트너스 사이트 *링크 생성 → 딥링크*에서 만듭니다. 오픈 API도 있으나 발급 조건을 공식 문서로 확인하지 못했습니다 | `check` 가 `link.coupang.com/a/...` 형식이 아니면 차단(일반 쿠팡 URL은 수수료 추적 안 됨). 컬리·오아시스는 일반 URL |
| 협찬·공구 DM | 인스타 로그인 방식 권한 목록에 `instagram_business_manage_messages`(메시지 송수신)가 있습니다. 대화 조회 엔드포인트의 세부 형식은 공식 문서에서 아직 확인하지 못해, 실제 연결 후 1회 검증이 필요합니다 | `python -m insta_auto dm-deals`: 협찬·공구 단어가 든 DM만 모아 보여줌. **자동 답장 없음**(승인 후 직접 회신) |
| 내 게시물 삭제 | Facebook 로그인 방식과 `instagram_manage_contents` 권한 필요. 게시 원장의 최종 ID와 Meta의 소유자·유형·원문 링크를 대조 | GitHub Actions에서 `delete_media_id`만 입력하면 조회. 삭제하려면 같은 ID, `delete_target`(콘텐츠폴더명/게시유형), 직접 확인한 `delete_permalink`를 함께 입력 |
| 남의 게시물 좋아요/댓글/팔로우 | 인스타그램 이용약관은 허가 없이 자동화된 수단으로 계정 활동·정보 수집을 하는 것을 금지 | **자동화하지 않습니다.** 해시태그 글에 좋아요·공감 댓글은 직접 해 주세요. 내 게시물 댓글 답글 *초안*(`reply`)만 제공 |
| 예약 시각 정확도 | GitHub 문서상 Actions 예약 실행은 부하가 높을 때 지연되거나 빠질 수 있음 | 예약 시각부터 3시간 안에 실행되면 게시. 빠진 회차는 `publish-retry.yml`이 다시 부르지만 그 실행도 GitHub 일정에 기대므로 완전한 보장은 아님. 분 단위 정확도가 필요하면 내 컴퓨터 cron 사용 |

---

## 6. 자동 예약 실행

### 방법 A: GitHub Actions (컴퓨터를 꺼둬도 됨)
1. 이 폴더를 **비공개(private)** GitHub 저장소로 올립니다. (`.gitignore` 가 `.env` 와 원본 사진 `src/` 를 제외합니다)
2. 저장소 → Settings → Secrets and variables → Actions
   - **Secrets**: `IG_USER_ID`, `IG_ACCESS_TOKEN`, `THREADS_USER_ID`, `THREADS_ACCESS_TOKEN`, `S3_BUCKET`, `S3_ENDPOINT_URL`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`
   - **Variables**: `IG_LOGIN_TYPE`(instagram/facebook). 준비가 끝나면 `LIVE_PUBLISH=yes` 추가 (없으면 dry-run만 실행)
3. 로컬에서 `build` → `check` → 검수 → `approved: true` 로 바꾼 뒤 `out/` 폴더까지 커밋·푸시.
4. KST 01:00·04:00·08:00·11:00·14:00·17:00·21:00(실행은 매 회차 17분)에 승인된 게시물이 올라가고, `state/published.json` 에 기록이 커밋됩니다.

### 로컬 실게시 금지
로컬 컴퓨터·cron·브라우저에서는 실제 게시를 실행하지 않습니다. 로컬 명령은 빌드·검사·dry-run 전용이며, 실게시에는 반드시 GitHub Actions 워크플로를 사용합니다.

---

## 7. 명령어 요약

```bash
python -m insta_auto build   content/<폴더>          # 메타데이터 제거 + 렌더링 + 캡션
python -m insta_auto check   content/<폴더>          # 규칙 검사
python -m insta_auto publish content/<폴더>          # 로컬 dry-run 전용
python -m insta_auto due                              # 로컬 dry-run 전용
python -m insta_auto delete-media <미디어ID>           # 로컬 원장 확인
python -m insta_auto delete-media <미디어ID> --check   # 원장과 Meta 대조, GET 전용
# publish/due/delete-media의 --live는 GitHub Actions 환경에서만 허용
python -m insta_auto whoami                          # 토큰 연결 확인 (읽기 전용)
python -m insta_auto limits                          # 24시간 게시 한도 사용량
python -m insta_auto refresh-tokens                  # 장기 토큰 갱신
python -m insta_auto reply "이거 얼마예요?"            # 답글 초안 (게시 안 함)
python -m insta_auto auth-url / auth-exchange <code>  # 인스타 장기 토큰 발급 도우미
python -m insta_auto dm-deals                        # 협찬·공구 DM 모아보기 (읽기 전용)
```

## 8. Claude Code로 이어서 작업하기
이 폴더에서 `claude` 를 실행하고 이렇게 요청하면 됩니다.
- "content 폴더에 '12월 유아 간식' 게시물 만들어줘. 정보는 공식 출처만 쓰고 출처 칸 채워줘"
- "build랑 check 돌리고 out 폴더 결과 보여줘"
- "check 에서 나온 오류 고쳐줘"

## 출처 (2026-12-02 확인)
- 인스타 미디어 생성 API 레퍼런스(이미지·릴스 사양, alt_text, is_ai_generated, 캐러셀 20장, 재개 가능 업로드): https://developers.facebook.com/documentation/instagram-platform/instagram-graph-api/reference/ig-user/media
- 인스타 콘텐츠 게시 가이드 / 게시 한도: https://developers.facebook.com/docs/instagram-platform/content-publishing/ , https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-user/content_publishing_limit
- 인스타 로그인 방식(페이지 불필요, 권한, Standard/Advanced Access, 토큰 60일): https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-instagram-login
- 인스타그램 로그인 방식 발표(2024-07-30): https://developers.facebook.com/blog/post/2024/07/30/instagram-api-with-instagram-login/
- 스레드 게시 API(500자, 캐러셀 2~20장, 토픽 태그 1개, 30초 대기 권장): https://developers.facebook.com/documentation/threads/posts
- 스레드 개요(250건/24시간, 권한): https://developers.facebook.com/documentation/threads/overview
- 인스타그램 이용약관: https://help.instagram.com/581066165581870
- GitHub Actions 예약 실행: https://docs.github.com/actions/using-workflows/events-that-trigger-workflows#schedule

## 2026-12-09 신규 연계 예약

한국 날짜 기준으로 인스타그램 정규 7회에 맞춰 실행한다. 기존 묶음은 소급하지 않는다. handoff의 threads_companion 및 전용 JPEG가 함께 승인된 신규 정규 건만 인스타그램의 두 게시 ID를 확인한 후 같은 실행에서 스레드로 보낸다. threads와 threads_reply 상태를 따로 대조하고 이전 시도나 미확인 상태를 자동 재발행하지 않는다. 계정 연결 확인 작업은 읽기 전용이며 음악·사진·게시물을 생성하거나 게시하지 않는다. 연결에 성공해도 실제 게시 권한과 게시 성공은 게시 ID로 별도 확인해야 한다.

### 릴스 음성

릴스에는 자막과 낮은 볼륨의 연주 배경음악을 사용합니다. 원본 클립의 오디오를 제거하고 녹음·합성음·내레이션 설정을 무시합니다. 음악 생성에 실패하면 무음으로 제작합니다. 인포크는 비공개 정규 작업의 관리자 화면에서 등록한 후 공개 목록을 재검수합니다.
