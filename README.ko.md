# manuscript-studio

LaTeX 논문을 쓰기 위한 Overleaf 방식의 로컬 화면입니다. 왼쪽에 파일 목록과 편집기, 오른쪽에 컴파일된 PDF가 있고, 한 작업 폴더 안의 여러 논문을 함께 다룹니다. 내 PC 안(127.0.0.1)에서만 동작하며, Claude 같은 AI와 함께 쓰도록 만들었습니다. 채팅으로 수정을 요청하면 AI가 파일을 고치고, 화면이 자동으로 다시 컴파일해 결과를 보여 줍니다.

## Claude로 시작하기

Claude에 빈 폴더를 연결하고 아래 내용을 붙여 넣습니다.

> https://github.com/coffee77iruk/manuscript-studio 를 이 폴더에 clone하고 AGENTS.md를 읽은 다음, 이 PC에서 쓸 수 있게 설치해 줘. Python, aiohttp, TeX 도구가 있는지 확인하고 없는 것을 알려 줘. 그다음 Studio를 켜는 방법을 알려 주고, 템플릿으로 `My_Paper`라는 첫 논문 폴더를 만들어 줘.

## 업데이트

Studio 폴더에서 `git pull`을 실행하면 됩니다. 켜져 있는 서버가 스스로 다시 켜지고 열린 화면도 새로고침되며, 논문 폴더는 건드리지 않습니다. 왼쪽 위 논문 메뉴 아래에 설치된 버전이 보이고, 새 버전이 나오면 알려 줍니다. 바뀐 내용은 [CHANGELOG.md](CHANGELOG.md)에 있습니다.

## 직접 설치

필요한 것: Python 3.10 이상, `pdflatex`·`bibtex`·`synctex`가 들어 있는 TeX 배포판(MiKTeX, MacTeX, TeX Live).

```
git clone https://github.com/coffee77iruk/manuscript-studio.git
cd manuscript-studio
pip install -r studio/requirements.txt
start_studio.cmd          # Windows (더블클릭해도 됨)
sh start_studio.sh        # macOS, Linux
```

그다음 http://127.0.0.1:8642/ 를 엽니다. 창을 닫으면 서버도 꺼집니다. 포트는 `--port 9000`, 다른 폴더의 논문을 보려면 `--workspace <폴더>`를 붙입니다.

## 논문

논문 하나가 `studio/` 옆의 폴더 하나입니다. `main.tex`가 있는 폴더가 논문입니다.

- **바꾸기**: 왼쪽 위 논문 이름을 누르면 목록이 열립니다. `http://127.0.0.1:8642/?paper=<폴더>`로 바로 열 수 있고, 브라우저 탭마다 다른 논문을 열어도 됩니다.
- **새 논문**: 논문 메뉴에 폴더 이름을 쓰고 `만들기`를 누르면 `studio/template/`(AASTeX v7.0.2)을 복사해 만듭니다.
- **이름 바꾸기**: 논문 메뉴에서 이름을 고치고 `바꾸기`를 누르면 폴더 이름이 바뀝니다. 다른 프로그램이 그 폴더를 쓰고 있으면 바뀌지 않고 안내가 뜹니다.
- **기존 원고**: 여기에 폴더를 만들고 `main.tex`와 필요한 파일을 넣습니다. 2단 미리보기는 `main_twocolumn.tex`가 있을 때만 나타납니다.

내 논문은 이 저장소에 들어가지 않습니다. `.gitignore`가 모든 논문 폴더를 제외합니다. 논문은 논문마다 따로 비공개 저장소로 관리하세요.

## 함께 편집하기 (공유)

오른쪽 위 `공유` → `공유 시작`을 누르면 그 논문의 링크가 만들어집니다. 링크를 받은 사람은 이름을 적고 들어와 같은 화면을 보며 동시에 고칠 수 있고, 서로의 커서가 색깔로 보입니다(커서에 마우스를 올리면 이름이 뜹니다).

- **같은 네트워크용 링크**: 같은 연구실·학교 네트워크의 컴퓨터에서 열립니다. 처음 켤 때 Windows 방화벽이 Python의 네트워크 접근을 물으면 허용해야 합니다.
- **어디서나 열리는 링크**: `cloudflared`가 설치되어 있으면(`winget install Cloudflare.cloudflared`) Cloudflare quick tunnel을 거치는 링크가 함께 만들어집니다. Studio를 다시 켜면 주소가 바뀝니다.
- 링크를 가진 사람은 그 논문 하나만 보고 고칠 수 있습니다. 다른 논문 열기, 논문 만들기·이름 바꾸기, 스크립트 실행, 기록 되돌리기는 할 수 없습니다.
- 원고는 공유를 켠 사람의 컴퓨터에만 저장됩니다. 그 컴퓨터와 Studio가 켜져 있는 동안만 링크가 열립니다.
- 끝나면 `공유 끝내기`를 누르세요. 링크는 더 이상 열리지 않습니다.

## 기록 (자동 저장과 되돌리기)

논문이 바뀌는 동안 5분마다 그 시점의 파일을 `studio/.history/` 안의 git 저장소에 자동으로 저장합니다(논문 자체의 git 저장소와는 별개이고, Git이 설치되어 있어야 합니다). 오른쪽 위 `기록`에서 저장된 시점을 보고 `되돌리기`로 그때의 파일로 돌아갈 수 있습니다. 되돌리기 직전 상태도 기록에 남아서 다시 돌아올 수 있습니다.

## 창 없이 실행 (Windows)

`start_studio_hidden.vbs`를 더블클릭하면 검은 창 없이 켜지고, `stop_studio.cmd`로 끕니다.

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
| `start_studio_hidden.vbs`, `stop_studio.cmd` | Windows에서 창 없이 켜기, 끄기 |
| `studio/studio.py` | 서버 |
| `studio/viewer/` | 화면. pdf.js 4.10.38(Apache-2.0), CodeMirror 5.65.18(MIT), marked(MIT) 포함 |
| `studio/template/` | 새 논문 템플릿 (AAS 클래스·참고문헌 스타일 파일 포함) |
| `AGENTS.md`, `CLAUDE.md` | AI가 읽는 작업 규칙 |
