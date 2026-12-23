<p align="center">
  <img src="docs/banner.svg" alt="Twinrally" width="100%">
</p>

<p align="center">
  <a href="https://github.com/denny1105kim/twinrally/actions/workflows/ci.yml"><img src="https://github.com/denny1105kim/twinrally/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://pypi.org/project/twinrally/"><img src="https://img.shields.io/pypi/v/twinrally?color=3776ab" alt="PyPI"></a>
  <img src="https://img.shields.io/badge/python-3.11%2B-3776ab" alt="Python 3.11+">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-2ea44f" alt="MIT license"></a>
</p>

<p align="center"><a href="README.md">English</a> · 한국어</p>

**저장소 하나에 코딩 에이전트 둘.** 하나가 만들고 다른 하나가 점검합니다. 테스트가 통과하고 점검 담당이 승인할 때까지 일을 주고받고,
그다음에야 합칩니다. 사용 한도가 차거나, 계정을 바꾸거나, 중간에 꺼져도 하던 일은 남고, 다음 에이전트가 멈춘 곳부터 이어서 합니다.
Claude Code, Codex CLI, Gemini CLI를 비롯한 명령줄 에이전트를 쓸 수 있습니다.

<p align="center">
  <img src="docs/demo.svg" alt="실행 기록: 점검 담당이 이유와 함께 반려하고, 실행 담당이 고친 뒤 합쳐짐" width="88%">
  <br><sub>실제 실행 기록을 줄인 것입니다. Claude Haiku가 만들고 Claude Sonnet이 점검합니다.</sub>
</p>

## 시작하기

Python 3.11 이상, git, 설치와 로그인을 마친 에이전트 하나가 필요합니다. Linux와 macOS를 지원합니다.

**1. 설치**

```bash
pip install twinrally
```

**2. 저장소 설정**

```bash
cd 내-저장소
twinrally init --crew pair       # 나, 실행 담당, 점검 담당
```

`twinrally.toml`을 열어 `[checks.unit]`에 테스트 명령을 적은 뒤:

```bash
git add -A && git commit -m "Add Twinrally"
twinrally doctor                 # 빠진 것이 없는지 확인
```

**3. 일 맡기기**

```bash
export TWINRALLY_ROLE=lead
twinrally create "이름에 공백이 있으면 로그인이 안 됨" --owner builder --check unit
twinrally run --once             # 시작할 일이 없을 때까지 실행
twinrally board                  # 누가 무엇을 하는지
```

> [!NOTE]
> 에이전트는 비용이 들고 파일을 바꿉니다. 일감 하나로 시작하거나 `twinrally run --dry-run`으로 먼저 확인하세요. 끝난 일은 내 컴퓨터의
> 기준 브랜치에만 합쳐지고, 원격 저장소로는 올라가지 않습니다.

## 작동 방식

<p align="center">
  <img src="docs/flow.ko.svg" alt="실행 담당의 일이 테스트를 거쳐 점검 담당에게 가고, 실패와 반려는 실행 담당에게 돌아갑니다" width="88%">
</p>

테스트는 Twinrally가 직접 돌립니다. "테스트 다 통과했습니다"라는 말을 믿을 필요가 없습니다. 승인된 일은
대기열에서 하나씩 합치고, 합친 결과로 테스트를 한 번 더 돌립니다.
[자세한 작동 방식](docs/how-it-works.md)

**실제 에이전트로 돌려 봤습니다.** 가짜 에이전트가 아니라 Claude Code로 다음을 모두 실행했습니다. 만들기, 반려, 수정, 합치기. 다른
에이전트에게 질문하고 답 받기. 로그아웃된 계정과 다른 계정으로 전환. 작업 도중 Ctrl-C와 강제 종료. 사람이 점검하는 경우. 실제 사용
한도는 일부러 채워 볼 수 없어서, 세 프로그램의 사용자들이 보고한 문구로 시험했습니다.
[무엇이 끊기고, 그때 어떻게 되는지](docs/how-it-works.md#what-survives-a-crash)

**점검 담당은 얼마나 도움이 되나요?** 실제 SymPy 버그 신고 69건으로 재 봤습니다. Claude Haiku가 고치고 Claude Sonnet이 점검했습니다.
여섯 건을 돌려보냈고, 직접 확인해 보니 그중 네 건이 더 나아졌으며 나빠진 것은 없었습니다. 다만 프로젝트가 나중에 만든 테스트로 보면 틀린 수정은 점검이 없을 때 17건, 있을 때 16건으로
대부분 걸러내지 못했습니다. 한 번 더 읽어 주는 눈이지, 좋은 테스트를 대신하지는 못합니다. [방법과 전체 결과](bench/README.md)

## 기능

| 기능 | 하는 일 |
|---|---|
| **실행 담당과 점검 담당** | 다른 에이전트나 내가 승인하기 전에는 합쳐지지 않습니다. |
| **하던 일이 남습니다** | 사용 한도, 로그아웃, Ctrl-C, 강제 종료 뒤에도 쓰던 파일이 남고, 다음 에이전트가 거기서 이어서 합니다. |
| **계정 전환** | 실행 중에도 계정을 바꿀 수 있고, 한도가 차면 대신할 에이전트를 정해 둘 수 있습니다. |
| **질문** | 다른 담당에게 묻고, 답이 오면 하던 작업에서 이어서 합니다. |
| **동시 작업** | 일감마다 별도의 git 작업 폴더를 쓰고, 끝난 일은 하나씩 합칩니다. |
| **나만의 규칙** | 기본 규칙 11개를 조정하거나 끄고, 작은 스크립트로 직접 추가합니다. |
| **정기 점검** | 연속 두 번 실패하면 일감을 하나만 등록합니다. |
| **알림** | tmux, 웹훅, 파일, 원하는 명령으로 보냅니다. |

| 에이전트 | provider | 상태 |
|---|---|---|
| Claude Code | `claude` | 처음부터 끝까지 시험함 |
| Codex CLI | `codex` | 공식 문서를 보고 구성, 아직 시험 전 |
| Gemini CLI | `gemini` | 공식 문서를 보고 구성, 아직 시험 전 |
| 그 외 | [직접 설정](docs/agents.md#another-agent) | 표준 입력으로 지시를 받는 프로그램 |

## 설정

모든 설정은 `twinrally.toml`에 있습니다.

<details>
<summary><b>역할</b>: 누가 어떤 모델로 일하는지</summary>

`provider`가 없는 역할은 사람입니다.

```toml
[roles.builder]
provider = "claude"
model = "haiku"
wip = 2                      # 동시에 맡는 일감 수
inspector = "inspector"
paths = ["src/**"]           # 이 역할이 바꿀 수 있는 파일

[roles.inspector]
provider = "codex"
```

</details>

<details>
<summary><b>계정</b>: 일을 잃지 않고 계정 바꾸기</summary>

```toml
[accounts.work]
provider = "claude"
home = "~/.claude-work"

[roles.builder]
provider = "claude"
account = "work"
fallback = ["codex"]         # 사용 한도가 찼을 때 대신할 에이전트
```

```bash
twinrally account login work     # 처음 한 번
twinrally account use work       # 재시작 없이 전환
twinrally brief                  # 새 대화창에 넘겨줄 인수인계
```

`fallback`에는 다른 회사의 에이전트만 넣을 수 있습니다. 같은 회사의 여러 계정을 자동으로 돌려 쓰지는 않습니다.

</details>

<details>
<summary><b>규칙</b>: 바꾸기, 끄기, 직접 추가하기</summary>

직접 만든 규칙은 어떤 프로그램이든 됩니다. JSON을 입력으로 받고, 거부하려면 종료 코드 2로 끝냅니다.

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

</details>

<details>
<summary><b>저장 방식</b>: Beads 또는 SQLite</summary>

일감은 [Beads](https://github.com/gastownhall/beads)(1.3.4와 1.4.2에서 시험) 또는 SQLite 파일 하나에 저장합니다. SQLite는
`store = "sqlite"`로 설정하고, 따로 설치할 것이 없습니다.

</details>

<details>
<summary><b>전체 명령</b></summary>

| 분류 | 명령 |
|---|---|
| 일감 | `create` `list` `ready` `show` `claim` `release` `note` `close` `reopen` |
| 협업 | `ask` `inspect` `board` `inbox` `brief` |
| 약속 | `promise` `keep` `await` |
| 자동화 | `run` `land` `watch` `tick` `notify` `retry` |
| 설정 | `init` `doctor` `account` `rules` `bd` |

`twinrally run`에서 `--once`를 빼면 계속 실행됩니다. 알림과 정기 점검은 `twinrally tick --every 60`을 함께 띄워 두면 됩니다.
모든 명령에 `--json`을 쓸 수 있습니다.

</details>

## 문서

[작동 방식](docs/how-it-works.md) · [규칙](docs/rules.md) · [에이전트와 계정](docs/agents.md) · [성능 실험](bench/README.md) ·
[보안](SECURITY.md) · [기여 방법](CONTRIBUTING.md) · [변경 기록](CHANGELOG.md) (영어)

알파 단계이며, 1.0 전에는 설정 형식이 바뀔 수 있습니다. 사용 통계를 수집하지 않고, 서버나 가입도 필요 없습니다.

[MIT](LICENSE). Beads, Anthropic, OpenAI, Google과 관계없는 독립 프로젝트입니다. [고지](THIRD_PARTY_NOTICES.md)
