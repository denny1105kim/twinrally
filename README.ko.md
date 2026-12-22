<p align="center">
  <img src="docs/banner.svg" alt="Twinrally" width="100%">
</p>

<p align="center">
  <a href="https://github.com/denny1105kim/denny1105kim-Twinrally/actions/workflows/ci.yml"><img src="https://github.com/denny1105kim/denny1105kim-Twinrally/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/python-3.11%2B-3776ab" alt="Python 3.11+">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-2ea44f" alt="MIT license"></a>
</p>

<p align="center"><a href="README.md">English</a> · 한국어</p>

Twinrally는 AI 코딩 에이전트 둘을 짝으로 묶어 저장소에서 일하게 합니다. 하나가 만들면 다른 하나가 점검하고, 테스트가 통과하고 점검
담당이 승인할 때까지 일을 주고받습니다. Claude Code, Codex CLI, Gemini CLI를 비롯한 명령줄 에이전트를 쓸 수 있습니다.

```console
$ twinrally create "add() returns the wrong sum" --owner builder --check unit
created tr-nzmfz

$ twinrally run --once
start  tr-nzmfz  builder (claude)  add() returns the wrong sum
ready  tr-nzmfz  Fixed add() in calc.py to return a + b ... approved by inspector (claude)
landed tr-nzmfz  merged; check unit passed in 0.1 s on the merged result
```

## 기능

- **실행 담당과 점검 담당.** 다른 에이전트나 사람이 승인해야 합쳐집니다. 반려하면 이유와 함께 돌아갑니다.
- **테스트는 도구가 직접 실행.** 검수 전에 한 번, 합친 뒤에 한 번 더 돌립니다.
- **동시 작업.** 일감마다 별도의 git 작업 폴더를 쓰고, 하나씩 순서대로 합칩니다.
- **에이전트끼리 질문.** 다른 담당에게 묻고, 답이 오면 이어서 합니다.
- **계정 전환.** 에이전트가 돌아가는 중에도 계정을 바꿀 수 있고, 하던 일은 다음 에이전트가 이어받습니다.
- **규칙 설정.** 기본 규칙 10개를 조정하거나 끌 수 있고, 직접 만든 스크립트를 규칙으로 추가할 수 있습니다.
- **정기 점검.** 연속 두 번 실패하면 일감을 하나만 등록합니다.
- **알림.** tmux, 웹훅, 파일, 원하는 명령으로 보냅니다.

## 설치

Python 3.11 이상, git, 설치와 로그인을 마친 에이전트가 하나 이상 필요합니다. Linux와 macOS를 지원합니다.

```bash
pip install git+https://github.com/denny1105kim/denny1105kim-Twinrally
```

## 시작하기

```bash
cd 내-저장소
twinrally init --crew pair       # 나, 실행 담당, 점검 담당
```

`twinrally.toml`의 `[checks.unit]`에 테스트 명령을 적은 뒤:

```bash
git add -A && git commit -m "Add Twinrally"
twinrally doctor                 # 설정 확인

export TWINRALLY_ROLE=lead
twinrally create "이름에 공백이 있으면 로그인이 안 됨" --owner builder --check unit
twinrally run --once             # 시작할 일이 없을 때까지 실행
twinrally board                  # 누가 무엇을 하는지
```

`--once`를 빼면 계속 실행됩니다. 알림과 정기 점검은 `twinrally tick --every 60`을 함께 띄워 두면 됩니다.

> [!NOTE]
> 에이전트는 비용이 들고 파일을 바꿉니다. 일감 하나 또는 `twinrally run --dry-run`으로 먼저 시험해 보세요. 끝난 일은 내 컴퓨터의
> 기준 브랜치에만 합쳐지고, 원격 저장소로는 올라가지 않습니다.

## 작동 방식

```mermaid
sequenceDiagram
    actor 나
    participant T as Twinrally
    participant B as 실행 담당
    participant I as 점검 담당
    나->>T: 일감 등록
    T->>B: 전용 작업 폴더에서 시작
    B-->>I: 질문 (필요할 때)
    I-->>B: 답변
    B->>T: 완료
    T->>T: 테스트 실행
    T->>I: 일감과 변경 내용 검수
    I-->>B: 이유와 함께 반려
    B->>T: 수정 완료
    T->>I: 다시 검수
    I->>T: 승인
    T->>T: 합친 뒤 테스트 재실행
    T->>나: 완료
```

자세한 내용은 [docs/how-it-works.md](docs/how-it-works.md)에 있습니다.

## 설정

모든 설정은 `twinrally.toml`에 있습니다.

**역할.** 모델은 자유롭게 섞을 수 있습니다. `provider`가 없는 역할은 사람입니다.

```toml
[roles.builder]
provider = "claude"
wip = 2                      # 동시에 맡는 일감 수
inspector = "inspector"
paths = ["src/**"]           # 이 역할이 바꿀 수 있는 파일

[roles.inspector]
provider = "codex"
```

**계정.** 역할마다 계정을 지정하고, 사용 한도가 찼을 때 대신할 에이전트를 정할 수 있습니다.

```toml
[accounts.work]
provider = "claude"
home = "~/.claude-work"

[roles.builder]
provider = "claude"
account = "work"
fallback = ["codex"]
```

```bash
twinrally account login work     # 처음 한 번 로그인
twinrally account use work       # 재시작 없이 전환
twinrally brief                  # 새 대화창에 넘겨줄 인수인계
```

`fallback`에는 다른 회사의 에이전트만 넣을 수 있습니다. 같은 회사의 여러 계정을 자동으로 돌려 쓰지는 않습니다.

**규칙.** 값을 바꾸거나 끄거나, 직접 만든 프로그램을 추가할 수 있습니다. JSON을 입력으로 받고, 거부하려면 종료 코드 2로 끝냅니다.

```toml
[rules.no_progress]
hours = 12

[rules.owner_only]
enabled = false

[[rules.custom]]
name = "no-weekend-close"
on = ["close"]
command = ["python3", "rules/no_weekend_close.py"]
```

## 지원하는 에이전트

| 에이전트 | provider | 상태 |
|---|---|---|
| Claude Code | `claude` | 처음부터 끝까지 시험함 |
| Codex CLI | `codex` | 공식 문서를 보고 구성, 아직 시험 전 |
| Gemini CLI | `gemini` | 공식 문서를 보고 구성, 아직 시험 전 |
| 그 외 | [직접 설정](docs/agents.md#another-agent) | 표준 입력으로 지시를 받는 프로그램 |

## 저장 방식

일감은 [Beads](https://github.com/gastownhall/beads)(1.3.4와 1.4.2에서 시험) 또는 SQLite 파일 하나에 저장합니다. SQLite는
`store = "sqlite"`로 설정하고, 따로 설치할 것이 없습니다.

## 문서

[작동 방식](docs/how-it-works.md) · [규칙](docs/rules.md) · [에이전트와 계정](docs/agents.md) · [보안](SECURITY.md) ·
[기여 방법](CONTRIBUTING.md) · [변경 기록](CHANGELOG.md) (영어)

## 상태

알파 단계입니다. 1.0 전에는 설정 형식이 바뀔 수 있습니다. 사용 통계를 수집하지 않고, 서버나 별도 가입도 필요 없습니다.

## 라이선스

[MIT](LICENSE). Beads, Anthropic, OpenAI, Google과 관계없는 독립 프로젝트입니다. [고지](THIRD_PARTY_NOTICES.md)
