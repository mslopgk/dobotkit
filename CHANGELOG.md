# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.3.3] - 2026-12-16

### Fixed

- **★ 집게 바닥 하한이 수업을 막고 있었다 — `0.0` → `-50.0`.**
  현장 보고: A2 틱택토가 블록을 못 집었다. 예제는 ``table_z = -47`` 로 내려가야 하는데
  집게 바닥이 0 이라 **모든 이동이 0 으로 잘렸다.** ``h1_1대_집게_카메라자리``(-17) 도
  같이 막혀 있었다. **예제는 정상이었고 바닥값이 틀렸다.**

  원인: 집게 0 은 **M1 리그(매트 위)에서 잰 값 하나**였는데 그것을 모든 집게에
  일반화했다. 같은 공구라도 **리그가 다르면 작업면 높이가 다르다** — A2·H1 리그는
  매트가 없어 -47·-17 이 정상 집는 높이다. 공구별로만 나눈 것이 설계 실수였다.

  -50 이어도 안전은 유지된다: 바닥의 목적은 제스처 조종이 ``move_relative(0,0,-15)``
  를 반복해 -100·-200 까지 파고드는 것을 막는 것이고, -50 에서도 그대로 막힌다.
  M1 은 ``pick_z()`` 기본이 0 이라 음수를 보내지 않아 영향이 없다.

  근본 해결은 **리그마다 선언**하는 것이다(``MagicianLite(z_floor=table_z)``).
  표의 값은 '리그를 모를 때 쓰는 가장 깊은 안전값' 으로 성격이 바뀌었다.


## [0.3.2] - 2026-12-16

### Changed

- **★ E6 바닥 하한을 실측값으로 — `0.0` → `87.0`.**
  국립부산과학관 설치기에서 쟀다(x=300 y=0). z 300 → 200 → 100 → 90 으로 내리며 눈으로
  확인했고, z=90 에서 틈이 3~5mm 남았다. **닿기 전에 멈췄다** — 눌러서 재지 않았다.
  그 설치기에서 **0 은 책상을 87mm 파고드는 값**이라, 측정 전 기본값을 그대로 두면
  바로 사고가 난다. 기본값이 다시 0 으로 돌아가지 않게 테스트로 고정했다.
  Lite 와 값이 완전히 다르다(Lite 는 흡착 −50 / 집게 0) — 로봇이 받침판 위에 있어서다.

### Verified on hardware (2026-12-16)

실물 Magician E6 에서 처음으로 돌렸다. **적대검증 뒤 고친 것이 전부 맞았다.**

- ``MovL(pose={...})`` · ``MovJ(joint={...})`` · ``MovJ(pose={...})`` · ``RelMovLUser``
  모두 보낸 좌표에 정확히 도착했다. 와이어 형식이 옳았다.
- **완료 판정**(``RobotMode==5`` + ``GetCurrentCommandID >= 발급 ID``)이 정확했다.
  모션 직후 0.3초에 이미 모드 7 이었으므로 **상태만 봤다면 움직이기도 전에 "끝났다"**
  고 답했을 것이다. 큐 ID 를 같이 보는 설계가 맞았다.
- **``PositiveKin`` 의 예측과 실제 도착 좌표가 소수점까지 같았다**(관절 0도 →
  x −0.0 / y −150.8 / z 615.2). 관절 이동의 바닥 사전 차단이 실제로 동작한다.
- 공구 자세 ``rx=180 ry=0`` 이 "아래" 가 맞다(육안). ``TOOL_DOWN_RX`` 가정이 옳았다.
- ``PowerOn`` 없이 ``EnableRobot`` 만으로 0.6초 만에 모드 4 → 5.
- **기본 IP 는 기기마다 다르다** — 그 설치기는 ``192.168.1.20`` 으로, 문서가 말하는
  ``192.168.5.x`` 가 아니었다. ``ip`` 를 필수 인자로 둔 판단이 옳았다.
- ``GetErrorID`` 는 문서의 중첩 형식이 아니라 **평평한 목록**이다: ``0,{[1537,1684]}``.
  비상정지가 눌려 있던 것을 그대로 읽어 냈다(1537 E-Stop button pressed).
- 오류 설명은 HTTP 22000 에서 한국어로 받아올 수 있다.

``UNVERIFIED`` 가 7건 → **3건**(집게 핀 · 작업범위 한계 · 작업면 평탄도)으로 줄었다.

### Note

Magician Lite · MagicianGO 는 **달라지는 것이 없다.** E6 는 별도 모듈이고,
0.3.1 의 연결 관용 처리만 ``ArmCommands``(Lite 전용 경로)를 공유하는데 그 반환값은
어느 호출자도 쓰지 않는다. GO 는 ``connect_robot()`` 으로 코드가 아예 다르다.


## [0.3.1] - 2026-12-16

### Fixed

- **이미 열린 장치면 연결을 성공으로 본다 — 학생 코드만 죽던 것.**
  국립부산과학관 현장에서 A2 틱택토가 아예 열리지 않았다::

      DobotLinkError ... 'ConnectDobot': {'code': 6, 'message':
      'An error occurred while attempting to open an already opened device'}

  DobotLink 는 한 로봇을 한 쪽만 쥔다. 로봇 탭이 이미 열어 둔 상태이거나 앞 실행이
  남긴 연결이 있으면 이 오류가 나는데, **장치는 이미 열려 있으므로 그냥 쓰면 된다.**
  BlockPy 의 로봇 탭(``robot_bridge.py`` 의 ``_connect_tolerant``)은 진작 그렇게 하고
  있었고, 그래서 패널은 멀쩡히 움직이는데 학생 코드만 죽었다. 그 관용 처리를
  라이브러리 안으로 옮겨 모든 호출자가 같은 혜택을 받게 한다.

  ``already`` 가 아닌 오류는 그대로 올린다 — 포트가 틀렸거나 DobotLink 가 꺼진 것은
  진짜 알려야 할 고장이다.


## [0.3.0] - 2026-12-10

### Added

- **Magician E6 지원 — `dobotkit.MagicianE6`** (6축, V4 컨트롤러 TCP 소켓 포트 29999).
  Magician Lite 와 **메서드 이름·인자 순서를 똑같이** 맞췄다(`connect` / `home` /
  `move_to` / `move_relative` / `pick_and_place` / `grip` / `suck` / `set_speed` /
  `get_pose` / `clear_alarms` / `wait`). 그래서 수업 코드와 AI 도우미 스킬이 기기가
  바뀌어도 그대로 돌아간다. 테스트가 이 일치를 강제한다.
  - **새 의존성 없음** — 표준 `socket` 으로 직접 말한다. 공식 `TCP-IP-Python-V4`
    래퍼는 쓰지 않는다: 그쪽에 실제 버그가 있다(`SetOutputBool` 이 `GetInputFloat`
    문자열을 보내고, `wait_reply` 의 `finally: return` 이 예외를 삼키며,
    `recv(1024)` 가 긴 응답을 자른다). 우리 쪽은 `;` 종결자까지 모은다.
  - **바닥 하한(z_floor)을 Lite 와 같은 방식으로 적용한다** — 예외를 던지지 않고
    잘라내고, 경고는 한 번만 낸다. 내려가는 `move_relative` 는 현재 높이를 읽어
    `dz` 를 줄인다(제스처 조종이 팔로 책상을 밀지 못하게).
  - **6축 전용**: `move_joints(j1..j6)` — 관절 한계(J1 ±360, J2 ±135, J3 ±154,
    J4 ±160, J5 ±173, J6 ±360)를 **보내기 전에** 막는다. 컨트롤러가 거부하면
    학생에게 이유가 보이지 않기 때문이다.
  - **활성화를 기본으로 켠다** — E6 는 `EnableRobot()` 전에 오류도 없이 그냥 안
    움직인다. 교실에서 가장 손 쓸 수 없는 증상이라 연결 직후 `enable()` 한다.
  - `ip` 는 **필수 인자**다. Dobot 문서에 로봇 자신의 기본 IP 가 없어서 기본값을
    박으면 엉뚱한 곳에 접속한다.
  - 충돌·오류는 `RobotMode` 로 읽어 사람이 읽는 말로 알린다(E6 는 Lite 에 없는
    충돌감지와 비상정지가 있다).

### Fixed (코드 리뷰 뒤 같은 날 수정 — 0.3.0 은 릴리스되지 않았다)

적대적 코드 리뷰에서 초판의 결함 7건이 나왔고, 전부 **공식 소스를 다시 읽어** 고쳤다.

- **★ 와이어 형식이 틀렸다 — 모든 이동이 실기에서 거부될 형식이었다.** V4 는
  ``MovL(pose={x,y,z,rx,ry,rz})`` / ``MovJ(joint={j1..j6})`` 로 **이름 있는 묶음**을
  받는데, 초판은 ``MovL(x,y,z,rx,ry,rz,0)`` 처럼 위치 인자 뒤에 좌표모드 숫자를
  붙여 보냈다. 공식 ``dobot_api.py`` 의 전송 문자열을 직접 읽어 맞췄다.
  (상대이동 ``RelMovLUser`` 는 위치 인자가 맞았다.)
- **완료 판정을 공식 방식으로 바꿨다.** 초판은 0.05초 쉰 뒤 ``RobotMode`` 만 봐서
  **움직이기도 전에 "끝났다"** 고 답할 수 있었다. 지금은 공식 예제
  (``DobotDemo.RunPoint``)처럼 모션 응답의 **큐 ID** 를 받아 두고
  ``GetCurrentCommandID()`` 가 그 ID 에 도달할 때까지 기다린다. 오류·충돌은
  "완료" 가 아니라 ``False`` 다. ``Sync()`` 는 V4 래퍼에 없어 쓰지 않는다.
- **명령마다 잠금을 잡는다.** 공식 래퍼의 ``globalLock`` 규율을 가져왔다. 없으면
  제스처 루프와 카메라 스레드가 **서로의 응답을 받는다.**
- **종결자 뒤에 남은 바이트를 보관한다.** 응답 두 개가 한 TCP 조각으로 합쳐 오면
  초판은 두 번째를 버려서, 그 다음 명령이 남의 응답을 읽었다.
- **``clear_alarms()`` 가 재활성 실패를 성공으로 보고하지 않는다.** 예전에는
  '오류·충돌이 아니면 성공' 이라 비활성으로 남아도 ``True`` 였다 — 호출자가
  풀렸다고 믿고 모션을 보내고 팔은 조용히 안 움직였다.
- **``home()`` 이 손목 자세를 유지한다.** ``home(z=80)`` 한 번에 ``rx``/``ry`` 가
  공구 아래 자세로 조용히 덮어써졌다.
- **NaN·무한 관절값을 막는다.** ``abs(nan) > limit`` 이 False 라 한계 검사를
  그냥 통과해 컨트롤러까지 갔다.
- **``move_relative`` 가 높이를 못 읽으면 내려가지 않는다.** 예외를 던지지 않고
  (수업이 멈추므로) 수평 성분만 보낸다.
- **``set_collision_level()`` 을 추가하고 ``collision_level=`` 생성 인자를 뒀다.**
  공식 프로토콜을 전수 확인한 결과 **작업영역을 제한하는 명령은 존재하지 않는다**
  (``SetSafeArea``·``SetLimitPose`` 같은 것은 없다). 그래서 바닥 하한은 계속
  라이브러리가 막되, 컨트롤러가 직접 하는 보호인 충돌감지를 쓸 수 있게 했다.
- **``move_joints()`` 도 바닥을 보내기 전에 막는다** (같은 날 규격 재조사로
  가능해졌다 — 아래 절 참고). 컨트롤러 순기구학 ``PositiveKin`` 으로 그 관절 자세의
  공구 높이를 미리 계산해, 바닥보다 낮으면 **보내지 않고 예외를 던진다**(각도는
  잘라낼 수 없다). 순기구학을 못 쓰는 컨트롤러면 사후 경고로 물러선다.
  ``home()`` 도 같은 경로를 쓴다.
- **Lite 와 다른 점을 ``LITE_DIFFERENCES`` 로 명문화했다.** "완전히 같다" 는
  과장이 스킬 문서에 있었다. 테스트가 이제 **이름뿐 아니라 위치 인자까지** 비교한다.
- **시간 초과가 영구 어긋남으로 번지지 않게 했다**(버퍼를 보관하게 바꾸면서 생긴
  부작용 -- 자체 점검에서 찾았다). 답을 못 받고 시간이 다 되면 버퍼를 **비운다**:
  안 비우면 늦게 도착한 답이 남아 **다음 명령이 그 답을 자기 것으로 읽는다.**
  반대로 시간이 다 됐는데 **뭔가 와 있으면 그것을 응답으로 쓴다** -- 종결자 없이
  오는 답이 있다(``Not Tcp``). 연결이 끊긴 경우도 버퍼를 비운다.
- 테스트를 56개 → 102개로 늘렸다: V4 와이어 형식, 합쳐진 응답, 실제 스레드 두 개로
  하는 동시성, NaN, 지연 시작, 큐 ID 완료 판정, 자세각 보존.

### 공식 자료 전수 재조사 (2026-12-10, 같은 날)

"남은 자료를 빠짐없이 보라" 는 지시로 1차 규격과 E6 전용 SDK 까지 훑었다. **설계가
바뀐 것이 둘, 확증된 것이 다섯**이다. 근거는 ``SETTLED`` 에 남겨 뒀다.

읽은 것: 공식 규격 **V4.6.6 PDF 전문(167쪽)** — 스캔으로 보였지만 실제로는 텍스트가
있어 추출했다(앞부분만 이미지였다) · 공식 ``dobot_api.py`` 전문 · 공식 예제 5종 ·
**E6 전용 커뮤니티 SDK DobotTCP v1.2.0** · V4 프로토콜 문서(CR 계열) · 중문 README.

**바뀐 것**

- **``PositiveKin``/``InverseKin`` 이 존재한다** — 컨트롤러가 기구학을 계산해 준다.
  그래서 관절 이동의 바닥 검사가 **사후 경고에서 사전 거부로** 올라갔다. 전날
  "관절값으로 공구 높이를 알 수 없다" 고 적은 것은 **틀렸다** — 우리가 링크 상수를
  몰라도 컨트롤러에게 물으면 된다.
- **``SetSafeWallEnable``[1,8] / ``SetWorkZoneEnable``[1,6] 이 존재한다** —
  컨트롤러가 직접 막는 평면·영역이다. 다만 규격이 "needs to be added in the software
  first" 라고 못 박아 **위치는 TCP 로 정할 수 없고**, DobotStudio Pro 에서 미리 그려
  둔 것을 켜고 끄는 것뿐이다. 그래서 라이브러리의 z 하한은 **그대로 필요하다.**
  ``request_control()`` 도 추가했다(V4.6.0 신규, 자동으로는 부르지 않는다 — 제어권을
  가져오는 일은 조용히 할 수 없다).

**확증된 것** (앞선 판단이 맞았다)

- 와이어 형식 ``pose = {...}`` / ``joint = {...}`` — 규격 원문·공식 래퍼·E6 전용
  SDK 세 곳이 일치.
- **``Sync()`` 는 V4 에 없다** — 규격 167쪽 전문에서 'Sync' 는 전부 컨베이어
  (``StartSyncCnv``/``StopSyncCnv``)였다. 쓰지 않은 것이 맞다.
- 완료 판정 ``RobotMode()==5`` + ``GetCurrentCommandID() >= ResultID`` — E6 전용
  SDK 도 똑같이 ``>=`` 를 쓰고, 폴링 0.05초·시간제한 30초까지 같다.
- **``PowerOn`` 은 E6 에서 필요 없다** — E6 전용 SDK 주석: "This seems to do nothing
  for the Magician E6".
- 작업영역을 '정하는' 명령(``SetSafeArea``·``SetLimitPose`` 류)은 **존재하지 않는다.**
- E6 는 세이프스킨이 없고 ``SetToolPower`` 도 지원하지 않는다(규격 명시).
  기기 종류 코드 **150 = Magician E6**.

테스트 102개 → **125개**(순기구학 사전 차단, 안전벽·안전영역 범위, 제어권 요청을
자동으로 보내지 않는지, Sync 전송 금지).

### ⚠️ 실기 미검증

`MagicianE6` 는 **실물 E6 에서 아직 한 줄도 돌려 보지 않았다**(2026-12-10). 문서와
공식 소스만 보고 썼고, 프로토콜 수준(가짜 소켓)으로만 검증했다. 확인이 필요한 항목은
`dobotkit.arm.magiciane6.UNVERIFIED` 에 모아 뒀다 — 좌표계·바닥 하한·공구 자세·집게
핀 번호·`PowerOn` 필요 여부. 그래서 생성할 때 경고를 한 줄 찍는다(`quiet=True` 로 끈다).


## [0.2.7] - 2026-12-09

### Fixed

- **★ 바닥 하한을 공구마다 다르게 — 0.2.6 의 단일 값 0 은 흡착 기기의 집기를 막았다.**
  1호기(흡착컵)에서 실측해 확정했다. 컨트롤러는 흡착컵과 집게를 **둘 다 93.00mm** 로
  계산하지만 실제 길이가 달라서, '명령 z 가 얼마일 때 공구 끝이 책상에 닿는가' 가
  공구마다 다르다:

  | 공구 | 작업면(명령 z) | 근거 |
  |---|---|---|
  | 집게 (type 2) | **0** | M1 픽앤플레이스 실측 2026-11-27 (매트 위) |
  | 흡착 (type 1) | **−50** | 1호기 실측 2026-12-09, x=230 에서 ±1mm |

  → **흡착컵은 컨트롤러가 믿는 93mm 보다 ~50mm 짧다.** 같은 좌표를 쳤을 때 두 기기의
  끝점이 그만큼 어긋난다 — 0.2.5 에서 찾은 링크 상수 차이 1.5mm 와는 차원이 다르고,
  "같은 좌표인데 자리가 다르다" 의 가장 큰 항이다.

  0.2.6 처럼 하한을 0 으로 고정하면 흡착 기기는 작업면보다 **50mm 위**에서 막혀
  **집기가 아예 안 된다.** 안전장치가 수업을 못 하게 만드는 셈이었다.

  - `z_floor` 기본값이 `"auto"` 다. **처음 쓸 때** `GetEndEffectorType` 을 읽어
    `Z_FLOOR_BY_TOOL` 에서 고른다(`auto_connect=False` 로 만들어 두고 나중에 연결하는
    쓰임이 있어서 생성자가 아니라 지연 해석한다). 숫자를 주면 그 값으로 고정,
    `None` 이면 검사하지 않는다.
  - 공구를 못 읽으면 `Z_FLOOR_FALLBACK = 0.0` — **안전한 쪽(높은 쪽)**으로 간다.
    틀렸을 때 집기가 안 되는 것이 팔이 책상을 미는 것보다 낫다. 그때는 한 줄 알린다.
  - 새 상수 `Z_FLOOR_BY_TOOL` · `Z_FLOOR_FALLBACK`. `Z_FLOOR_DEFAULT` 는 하위 호환으로
    남겼다(= `Z_FLOOR_FALLBACK`).

### 확인한 것 (실기, 1호기 DT1524100322 · 흡착)

- 공구 `type=1` 을 읽어 하한 **−50** 을 스스로 골랐다
- **z=−45 를 통과시켰다** — 0.2.6 의 하한 0 이면 막혔을 자리다(이게 핵심)
- z=−70 은 **−50 에서 세웠다**, 경보 0건
- 범위 실측: x 가 클수록 더 깊이 내려간다(x=150 에서 −3 · x=200 에서 −30 ·
  x=230 에서 −55 쯤). 다만 **하한의 모양은 평면 하나가 맞다** — 팔이 닿는 한계는
  곡선이지만 막아야 하는 책상은 수평 평면이다. x 가 작으면 책상에 닿지도 못한다.
- 한계 경보가 **두 가지**다: J3 단독(`34` 작업공간 이탈)과 **J2·J3 연동(`73`)**.
  73 은 팔이 한계에 물린 동안 **해제되지 않고** 경보 때문에 이동도 막혀 교착이 된다.
  빠져나오는 길: `ClearAllAlarmsState` **직후 관절공간으로 안쪽 이동**(실측 확인).

테스트 **294개** 통과(공구별 하한 5건 추가).

## [0.2.6] - 2026-12-08

### Added

- **★ 바닥 하한 `MagicianLite(z_floor=0.0)` (기본 켜짐)** — 현장에서 **가장 걱정하는 고장
  원인**을 막는다: z 를 과하게 내리면 팔이 책상을 밀고 그 반작용으로 **본체가 들린다.**
  - **왜 소프트웨어로 막을 수 있나** — 베이스가 **바로 그 책상에 앉아 있다.** 그래서
    책상면은 로봇 좌표계에서 **고정된 높이**이고 기기마다 달라지지 않는다(저장된 링크
    상수 차이로 1.5mm 급만 흔들린다). 검증된 M1 픽앤플레이스가 **z = 0 에서 집으므로**
    z=0 이 작업면이고, 그 아래는 책상을 누르는 것이다.
  - 컨트롤러에는 이 한계를 넣을 자리가 **없다**: `SetSafeApproachParams` 는 **code 170
    (명령 부재)**, 작업공간 경보 34 는 **관절 한계**일 뿐 책상면을 모른다. 그래서
    라이브러리가 막는 것이 유일한 수단이다.
  - **예외를 던지지 않고 잘라낸다(clamp).** 가장 위험한 쓰임이 제스처 조종인데
    (`move_relative(0, 0, -15)` 를 손짓마다 반복 — M2 텔레오퍼레이션), 거기서 예외를
    던지면 수업이 멈춘다. 잘라내면 팔은 바닥에서 서고 학생은 경고 한 줄을 본다.
    경고는 **처음 한 번만** 낸다(조종은 1초에 여러 번 부르므로 출력창이 덮이지 않게).
  - 막는 지점: `move_to` · `move_relative` · `pick_and_place`(집는·놓는·이동 높이 셋 다)
    · `home(x,y,z,r)`(홈을 바닥 아래로 넣으면 원점복귀마다 책상을 찍는다).
  - **`move_relative` 가 핵심이다.** 내려가는 이동(`dz < 0`)일 때만 지금 높이를 읽어
    `dz` 를 바닥까지로 줄인다. 이미 바닥이고 '내려가기만' 하는 명령이면 아무 것도 보내지
    않는다. 바닥이어도 **수평 성분은 살린다**(제스처로 옆으로는 가야 한다). 올라가는
    이동은 자세를 읽지 않는다 — 제스처 반응이 느려지지 않게.
  - 매트를 깔았으면 그 두께만큼 올려라: `MagicianLite(z_floor=3)`. 책상이 아닌 곳에
    세웠다면 `z_floor=None` 으로 검사를 끌 수 있다(정말 필요할 때만).
  - 모듈 상수 `Z_FLOOR_DEFAULT`.

테스트 **289개** 통과(바닥 하한 9건 추가 — 잘라내기·하한 이상 보존·상대이동 축소·바닥에서
아무 것도 안 보냄·수평 성분 보존·올라갈 때 자세 안 읽음·pick_and_place 세 높이·home·
매트용 상향과 None 끄기).

## [0.2.5] - 2026-12-08

### Fixed

- **★ `apply_frame()` 이 쓰던 직각 홈값은 1호기 전용이었다 — 다른 기기에 쓰면 관절이 직각이 아니다.**
  2호기(DT1524100561)를 붙여 보고 발견했다. `HOMEParams` 는 '관절 구성'이 아니라 **직교 자세**라서
  "모든 관절 0°" 를 홈으로 쓰려면 그 자세의 좌표를 알아야 하는데, **그 좌표가 기기마다 다르다.**
  - 펌웨어가 같아도(둘 다 2.0.8) 컨트롤러에 저장된 **링크 길이가 다르다.** 공구 길이 93.00mm 를
    고정하고 `r = X0 + L1·sin(J2) + L2·cos(J3)` 를 적합한 결과 — 두 기기 모두 **RMS 0.0000mm**
    (19점, 최대잔차 0.0001mm). 이게 컨트롤러의 내부 모델이다:

    | 기기 | X0 | L1 | L2 | 관절 0° 에서 (x, z) |
    |---|---|---|---|---|
    | DT1524100322 | 93.000 | 150.289 | 146.216 | 239.2156, 149.3978 |
    | DT1524100561 | 92.9999 | 150.6574 | 147.7704 | **240.7702, 150.5386** |

  - **L2 가 1.55mm 다르다.** 1호기 식을 2호기 자세에 대면 반경이 **+0.87 ~ +1.40mm** 틀린다.
    공구 길이 X0 은 두 기기 모두 93.000 으로 같다 — 다른 것은 링크 길이뿐이다.
  - 2호기에서 관절공간으로 `[0,0,0,0]` 에 보내 읽은 좌표는 `(240.7702, 0, 150.5386, 0)` 이었고
    적합값(240.7704)과 **0.0002mm** 안에서 일치했다. 1호기 값 239.2156 을 2호기에 써 넣으면
    그 기기의 관절은 직각이 아니다.
  - **이건 0.2.4 의 `apply_frame()` 이 연결할 때마다 저지르던 일이다.** 0.2.4 를 쓰는 설치본은
    1호기가 아닌 모든 기기에서 홈이 1.5mm 어긋난 채로 돌아간다 — 0.2.5 로 올려라.

### Changed

- **공구 종류를 1(흡착)로 강제하지 않는다 — 1·2 는 공구 길이가 같다.** 1호기는 흡착컵,
  2호기는 **집게**였다. 집게가 달린 2호기에서 `type` 을 1↔2 로 왕복시키며 확인:
  `GetHOMEParams.x` 가 **+0.0000** 으로 꿈쩍도 하지 않는다. 그래서 좌표계를 맞추려고 집게
  기기에 "흡착" 이라고 적을 이유가 없다. 이미 1 이나 2 면 **그대로 두고**, 길이가 틀린
  0·3·4·5 일 때만 `DEFAULT_EFFECTOR_TYPE`(=1) 로 고친다. `frame_report()` 도 둘 다 표준으로 본다.
  - 새 상수 `FRAME_EFFECTOR_TYPES = (1, 2)` · `DEFAULT_EFFECTOR_TYPE = 1`.
    `FRAME_EFFECTOR_TYPE` 은 0.2.4 호환으로 남겨 뒀다(= `DEFAULT_EFFECTOR_TYPE`).
  - ⚠️ **이건 컨트롤러가 믿는 공구 길이일 뿐, 실제로 달린 공구의 길이가 아니다.** 흡착컵
    기기와 집게 기기를 컨트롤러는 **둘 다 93.00mm** 로 계산한다. 즉 좌표계를 통일해도
    **물리적인 끝점은 공구가 다른 만큼 어긋난다.** 어떤 공구가 달렸는지 읽을 방법이 없으므로
    소프트웨어로는 알 수 없다 — 자로 재서 수업 좌표에 반영해야 하는 **별도 과제**다.
- **`apply_frame()` 은 더 이상 홈값을 건드리지 않는다.** 공구 종류(`1` = 93.00mm)와 손실 스텝
  임계(8°)만 단언한다 — 둘은 전 기기 공통이고 읽어서 확인할 수 없으니 단언이 맞다.
  여전히 **팔은 움직이지 않는다.** 그래서 `connect()` 가 몰래 팔을 움직이는 일도 없다.
- **`frame_report()`** 는 홈을 '같은지' 가 아니라 **띠 안인지**로 본다
  (`HOME_RIGHT_ANGLE_X_BAND` 235~245 · `HOME_RIGHT_ANGLE_Z_BAND` 145~155).
  기기별 정확한 값은 다르지만 공장 기본값(x=200.0 / z=0.0)은 분명히 띠 밖이라 구분된다.
  반환에 `type_ok` · `home_ok` 가 추가돼 무엇이 틀렸는지 갈라 볼 수 있다.

### Added

- **`MagicianLite.measure_right_angle_home()`** — 관절공간 이동(`MOVJ_ANGLE`)으로 모든 관절을
  0° 로 보내고 **그 자리의 직교 좌표를 읽는다.** 직교 역기구학을 거치지 않으므로 컨트롤러가
  자기 내부 모델로 계산한 값이 그대로 나온다 → 기기별 링크 길이 차이가 자동으로 반영된다.
  **팔이 움직인다.**
- **`MagicianLite.set_right_angle_home()`** — 위 측정값을 `SetHOMEParams` 에 기록하고 되읽어
  확인한다. **기기당 한 번**, 사람이 주변을 비우고 돌리는 작업이다. **팔이 움직인다.**
  2호기에서 확인: 기록 후 다른 자리로 보냈다가 원점복귀하면 관절이 **정확히 `[0,0,0,0]`**
  으로 돌아온다(경보 0건).

### Removed

- 모듈 상수 `HOME_RIGHT_ANGLE` — 기기별로 다른 값을 상수로 둘 수 없다. 두 기기의 측정값은
  `magicianlite.py` 상단 표에 근거와 함께 남겼다.

## [0.2.4] - 2026-12-07

### Added

- **좌표계 기기간 통일 `MagicianLite(normalize_frame=True)` (기본 켜짐)** — "로봇마다 같은 좌표로
  보내도 실제 위치가 다르다" 의 원인을 실기로 확정하고 고친 것. **기계 문제가 아니었다.**
  - Lite 의 직교좌표계 전체가 컨트롤러에 저장된 **공구 길이** 하나에 끌려다니는데,
    `GetEndEffectorParams` 는 **어떤 상태에서든 `{0,0,0}`** 을 돌려줘서 **읽어서 확인할 수 없다.**
    DT1524100322(펌웨어 2.0.8) 고정 자세에서 `GetHOMEParams.x` 실측:
    공구 길이 없음 `107.000` / `SetEndEffectorType(1|2)` `200.000`(**+93.00mm**) /
    `SetEndEffectorType(3|4|5)` `185.540`(**+78.54mm**) / `SetEndEffectorType(0)` 아무것도 안 함 /
    `SetEndEffectorParams(0,0,0)` 한 번으로 93mm 가 사라진다.
  - 전원 재투입 4회로 확인: `EndEffectorParams` 로 생긴 붕괴는 부팅을 넘기지 못하지만
    **`EndEffectorType` 은 비휘발성**이고 부팅 때 그 길이가 다시 적재된다. 그래서 흡착으로 저장된
    기기와 레이저로 저장된 기기는 **영구히 14.46mm** 어긋나고, 세션 중 다른 소프트웨어가
    `SetEndEffectorParams` 를 불렀으면 **93mm** 어긋난다. 반복정밀도 ±0.2mm 의 **72~465배**다.
  - 같은 `move_to(200, 0, 80)` 의 실제 관절각: 공구 길이 93mm 에서 J2 −8.034 / J3 27.541,
    붕괴(0) 에서 J2 −2.841 / J3 28.160 — 팔이 전혀 다른 자세로 간다.
  - 읽어서 비교할 수 없으므로 `connect()` 가 **단언**한다. **팔은 움직이지 않는다.**
- **`MagicianLite.apply_frame()`** — 공구 종류(`1` = 93.00mm) · 홈값 · 손실 스텝 임계(8°) 를
  덮어쓴다. 홈값은 되읽어 검증하고 틀리면 `RuntimeWarning`.
- **`MagicianLite.frame_report()`** — 현재 좌표계 상태와 사람이 읽을 판정. 단서는 `GetHOMEParams.x`
  뿐이다(공구 길이가 직교 변환에 들어가므로 저장된 홈 자세를 읽으면 공구 길이가 드러난다).
- 모듈 상수 `FRAME_EFFECTOR_TYPE` · `HOME_RIGHT_ANGLE` · `LOST_STEP_DEGREES`
  (`dobotkit.arm.magicianlite`). **⚠️ `HOME_RIGHT_ANGLE` 은 0.2.5 에서 제거됐다 — 아래 홈값
  항목과 함께 1호기 전용 값이었다. 0.2.5 의 Fixed 를 읽어라.**
- **홈 = 모든 축 직각.** `HOMEParams` 는 관절 구성이 아니라 **직교 자세**라서, 직각 자세의 좌표를
  홈값 자체로 써넣을 수 있다. 공구 길이 93.00mm 에서 관절공간으로 `[0,0,0,0]` 에 보내 실측한
  `(239.2156, 0, 149.3978, 0)` 을 쓴다. **⚠️ 이 값은 그 기기(DT1524100322) 전용이다 —
  0.2.5 에서 정정했다.** 다른 자리에서 `SetHOMECmd` 를 걸면 관절이 **정확히
  `[0,0,0,0]`** 으로 돌아오는 것을 확인했다(경보 없음). 저장된 공구 길이가 다르면 같은 수치가
  다른 물리 자세를 뜻하므로 공구 종류와 **반드시 함께** 단언한다.
- 손실 스텝 임계를 8°(최민감) 로 고정한다. **getter 가 아예 없다**(`GetLostStepValue` → code 170).
  공식 가이드 범위 8~15°이고 **임계 미만의 손실은 보고되지 않는다** — 8°는 전완에서 약 21mm,
  J1 반경 250mm 에서 약 35mm.
- **`dobotkit.go.WaypointNav`** — 매트 절대좌표 주행. `PreciseMover` 위에 올려 `set_start` 로
  출발 위치·방향을 선언하고 `go_to(x_cm, y_cm)` 로 그 점까지 회전+직진한다. `pose_cm` · `face` 도
  함께. 이동·회전마다 거리/각도와 속도에서 제한시간을 계산해 센서 피드백이 끊겨도 매달리지 않는다.

### Notes

- 운동학 상수를 공구 길이 고정 상태에서 재적합했다:
  `r = 93.000 + 150.289·sin(J2) + 146.216·cos(J3)` (6자세, RMS **0.0000mm**).
  반경 상수 전체가 곧 공구 길이이고 베이스 오프셋은 0 이다. 이전에 "실측"으로 적어 둔
  L1=151.4 / L2=146.6 은 공구 길이를 고정하지 않고 적합해 93mm 가 반경 항으로 흘러든 **오염된
  값**이었다 — 링크 길이 제조 공차는 기기 간 좌표 불일치의 원인이 아니다.
- J4(R축) 는 팔의 관절이 아니다. 공식 가이드: 좌표 원점은 후완·전완·베이스 **세 모터의 중심**이고
  "R축은 서보가 달린 엔드이펙터를 장착했을 때만 존재한다". 영점이 **기기별이 아니라 교구별**이므로
  교구를 로봇끼리 바꿔 끼우면 기준점이 교구를 따라 옮겨간다. 보정 경로는 없다.
- 공식 가이드가 명시하는 현장 복구 절차: 좌표가 틀어지면 **전완 Unlock 버튼**을 눌러 인코더 값을
  복원한다. 같은 절에 "호밍은 정확도를 보정하지 않는다" 고 못 박혀 있다.

## [0.2.3] - 2026-11-27

### Added

- **경보(알람) 읽기·해제** — `MagicianLite.alarms()` / `clear_alarms()` / `check_alarms()`,
  코드표 모듈 `dobotkit.arm.alarms`(`Alarm`, `decode_alarms`, `ALARM_TABLE`).
  - 코드표·한국어 문구·대처 분류(`clear`/`move`/`restart`)는 DobotLab 내부 알람 표에서 옮김.
    비트 n = 코드 n. 그동안 "byte12=0x08" 로 보던 해제 안 되는 경보는 **99 = 과열**(재시작 필요)이었다.
  - `clear_alarms()` = `ClearAllAlarmsState` → 되읽어 확인. 남으면 `False` + 대처가 적힌 `RuntimeWarning`.
    **큐는 건드리지 않는다**(`QueuedCmdClear` 는 장치 전역이라 다른 프로그램의 남은 동작까지 지움).
    실측: 큐를 안 비워도 해제 뒤 이동 정상, 경보 34 상태에서도 큐 명령은 실행됨. 필요하면 `clear_queue=True`.
  - `connect()` 가 이미 걸린 경보를 `RuntimeWarning` 으로 알려 준다.
  - 실기 검증(2026-11-24, COM12): 경보 34 발생 → `clear_alarms()` True → 이동 정상 재개.
- **경보 자동 해제 `MagicianLite(auto_clear_alarms=True)` (기본 켜짐)** — 사용자 요구 "경보 뜨면 수시로 해제".
  connect 시, 모션 명령(home/move_to/move_relative/pick_and_place) 직전, `wait=True` 이동 직후에 경보를 확인해
  풀 수 있으면 해제하고 stderr 에 `[dobotkit] 경보를 자동 해제했습니다: ...` 를 남긴다. 과열 등 재시작 경보는
  해제를 반복하지 않고 한 번만 알린다. 점검 실패는 모션을 막지 않는다. 실기 검증: 경보 34 → 자동 해제 → 다음 이동 정상.
- `ArmCommands.clear_all_alarms_state()`.

### Changed

- **모든 동작이 기본으로 기다린다** — `move_to`/`move_relative`/`suck`/`grip`(+ 새 `servo`) 의 `wait` 기본값
  `False` → `True`. 블록 코드는 wait 인자를 못 넣으므로(robotSpecs.json), 예전엔 전부 큐에만 들어가
  "잡기 전에 들어 올림", "팔 도착 전에 카메라 촬영", "프로그램 끝에 남은 동작 잘림"이 났다.
  이제 블록 순서 = 실행 순서. 연속 경로가 필요하면 `wait=False`.
  - 흡착·집게는 동작 후 `settle=0.5`초 머문다(공기 압력). 큐 안 `SetWAITCmd` 가 아니라 큐가 빈 뒤 sleep —
    큐 인덱스는 명령 *시작* 시 올라가서 SetWAITCmd 로는 0.5s 설정이 0.32s 에 풀렸다(실측).
  - `set_speed`/`disconnect` 는 계속 즉시(정지 버튼).
  - 실기(COM12): move_to/move_relative 반환 직후 pose = 목표, grip/suck 반환 직후 상태 되읽기 일치, 각 ≈0.5s.
- **`set_speed()` 의미 변경 — 이제 `set_speed(percent, acceleration=None)`, 1~100%.**
  실측(2026-11-24) Lite 속도 = 절대값(PTPCoordinate/Joint) × PTPCommon 비율% × ArmSpeedRatio(type 1)%.
  예전엔 인자 하나를 비율(%)과 절대값(mm/s) 양쪽에 넣어 `set_speed(50,50)` ≈ 25mm/s 였다(숫자가 제곱으로 먹음).
  이제 절대값=공장값(xyz 300mm/s), ArmSpeedRatio=100 으로 고정하고 비율만 바꾼다 → 50% ≈ 150mm/s.
  범위 밖이면 `DobotValueError`.
- **연결 시 속도를 맞춘다 — `MagicianLite(speed=50)` 기본.** 컨트롤러가 앞 프로그램(DobotLab·Robot 탭)이
  남긴 속도를 기억해 같은 코드가 PC/순서마다 다른 속도로 돌던 문제. `speed=None` 이면 그대로 둔다.

### Added

- `MagicianLite.get_speed()` → `{percent, acceleration, arm_ratio, xyz_mm_s}` (실효 비율 = PTPCommon × ArmSpeedRatio).
- `ArmCommands.set_ptp_joint_params / set_arm_speed_ratio / get_ptp_common_params / get_ptp_coordinate_params / get_arm_speed_ratio`.

### Fixed

- **`wait=True` 이동이 약 5초 만에 끊기고 팔이 그 자리에 서던 문제.** `isWaitForFinish` 에
  `timeout`(ms) 을 안 주면 DobotLink 가 약 5초 뒤 `action timeout`(code 160) 을 내고 팔·큐를 멈춘다
  (2026-11-24 실측 — DobotLab 은 timeout 을 붙여 보낸다). 속도가 낮거나 이동이 길면
  (25mm/s 면 ≈125mm 이상) 터졌다. 이제 `SetPTPCmd`/`SetHOMECmd` 에 `timeout=120000` 을 보내고
  소켓 대기도 125초로 늘렸다. 실기: 30mm/s 로 220mm 이동 6.3초 완주.
- `port="auto"` 가 Bluetooth 직렬 링크(COM10)를 팔로 골라 연결에 실패하던 문제 —
  이름으로 못 가리면 Bluetooth 포트는 건너뛴다.

## [0.2.2] - 2026-11-05

### Fixed

- **`home()` 이 홈 설정을 매번 덮어쓰던 문제.** x/y/z/r 기본값이 `200, 0, 0, 0` 이라
  `home()` 을 부를 때마다 `SetHOMEParams` 로 홈을 그 좌표로 다시 썼다. 그래서 선생님이
  코디니에서 초기 위치를 따로 지정해도 **수업 중 첫 `home()` 한 번에 풀렸다**
  (현장 메모 2026-11-01: "초기 위치를 특정 좌표로 재지정하려 했으나 설정이 유지되지 않고 풀림.
  두봇 키트가 시작 시 공장 초기 위치를 강제 호출하는 것으로 추정").

  - 좌표를 **하나도 주지 않으면** 홈 설정을 건드리지 않고 원점복귀만 한다 →
    컨트롤러에 저장된(선생님이 지정한) 홈이 그대로 유지된다.
  - 좌표를 주면 그때만 홈을 바꾼다. 값은 컨트롤러에 남아 다음 `home()` 부터 적용된다.

### Added

- **`MagicianLite.set_home(x=None, y=None, z=None, r=None)`** — 원점복귀가 찾아갈 홈
  좌표를 바꾼다. 주지 않은 축은 **지금 자리 값**으로 채운다(0 으로 덮이지 않게).
  공장 기본값으로 되돌리려면 `set_home(200, 0, 0, 0)`.

## [0.2.1] - 2026-11-01

### Fixed

- **큐에 넣은 동작이 잘려 나가는 문제 — "집게가 작동 안 함" 의 정체.**
  `move_to` / `suck` / `grip` 은 모두 명령을 모션 큐에 넣고 **즉시 반환**한다
  (`home` 만 예외로 기다렸다). 그래서

  ```python
  팔.grip(True)
  팔.grip(False)
  팔.pump_off()
  ```

  같은 코드는 세 명령이 큐에 들어간 채 스크립트가 끝나고, 뒷정리(`__exit__` →
  `queue_stop()`, `disconnect()` → `pump_off(queued=False)`)가 아직 실행되지 않은
  동작을 **잘라 먹었다**. 집게가 아예 움직이지 않는 것처럼 보였다.
  0.2.0 의 `pump_off()` 문서가 "큐에 올라가 pending suck/grip 뒤에 실행된다"고
  적어 둔 것과 실제 동작이 어긋나 있었다.

  - `MagicianLite.pump_off(*, wait=True)` — 기본값이 **큐가 빌 때까지 기다린 뒤**
    펌프를 끈다. 수업 코드는 모두 `pump_off()` 로 끝나므로, 학생 코드를 한 글자도
    고치지 않고 이 부류의 버그가 사라진다. 비상정지처럼 즉시 멈춰야 하는 경로는
    `pump_off(wait=False)`.
  - `MagicianLite.wait(timeout=30.0)` / `ArmCommands.wait_until_idle()` — 큐에 넣은
    동작이 실제로 실행될 때까지 기다린다(타임아웃이 있어 영원히 매달리지 않는다).
  - `suck(on, *, wait=False)` · `grip(on, *, wait=False)` — 필요할 때 명시적으로 기다릴 수 있다.
  - `__exit__` 은 **정상 종료일 때만** 큐를 비운 뒤 멈춘다. 예외로 빠져나갈 때는
    기다리지 않고 즉시 멈춘다(그게 안전하다).

- **`port="auto"` 가 아무 포트나 집던 문제.** `search()` 결과의 `ports[0]` 을 그냥
  썼다. 교실 PC 에는 팔 외에 Magic Box · Magician Go 같은 장치가 함께 꽂혀 있어서
  첫 번째가 팔이 아니면 엉뚱한 포트로 연결을 시도했다. 이제 장치 이름으로
  Magician(Lite) 을 먼저 고르고, 가릴 수 없을 때만 예전처럼 첫 번째를 쓴다.

### Internal

- `_Base._call()` 이 응답의 `queuedCmdIndex` 를 한곳에서 추적한다(`_last_queued`).
  `wait_until_idle()` 이 `GetQueuedCmdCurrentIndex` 와 비교하는 기준값이다.

## [0.2.0] - 2026-07-24

### Added

- **`pump_off()` on the arm** — `MagicianLite.pump_off()` (and
  `effector.pump_off()`). Cuts power to the shared air pump (`enable=False` on
  both the suction cup and the gripper) so it stops running and goes quiet.
  `suck(False)` / `grip(False)` only flip the valve to *release* and leave the
  pump running (so a re-grab is instant); `pump_off()` powers it down. It runs
  on the motion queue, so it sequences after any pending `suck`/`grip`.
  `disconnect()` / `with`-block teardown now calls it automatically
  (immediately, bypassing the queue), so the pump never keeps running after a
  program ends.

### Changed (BREAKING)

- **The arm is rewritten on DobotLink; the serial stack is gone.**
  `dobotkit.Magician` (`pyserial`-based) is replaced by
  `dobotkit.arm.magicianlite.MagicianLite` (exported as `dobotkit.MagicianLite`),
  which speaks the arm's `Magician.*` RPC surface through the same DobotLink
  JSON-RPC bridge (`ws://localhost:9090`) already used by the GO. **DobotLink.exe
  is now required to drive the arm** — there is no more direct serial
  connection. `pyserial` is dropped from `dependencies`; `websockets` is now
  the library's only runtime dependency.

  The old serial-only surface is gone entirely: `arm.lowlevel` / `LowLevelArm`,
  `arm/protocol.py`, `arm/ids.py`, `arm/structures/`, `arm/transport.py`,
  `arm/queue.py`, and `arm/alarms.py` no longer exist, and neither does the
  `check_alarms=` motion-call argument. The now-dead serial test
  infrastructure (`tests/conftest.py`'s `oracle` fixture/`_load_oracle` helper
  and the `FakeSerial` double, plus the tests that exercised them) is removed.

  `MagicianLite`'s high-level surface keeps the same shape as before:
  `connect`/`disconnect`, context-manager teardown, `home`, `move_to`,
  `move_relative`, `pick_and_place`, `set_speed`, `get_pose`, `suck`, `grip`,
  and the `effector` / `sensors` / `io` device groups (see `groups.py`).

- **MagicBox-routed peripheral calls degrade gracefully when the MagicBox is
  absent.** `sensors.adc/di/color/infrared/distance/temp/light/rgb` and
  `io.get_di`/`io.get_adc` catch a missing MagicBox (or its attached sensor)
  answering with `DobotTimeoutError` / `DobotProtocolError`, emit a
  `RuntimeWarning`, and return `None` instead of crashing teaching code.
  Arm-native calls (motion, `effector.suck`/`grip`/`servo`,
  `io.set_do`/`set_pwm`/`set_multiplexing`) and a genuine
  `DobotConnectionError` are **not** swallowed.

- **The Magician GO stack is trimmed to a clean core and now reads its MagicBox
  peripherals.** `MagicianGO` keeps continuous drive (`move`/`forward`/
  `backward`/`strafe`/`spin`/`stop`/`drive_for`/`emergency_stop`),
  `clearance_ok`, native sensors (`ultrasonic`/`ultrasonic_raw`/`odometer`/
  `set_odometer`/`battery`/`imu_angle`), `rgb`/`buzzer`, alarms/state
  (`get_alarm_info`/`clean_alarm_info`/`stall_protection`/`off_ground`), and
  `magic_box_mode`/`magic_box_num`. **New:** `go.sensors`
  (`GoSensorGroup`) and `go.io` (`GoIOGroup`) read the GO's MagicBox on the
  DobotLink `MagicBox.*` namespace over the *same* `MagicianGO` connection —
  ADC/DI/DO/PWM address an **EIO pin (1..26)**, color/infrared/Seeed address a
  **Grove connector (1..6)** — and every `go.sensors` read degrades to `None` +
  a `RuntimeWarning` when the MagicBox/sensor is absent (hardware-verified
  2026-07-16: the teaching-kit potentiometer on Grove connector 4 reads on EIO
  pin 22 via `go.sensors.adc(22)`).

  Removed (BREAKING): all firmware closed-loop / queued motion
  (`rotate`/`move_dist`/`arc_rad`/`arc_cent`/`coord_closed_loop`/
  `increment_closed_loop` and their `unsafe_` variants, `unsafe_move_pos`,
  `move_speed_time`, `set_origin_point`, `move_direct`, `set_running_mode`);
  line-tracing (`auto_trace`/`trace_speed`/`trace_pid`/`trace_angle`/
  `line_error`/`firmware_trace_angle`/`set_trace_line_info`); cameras
  (`car_camera_*`/`arm_camera_*`/`camera_calibration_data`); firmware
  command-queue internals; MagicBox stop-point RPCs; device-management RPCs
  (`product_name`, fw versions, `device_id`, name/SN, `device_time`,
  `device_reboot`, `heartbeat`); `set_running_state`; `set_light_prompt`;
  `imu_speed`; `get_move_speed`; `get_running_mode`. The `WaypointNav`
  navigation class is removed — `PreciseMover` (continuous move + odometer/IMU
  feedback) remains for precise motion. `MagicianGO.__exit__` teardown is
  simplified to `emergency_stop` + a confirming `stop` (+ socket close when it
  owns the client). Examples `go_line_trace.py`/`go_waypoint_nav.py` are
  removed; `go_magicbox_sensor.py` is added.

### Fixed

- **The suction cup and gripper now actually actuate.** The DobotLink parameter
  for pump power is `enable` (bool), not the Dobot SDK's `enableCtrl` — DobotLink
  silently ignores the unknown key (the RPC returns success but the pump never
  powers), so `suck`/`grip` did nothing on hardware. `set_suction_cup` /
  `set_gripper` now send `enable`, so `arm.suck(True)` / `arm.grip(True)` grip as
  expected (the `on` state key was already correct). Verified live via the
  `GetEndEffectorSuctionCup` / `GetEndEffectorGripper` readback
  (`enable=True, on=True → {isEnabled: True, isOn: True}`). The FakeClient unit
  tests only asserted the *sent* params, so they could not catch a key that
  DobotLink does not accept.
- **`home()` always queues `SetHOMEParams`/`SetHOMECmd`.** Previously
  `queued=wait` meant `wait=False` sent them unqueued, which could desync the
  on-device queue index; `wait` now only controls whether `home()` blocks
  until the queue catches up, matching `move_to`'s always-queued behavior.
- **Motion blocks on DobotLink's `isWaitForFinish`, not client-side polling.**
  `move_to` / `move_relative` / `home` / `pick_and_place` with `wait=True` send
  `isWaitForFinish=true` (with a generous per-call timeout) so DobotLink blocks
  until the move physically completes — matching DobotLab. This replaced an
  unreliable queued-command-index poll that returned before the move finished,
  which let moves overlap and made DobotLink report `action timeout` (verified
  on hardware). `pick_and_place` now runs its eight steps sequentially this way.
- **Context-manager teardown (`__exit__`) no longer lets a `disconnect()`
  failure escape.** Both `queue_stop()` and `disconnect()` are now
  independently best-effort during teardown, so neither can mask the `with`
  body's original exception.
- **`DobotTimeoutError` messages are device-neutral.** They used to say "GO
  power/wireless link may be down" even when raised for the arm; the shared
  `DobotLinkClient` now says the device may be unresponsive or DobotLink lost
  the link.

### Known limitations

- **A controller alarm silently blocks arm motion.** If the Magician Lite
  controller has an active alarm (`GetAlarmsState` non-zero — observed as a
  recurring `byte12` fault on the test unit), DobotLink accepts motion commands
  (returns success) but the arm does not move; sensors / IO / effector still
  work. The alarm is **not reliably clearable in software** (issuing
  `ClearAllAlarmsState` was observed to *trigger* it on the test unit), so the
  library does not call it automatically. **Power-cycle the arm to clear it.**
  Motion is reliable once the controller is alarm-free and targets stay within
  the workspace (a target that drives a joint near its travel limit can fault).

- **A GO left powered on for a long time drops its wireless link.**
  `ConnectDobot` then returns a *false success* (`{firmwareName: "Dobot",
  firmwareVersion: "", productName: ""}` — the empty version/name is the tell)
  and every subsequent read times out. `MagicianGO.open`/`connect`'s built-in
  battery read-back surfaces this immediately. **Power-cycle the car to
  recover.**

## [0.1.1] - 2026-07-19

### Removed

- **`MagicianGO.running_state()` (`GetRunningState`).** The GO firmware never
  answers this call — a reproducible ~10 s `DobotTimeoutError` on the test unit
  — while every neighbouring read (`battery`, `ultrasonic`, `imu_angle`,
  `odometer`, `off_ground`, `stall_protection`, `magic_box_mode`/`num`,
  `get_alarm_info`) works. A method that only ever hangs has no place in the
  clean core, so it was dropped (hardware-verified 2026-07-19). Use
  `get_alarm_info()` / `stall_protection()` / `off_ground()` for GO status.

## [0.1.0] - 2026-06-30

Initial release of `dobotkit` — a complete, pure-Python control library for the
Dobot Magician Lite robotic arm (serial) and the Dobot Magician GO mobile robot
(DobotLink WebSocket). No DLLs, no native binaries: `pip install` and run on
Windows, macOS, or Linux.

### Added

- **Full arm SDK coverage** — all **203/203** official Dobot arm SDK functions
  are mapped 1:1 to a `LowLevelArm` method, proven by
  `tests/arm/test_coverage.py`. The arm speaks the Dobot serial framing
  (`[0xAA 0xAA][len][id][ctrl][params][checksum]`) directly over `pyserial`;
  there is no dependency on `DobotDll`, `DobotRPC`, or any native code.
- **High-level `Magician` API** — ergonomic arm control: `connect`/`disconnect`
  and context-manager teardown, `home`, `move_to`, `move_relative`,
  `pick_and_place`, `set_speed`, pose access, and `.io` / `.sensors` /
  `.effector` / `.lowlevel` groups. Includes pydobot-compatible aliases
  (`suck`, `grip`, `speed`, `wait`, `pose`, `get_eio`, `set_eio`, `move_to`) so
  existing pydobot scripts port with minimal changes. Optional alarm guards on
  motion raise `DobotAlarmError`.
- **Full Magician GO support** — the complete DobotLink `MagicianGO.*` surface
  via a JSON-RPC `DobotLinkClient` over `websockets`, wrapped by a high-level
  `MagicianGO` API: continuous drive (forward/backward/strafe/spin/move),
  closed-loop commands, ultrasonic / IMU / odometer sensors, RGB LEDs, buzzer,
  line-tracing, and camera object/tag detection.
- **GO sensor-feedback navigation** — `PreciseMover` and `WaypointNav` provide
  closed-loop motion built on odometer/IMU feedback with absolute wall-clock
  timeouts and pre-move clearance checks, as a safer alternative to the
  hang-prone built-in closed-loop commands.
- **Golden-oracle struct verification** — every wire structure's packed
  byte-layout is byte-compared against the official `DobotDllType` ctypes
  structs (loaded offline in tests only, never at runtime), guaranteeing the
  little-endian packed encodings match the vendor SDK exactly.
- **Shared foundation** — a `DobotError` exception hierarchy, an `enums` module
  (`PTPMode`, `JOGMode`, `ContinuousPathMode`, `GPIOType`, `EndEffectorType`,
  `ColorPort`, `LEDChannel`), full type hints, and a shipped `py.typed` marker.
- **Lazy device imports** — `import dobotkit` pulls in neither `pyserial` nor
  `websockets`; each device's dependencies load only when that device class is
  first accessed.
- Runnable `examples/` for both devices: arm (pick-and-place, sensors, full API
  tour) and GO (`go_teleop`, `go_waypoint_nav`, `go_line_trace`), plus
  `README.md` and `docs/api/` reference (`arm.md`, `go.md`).

### Known limitations / caveats

- **A few protocol command IDs remain unverified.** 14 remain tagged
  `# unverified`: DLL-name-only calls with no public wire ID
  (motor-mode, speed-ratio, restart-magic-box, fw-ready) and the MagicBox/Seeed
  Grove sensor extensions. Confirm these on hardware or against MagicBox-specific
  docs before relying on them. (Struct **byte-layouts** are independently
  verified offline against `DobotDllType` by the golden-oracle tests — this
  caveat applies to *command-ID values*, not to packing.)
- **GO built-in closed-loop commands can hang.** The device-side closed-loop
  commands (`rotate`, `move_dist`, `arc_*`, `*_closed_loop`) may block
  indefinitely; prefer `PreciseMover` / `WaypointNav`, which close the loop in
  software with timeouts.
- **GO closed-loop turn direction (yaw sign) needs on-hardware confirmation.**

[0.2.0]: https://example.com/dobotkit/compare/v0.1.1...v0.2.0
[0.1.1]: https://example.com/dobotkit/compare/v0.1.0...v0.1.1
[0.1.0]: https://example.com/dobotkit/releases/tag/v0.1.0
