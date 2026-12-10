# manuscript-studio

LaTeX 또는 Word(.docx)로 논문을 쓰기 위한 Overleaf 방식의 로컬 화면입니다. 왼쪽에 파일 목록과 편집기, 오른쪽에 PDF가 있고, 한 작업 폴더 안의 여러 논문을 함께 다룹니다. 내 PC 안(127.0.0.1)에서만 동작하며, Claude 같은 AI와 함께 쓰도록 만들었습니다. 채팅으로 수정을 요청하면 AI가 파일을 고치고, 화면이 자동으로 다시 컴파일해 결과를 보여 줍니다.

## Claude로 시작하기

Claude에 빈 폴더를 연결하고 아래 내용을 붙여 넣습니다.

> https://github.com/coffee77iruk/manuscript-studio 를 이 폴더에 clone하고 AGENTS.md를 읽은 다음, 이 PC에서 쓸 수 있게 설치해 줘. Python, aiohttp, TeX 도구(Word 논문만 쓴다면 Word 또는 LibreOffice)가 있는지 확인하고 없는 것을 알려 줘. 그다음 Studio를 켜는 방법을 알려 줘.

## 업데이트

Studio 폴더에서 `git pull`을 실행하면 됩니다. 켜져 있는 서버가 스스로 다시 켜지고 열린 화면도 새로고침되며, 논문 폴더는 건드리지 않습니다. 왼쪽 위 논문 메뉴 아래에 설치된 버전이 보이고, 새 버전이 나오면 알려 줍니다. 바뀐 내용은 [CHANGELOG.md](CHANGELOG.md)에 있습니다.

## 직접 설치

필요한 것: Python 3.10 이상, 그리고
- LaTeX 논문: `pdflatex`·`bibtex`·`synctex`가 들어 있는 TeX 배포판(MiKTeX, MacTeX, TeX Live)
- Word 논문: PDF 미리보기를 만들 Microsoft Word(Windows) 또는 [LibreOffice](https://www.libreoffice.org/)(모든 운영체제). 둘 다 없어도 편집과 저장은 됩니다.

Word 논문만 쓴다면 TeX는 설치하지 않아도 Studio가 켜집니다.

```
git clone https://github.com/coffee77iruk/manuscript-studio.git
cd manuscript-studio
pip install -r studio/requirements.txt
start_studio.cmd          # Windows (더블클릭해도 됨)
sh start_studio.sh        # macOS, Linux
```

그다음 http://127.0.0.1:8642/ 를 엽니다. 창을 닫으면 서버도 꺼집니다. 포트는 `--port 9000`, 다른 폴더의 논문을 보려면 `--workspace <폴더>`를 붙입니다.

## 논문

논문 하나가 `studio/` 옆의 폴더 하나입니다. `main.tex`(LaTeX) 또는 `main.docx`(Word)가 있는 폴더가 논문입니다.

- **바꾸기**: 왼쪽 위 논문 이름을 누르면 목록이 열립니다. `http://127.0.0.1:8642/?paper=<폴더>`로 바로 열 수 있고, 브라우저 탭마다 다른 논문을 열어도 됩니다.
- **처음 켤 때**: 이름, 하려는 작업(논문 작성, CV 작성, 기타), 논문이면 투고할 저널(AAS, AGU, A&A, MNRAS, Elsevier, Springer Nature 또는 아직 정하지 않음)과 LaTeX·Word 중 무엇으로 쓸지를 묻습니다. 답에 맞춰 첫 폴더를 만들어 둡니다: 그 저널 양식의 논문, CV, 또는 일반 문서이며 이름이 채워져 있습니다. 답은 `studio/.profile.json`에 저장되고, 논문 메뉴의 이름 옆 `바꾸기`로 고칠 수 있습니다.
- **새 문서**: 논문 메뉴에 폴더 이름을 쓰고 `논문`(정해 둔 저널), `CV`, `기타 문서`, `Word` 중 하나를 고른 뒤 `만들기`를 누릅니다.
- **다른 저널로**: AI 도우미(예: Claude Code)에게 다른 저널 양식으로 복사해 달라고 하면 `journals.convert()`로 새 폴더에 만듭니다([저널 양식](#저널-양식) 참고). 원본은 그대로 남습니다.
- **이름 바꾸기**: 논문 메뉴에서 이름을 고치고 `바꾸기`를 누르면 폴더 이름이 바뀝니다. 다른 프로그램이 그 폴더를 쓰고 있으면 바뀌지 않고 안내가 뜹니다.
- **기존 원고**: 여기에 폴더를 만들고 `main.tex`와 필요한 파일을 넣습니다. Word 원고는 이름을 `main.docx`로 바꿔 넣습니다. 2단 미리보기는 `main_twocolumn.tex`가 있을 때만 나타납니다.

내 논문은 이 저장소에 들어가지 않습니다. `.gitignore`가 모든 논문 폴더를 제외합니다. 논문은 논문마다 따로 비공개 저장소로 관리하세요.

## 저널 양식

이 저장소에는 어느 저널의 파일도 들어 있지 않습니다. 어떤 저널을 처음 고르면(새 논문이나 복사) Studio가 그 저널의 공식 파일을 받아 `studio/journal_files/<저널>/`에 둡니다.

| 저널 | 클래스 | 받는 곳 |
|---|---|---|
| AAS (ApJ, ApJL, ApJS, AJ, PSJ) | `aastex7xx` | [CTAN](https://ctan.org/pkg/aastex)에서 자동으로 받음 |
| AGU (Space Weather, JGR Space Physics, GRL 등) | `agujournal2025` | [AGU GitHub](https://github.com/AGU-Publications/agujournal2025-latex-template)에서 자동으로 받음 |
| A&A | `aa` | [A&A](https://www.aanda.org/for-authors/latex-issues/texnical-background-information) 사이트가 자동 다운로드를 막아, 브라우저로 `macro-latex-aa.zip`을 받아 화면의 상자에 올림 |
| MNRAS | `mnras` | [CTAN](https://ctan.org/pkg/mnras)에서 자동으로 받음 |
| Elsevier (Advances in Space Research, JASTP, Icarus 등) | `elsarticle` | [CTAN](https://ctan.org/pkg/elsarticle)에서 받아 TeX로 클래스를 만듦 |
| Springer Nature (Solar Physics, Space Science Reviews 등) | `sn-jnl` | [Springer Nature](https://www.springernature.com/gp/authors/campaigns/latex-author-support)에서 자동으로 받음 |

받지 못하면 화면에 공식 페이지 링크와 zip을 올리는 상자가 나옵니다.

`studio/journals.py`의 `journals.convert()`는 요청할 때만 AASTeX 원고를 새 폴더에 다른 저널 양식으로 다시 씁니다.

- 제목·저자·소속·이메일·교신저자·초록·키워드를 새 클래스의 명령으로 씁니다. ORCID는 주석으로 남깁니다(A&A는 투고 시스템에서 받으므로 넣지 않음).
- 본문의 AASTeX 전용 명령을 바꿉니다. `deluxetable`은 `table`과 `tabular`로(표 주석은 표 아래로), `\plotone`·`\plottwo`·`\gridline`은 `\includegraphics`로 바뀌고, `\added`/`\deleted`/`\replaced`는 새 글만 남습니다. AGU 클래스는 apacite를 써서 `\citep`은 `\cite`로, `\citet`은 `\citeA`로 바꿉니다.
- 감사의 글, 관측 장비·소프트웨어, 부록, 참고문헌은 그 저널이 두는 자리에 그 저널의 참고문헌 스타일로 들어갑니다. AASTeX에만 있는 매크로(`\sun`, `\nodata`, `references.bib`의 `\apj` 같은 ADS 저널 약어)는 대신할 정의를 넣습니다.
- 나머지 파일은 그대로 복사합니다. 저널이 요구하지만 AASTeX 원고에 없던 것(AGU의 Key Points·Plain Language Summary·Open Research, A&A의 구조화된 초록, MNRAS의 Data Availability와 키워드 목록, Elsevier의 highlights, Springer의 Declarations)은 `TODO`로 표시하고, 변환 뒤 화면에 확인할 것을 보여 줍니다.
- 변환 결과는 출발점입니다. 투고 전에 그 저널의 투고 규정을 확인하세요.

## Word 논문

Word 논문도 같은 화면에서 고칩니다. 편집기에는 `main.docx`의 글이 문단마다 한 줄씩 보이고, 저장하면 고친 내용이 파일에 다시 들어가며, 오른쪽 PDF는 Word나 LibreOffice가 만듭니다.

- 서식은 그대로 남습니다. 고친 글자는 주변 글자의 서식을 따르고, 새 문단은 앞 문단의 스타일을 따릅니다(제목 다음에는 본문).
- 표·그림·수식·각주 번호·쪽 나눔은 `⟦표 1⟧`, `⟦그림⟧`, `⟦수식⟧`, `⟦각주 1⟧` 같은 표시로 보입니다. 지우거나 옮길 수는 있지만(잘라 붙이기, Enter로 문단 나누기) 내용을 고칠 수는 없습니다. 문단 안의 줄바꿈은 `↵`입니다.
- 표·그림·수식·서식을 고치려면 `Word에서 열기`를 눌러 Word에서 고치세요. Word에서 저장하면 화면에 바로 반영됩니다. Word에 열려 있는 동안은 Studio가 저장하지 못하니, 다 고친 뒤 Word를 닫아 주세요.
- PDF에서 단어를 더블클릭하면 편집기에서 그 단어가 선택됩니다. 공유, 기록, 수정 내역은 LaTeX 논문과 똑같이 됩니다.

## 함께 편집하기 (공유)

오른쪽 위 `공유` → `공유 시작`을 누르면 그 논문의 링크가 두 개 만들어집니다. **편집 가능** 링크를 받은 사람은 이름을 적고 들어와 같은 화면을 보며 동시에 고칠 수 있고, 서로의 커서가 색깔로 보입니다(커서에 마우스를 올리면 이름이 뜹니다). **읽기 전용** 링크를 받은 사람은 고치는 내용을 실시간으로 보기만 합니다.

- **같은 네트워크**: 같은 연구실·학교 네트워크의 컴퓨터에서 열립니다. 처음 켤 때 Windows 방화벽이 Python의 네트워크 접근을 물으면 허용해야 합니다.
- **어디서나**: `cloudflared`가 설치되어 있으면(`winget install Cloudflare.cloudflared`) Cloudflare quick tunnel을 거치는 링크가 함께 만들어집니다. Studio를 완전히 껐다 켜거나 공유를 껐다 켜면 주소가 바뀝니다(코드가 바뀌어 스스로 다시 켜질 때는 유지됩니다).
- 링크를 가진 사람은 그 논문 하나만 보고 고칠 수 있습니다. 다른 논문 열기, 논문 만들기·이름 바꾸기, 스크립트(`.py`) 수정·실행, 기록 되돌리기는 할 수 없습니다.
- 편집 가능 링크는 믿는 사람에게만 주세요. 원고를 고칠 수 있는 사람은 LaTeX 명령으로 이 컴퓨터의 다른 파일을 PDF에 끌어다 넣을 수도 있습니다.
- 원고는 공유를 켠 사람의 컴퓨터에만 저장됩니다. 그 컴퓨터와 Studio가 켜져 있는 동안만 링크가 열립니다.
- 끝나면 `공유 끝내기`를 누르세요. 링크는 더 이상 열리지 않습니다.

## 기록 (자동 저장과 되돌리기)

논문이 바뀌는 동안 1분마다 그 시점의 파일을 `studio/.history/` 안의 git 저장소에 자동으로 저장합니다(논문 자체의 git 저장소와는 별개이고, Git이 설치되어 있어야 합니다). 오른쪽 위 `기록`을 누르면 저장된 시점이 시간순으로 나오고, 공유 중에 고친 내용은 시점마다 누가 어느 줄을 무엇에서 무엇으로 바꿨는지 함께 보입니다. `되돌리기`로 그때의 파일로 돌아갈 수 있고, 되돌리기 직전 상태도 기록에 남습니다.

## 한 번에 열기 (Windows)

`setup_shortcuts.vbs`를 한 번 더블클릭하세요. 바탕화면에 `Manuscript Studio` 바로가기가 생기고, 묻는 창에서 Yes를 누르면 Windows를 켤 때 Studio도 같이 켜집니다. 바로가기는 Studio가 꺼져 있으면 검은 창 없이 켠 뒤 페이지를 열고, 이미 켜져 있으면 건드리지 않고 페이지만 엽니다(공유가 끊기지 않습니다). 바로가기를 없애려면 `setup_shortcuts.vbs`를 다시 실행하세요.

바로가기 없이 쓰려면 `start_studio_hidden.vbs`가 같은 일을 하고, `stop_studio.cmd`로 끕니다.

## Claude Code·Codex에서 열기

**Claude Code**: 입력창 위의 `📄 논문 Studio` 버튼이나 `/studio` 명령으로 Studio를 엽니다. 꺼져 있으면 먼저 켜고, Claude 데스크톱 앱이면 앱 안의 브라우저 패널에, 터미널에서 쓰면 기본 브라우저에 엽니다. Claude Code 입력창에서 설치합니다.

```
/plugin install manuscript-studio --marketplace coffee77iruk/manuscript-studio
```

마켓플레이스 추가를 묻으면 `y`, 범위를 고르면 됩니다. 설정 화면의 `Studio folder`에는 이 저장소를 clone한 폴더를 적으세요(꺼진 Studio를 켤 때 필요). `Paper to open`(처음 열 논문), `Open when a session starts`(세션 시작 때 자동으로 열기)는 선택입니다. 셸에서는 `claude plugin install manuscript-studio --marketplace coffee77iruk/manuscript-studio`. `/plugin`이 없는 데스크톱 앱에서는 입력창 옆 + → Plugins → Add marketplace에 `coffee77iruk/manuscript-studio` → Add plugin. 설정은 나중에 `/config`에서 바꿉니다.

**Codex**: 이 폴더에서 한 번 실행합니다.

```
python studio/install_codex_skill.py
```

Codex의 스킬 폴더(`~/.codex/skills` 또는 `$CODEX_HOME/skills`)에 이 폴더 경로를 담은 `manuscript-studio` 스킬을 넣습니다. Codex를 다시 켠 뒤 "논문 Studio 열어 줘"(또는 `$manuscript-studio`)라고 하면 필요할 때 Studio를 켜고 브라우저에 엽니다. 폴더를 옮겼다면 다시 실행하세요.

둘 다 `studio/open_studio.py`를 쓰며, 직접 실행해도 됩니다: `python studio/open_studio.py [--paper 폴더이름]`.

## 화면 사용법

- **Ctrl+S**(또는 컴파일 버튼): 수정한 모든 파일을 저장하고 컴파일합니다. 실시간 컴파일을 켜면 입력을 멈출 때 자동으로 합니다. 저장하지 않은 내용은 브라우저에 임시 보관되어 새로고침해도 복구됩니다.
- Claude나 다른 편집기가 파일을 고치면 자동으로 컴파일되고 편집기에도 반영됩니다. 편집기에 저장하지 않은 변경이 있는 파일이 디스크에서도 바뀌면 어느 쪽을 남길지 고릅니다.
- **SyncTeX**: 편집기에서 Ctrl+Enter를 누르면 PDF에서 그 위치가 표시되고, PDF를 더블클릭하면 해당 소스 줄로 이동합니다.
- **그림과 표**: 그림 파일을 파일 목록에 끌어다 놓으면 `figures/`에 저장되고, 목록이나 `삽입` 메뉴에서 원고에 넣습니다. `figures_src/`의 CSV는 `deluxetable`로 넣을 수 있습니다.
- `?view=editor`, `?view=pdf`를 붙이면 편집기나 PDF만 따로 열 수 있습니다.

## 파일

| 경로 | 내용 |
|---|---|
| `start_studio.cmd`, `start_studio.sh` | Studio 실행. `studio/studio.py`가 바뀌면 서버가 스스로 다시 켜짐 |
| `start_studio_hidden.vbs`, `stop_studio.cmd` | Windows에서 창 없이 켜고 페이지 열기, 끄기 |
| `setup_shortcuts.vbs` | Windows 바탕화면 바로가기, Windows 시작 시 자동 실행 |
| `studio/open_studio.py` | Studio가 꺼져 있으면 켜고 페이지 열기 (모든 OS) |
| `integrations/claude-code/`, `.claude-plugin/marketplace.json` | Claude Code 플러그인 (버튼, `/studio`) |
| `integrations/codex/`, `studio/install_codex_skill.py` | Codex 스킬과 그 설치 스크립트 |
| `studio/studio.py` | 서버 |
| `studio/docx_text.py` | Word 논문: `.docx`의 글을 읽고, 고친 글을 다시 써 넣기 |
| `studio/journals.py` | 저널 양식: 새 논문을 저널 양식으로 만들고, AASTeX 원고를 다른 저널 양식으로 다시 쓰기 |
| `studio/journal_files/` | 저널을 처음 쓸 때 받거나 올린 공식 파일 (커밋하지 않음) |
| `studio/viewer/` | 화면. pdf.js 4.10.38(Apache-2.0), CodeMirror 5.65.18(MIT), marked(MIT) 포함 |
| `studio/template/` | 새 논문 폴더의 기본 파일 (저널 파일은 없음) |
| `AGENTS.md`, `CLAUDE.md` | AI가 읽는 작업 규칙 |
