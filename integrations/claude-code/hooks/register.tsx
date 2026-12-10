import { atom, read, update } from 'claude-code'
import type { EngineInterface, PluginOptions, Register } from 'claude-code'

// Opens the manuscript studio (http://127.0.0.1:8642/) from Claude Code.
// studio/open_studio.py in the studio folder starts the studio when it is not running
// (in the background, no window) and waits for it. The page is then shown in the Claude
// desktop app's browser pane; where there is no such pane (Claude Code in a terminal),
// open_studio.py opens it in the default browser instead.

const BASE = 'http://127.0.0.1:8642/'
const status = atom({ plugin: 'manuscript-studio', key: 'status' } as const, '')

let isBusy = false

const text = (v: unknown): string => (typeof v === 'string' ? v.trim() : '')

async function python($: EngineInterface, args: readonly string[]) {
  const { platform } = await $.session.info()
  const tries = platform === 'windows' ? [['python'], ['py', '-3']] : [['python3'], ['python']]
  let last = 'Python을 찾지 못했어요'
  for (const exe of tries) {
    try {
      const ran = await $.process.run([...exe, ...args], { timeoutMs: 90_000 })
      if (ran.exitCode === 0) return { ok: true as const, out: ran.stdout.trim() }
      last = (ran.stderr || ran.stdout).trim() || `exit ${ran.exitCode}`
    } catch (err) {
      last = String(err)
    }
  }
  return { ok: false as const, out: last }
}

async function inPane($: EngineInterface, url: string): Promise<boolean> {
  // navigate reuses the pane's front tab and opens the pane when it is closed;
  // show_pane brings a hidden pane into view. Both exist only in the desktop app.
  try {
    const shown = await $.tool.call({ tool: 'mcp__Claude_Browser__navigate', url })
    if ('deny' in shown || shown.isError) return false
    await $.tool.call({ tool: 'mcp__ccd_view__show_pane', pane: 'preview' })
    return true
  } catch {
    return false
  }
}

async function openStudio($: EngineInterface, options: PluginOptions): Promise<string> {
  if (isBusy) return 'Studio를 여는 중이에요.'
  isBusy = true
  await update($, status, () => '여는 중…')
  try {
    const dir = text(options.studio_dir).replace(/[\\/]+$/, '')
    const paper = text(options.paper)
    const url = BASE + (paper ? `?paper=${encodeURIComponent(paper)}` : '')
    const script = dir ? `${dir}/studio/open_studio.py` : ''
    if (script) {
      const started = await python($, [script, '--quiet', ...(paper ? ['--paper', paper] : [])])
      if (!started.ok) {
        await update($, status, () => '실패')
        return `Studio를 켜지 못했어요: ${started.out}`
      }
    }
    if (await inPane($, url)) {
      await update($, status, () => '')
      return 'Studio를 브라우저 패널에 열었어요.'
    }
    if (!script) {
      await update($, status, () => '설정 필요')
      return 'Studio 폴더(studio_dir)를 플러그인 설정에 적어 주세요.'
    }
    const opened = await python($, [script, ...(paper ? ['--paper', paper] : [])])
    await update($, status, () => (opened.ok ? '' : '실패'))
    return opened.ok ? `Studio를 브라우저에 열었어요: ${url}` : `브라우저를 열지 못했어요: ${opened.out}`
  } finally {
    isBusy = false
  }
}

export const register: Register = (on, options) => {
  on('session.start', async ($, e, next) => {
    await $.command.register({
      name: 'studio',
      description: '논문 Studio 열기 (꺼져 있으면 켜기)',
    })
    if (options.open_on_start === true) void openStudio($, options)
    return next(e)
  })

  on('command.run', { command: 'studio' }, async $ => {
    return { text: await openStudio($, options) }
  })

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    if (e.props.hasSurvey) return next(e)
    const { Box, Button, Text } = $.ui.resolve(e)
    const now = await read($, status)
    return (
      <Box>
        <Button
          key="open-studio"
          label="📄 논문 Studio"
          plain
          dimColor
          onPress={async () => {
            $.ui.toast(await openStudio($, options))
          }}
        />
        {now !== '' && <Text dimColor> {now}</Text>}
      </Box>
    )
  })
}
