import { useEffect, useRef, useState } from 'react'
import sample from '../../examples/minimal_blueprint.json'
import { SelectorDialog } from './Dialog'
import { check, repack, type Repacked, exportableCode, geometryProblem, localizeDiagnostic, usingGameData, type Report, type Result } from './model'

const json = (value: unknown) => JSON.stringify(value, null, 2)

export function issues(report?: Report | null) {
  return report?.issues?.map(i => [i.entity_id, i.connection_id, i.message,
    i.location && '(' + i.location.join(', ') + ')'].filter(Boolean).join(' · ')) ?? []
}

const labels = {
  blueprint_code: 'COI 游戏蓝图码', blueprint: '内部蓝图 JSON', plan: '生产方案', report: '校验报告',
}
type ExportPart = keyof typeof labels

export function DataDialog({ result, close }: { result?: Result; close: () => void }) {
  const problem = result && geometryProblem(result)
  const parts = {
    blueprint_code: exportableCode(result),
    blueprint: !problem ? result?.blueprint : undefined,
    plan: result?.plan,
    report: result?.report,
  }
  const [part, setPart] = useState<ExportPart>(
    parts.blueprint_code ? 'blueprint_code' : parts.blueprint ? 'blueprint' : parts.report ? 'report' : 'plan'
  )
  const [raw, setRaw] = useState('')
  const [packed, setPacked] = useState<Repacked>()
  const game = usingGameData()
  const isInputCode = game && /^B/.test(raw.trimStart())
  const isCode = !!packed || part === 'blueprint_code'
  const surface = packed?.surface ?? result?.surface
  const [report, setReport] = useState<Report>()
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const pending = useRef<AbortController>()
  const text = result
    ? part === 'blueprint_code' ? parts.blueprint_code ?? '' : json(parts[part])
    : packed?.blueprint_code ?? raw

  useEffect(() => () => pending.current?.abort(), [])

  function edit(value: string) {
    pending.current?.abort()
    setBusy(false)
    setMessage('')
    setReport(undefined)
    setPacked(undefined)
    setRaw(value)
  }

  async function validate() {
    const controller = new AbortController()
    pending.current = controller
    setBusy(true)
    setMessage('')
    setReport(undefined)
    try {
      if (isInputCode) {
        const next = await repack(raw.trim(), controller.signal)
        if (!controller.signal.aborted) setPacked(next)
        return
      }
      const input = JSON.parse(raw)
      const blueprint = input?.blueprint ?? input
      if (!Array.isArray(blueprint?.entities ?? blueprint?.buildings)) throw Error('请选择包含设备列表的内部蓝图')
      const next = await check(blueprint, controller.signal)
      if (!controller.signal.aborted) setReport(next)
    } catch (e) {
      if (controller.signal.aborted) return
      setMessage(e instanceof SyntaxError ? 'JSON 格式错误，请检查输入。' :
        e instanceof Error ? e.message : '校验失败')
    } finally {
      if (!controller.signal.aborted) setBusy(false)
    }
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(text)
      setMessage('已复制')
    } catch {
      setMessage('请选中文本手动复制，或下载文件。')
    }
  }

  function download() {
    const url = URL.createObjectURL(new Blob([text], { type: isCode ? 'text/plain' : 'application/json' }))
    const anchor = document.createElement('a')
    anchor.download = packed ? 'compact-blueprint.txt' : isCode ? 'blueprint.txt' : part + '.json'
    anchor.href = url
    anchor.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  }

  return <SelectorDialog isOpen setIsOpen={close} title={result ? '导出蓝图' : game ? '整图压缩与校验' : '校验内部蓝图'}
    widthClassName="w-[660px] max-w-[95vw]">
    <div className="grid gap-3 p-2 text-left">
      {result ? <select aria-label="导出内容" value={part}
        onChange={e => { setPart(e.target.value as ExportPart); setMessage('') }}>
        {(Object.keys(labels) as ExportPart[]).map(key => parts[key] &&
          <option key={key} value={key}>{labels[key]}</option>)}
      </select> : <div className="flex gap-2 flex-wrap">
        <input type="file" aria-label="选择蓝图文件" accept={game ? '.txt,.json,text/plain,application/json' : '.json,application/json'} className="flex-1 min-w-0 text-sm"
          onChange={async e => {
            const file = e.target.files?.[0]
            if (!file) return
            try { edit(await file.text()) } catch { setMessage('无法读取文件') }
          }} />
        <button className="action" onClick={() => edit(json(sample))}>载入示例</button>
      </div>}
      {result && problem && result.blueprint !== undefined &&
        <p className="text-amber-300 text-sm">{problem}，无法导出游戏蓝图码。</p>}
      {parts.blueprint_code && <p className="text-amber-300 text-sm">
        内部几何校验通过。游戏蓝图码为实验性功能，游戏兼容性尚未核验。外接示意不随蓝图导出。
      </p>}
      {usingGameData() && parts.blueprint && !parts.blueprint_code &&
        <p className="text-amber-300 text-sm">内部几何校验通过，未生成游戏蓝图码。</p>}
      {usingGameData() && result?.blueprint_code_diagnostics?.map((line, i) =>
        <p key={i} className="text-amber-200 text-sm break-all">{localizeDiagnostic(line)}</p>)}
      {!result && game && !packed && <p className="text-sm text-gray-300">
        粘贴库 7 单张蓝图码或选取 TXT 文件。压缩时保留设备和端口连接，铺满混凝土并向四边各延伸一格。支持无地表和本工具的新旧标准铺面，不支持自定义地表、贴花或文件夹。
      </p>}
      {packed && <div className="grid gap-1 text-sm" role="status">
        <strong className="break-all">{packed.name}</strong>
        <p className="text-green-300">
          {packed.before.width}×{packed.before.length} → {packed.after.width}×{packed.after.length}
          {' · '}{packed.after.area} 格 · {packed.before.area > packed.after.area
            ? '节省 ' + (packed.before.area - packed.after.area) + ' 格' : '未找到更小的布局'}
        </p>
        <p>{packed.after.entities} 个实体 · {packed.warehouses} 座仓库 · {packed.after.connections} 条端口连接</p>
        <p className="text-amber-300">保留原图 {packed.source_version} 的创建信息。按 {packed.game_version} 核对几何，需在游戏内复验外接与产量。</p>
      </div>}
      {isCode && surface && <p className="text-sm text-teal-200">
        混凝土表面 {surface.width} × {surface.length} · {surface.area} 格
      </p>}
      <textarea aria-label={isCode ? 'COI 游戏蓝图码' : !result && game ? '游戏蓝图码或内部 JSON' : 'JSON 数据'}
        readOnly={!!result || !!packed} value={text} spellCheck={false}
        onChange={e => edit(e.target.value)}
        placeholder={!result && game ? '粘贴 B 开头的游戏蓝图码或内部 JSON' : isCode ? 'B<长度>:<Base64> 蓝图码' : '粘贴内部蓝图 JSON，或选择本地文件'} />
      {problem && result?.blueprint && <details className="min-w-0 text-sm text-gray-300">
        <summary className="cursor-pointer">查看内部蓝图 JSON（仅供调试）</summary>
        <pre className="mt-2 max-h-40 overflow-auto">{json(result.blueprint)}</pre>
      </details>}
      <p className="text-gray-400 text-sm">
        {isCode
          ? '在 COI 的“从字符串导入”中粘贴，导入后请复核设备位置、端口和线路。'
          : '内部 JSON 只用于本地规划与校验，不能直接粘贴到游戏。'}
      </p>
      {report && <div role="status" className={report.valid ? 'text-green-300' : 'text-amber-300'}>
        {report.valid ? '几何校验通过' : issues(report).map((line, i) => <p key={i}>{line}</p>)}
      </div>}
      <div className="flex items-center flex-wrap justify-end gap-2">
        <span className="text-sm mr-auto" role="status">{message}</span>
        {packed && <button className="action" onClick={() => edit(raw)}>返回原图</button>}
        {result || packed ? <>
          <button className="action" onClick={copy}>{isCode ? '复制蓝图码' : '复制 JSON'}</button>
          <button className="action primary" onClick={download}>{isCode ? '下载蓝图码' : '下载 JSON'}</button>
        </> : <button className="action primary" disabled={busy || !raw.trim()} onClick={validate}>
          {isInputCode ? (busy ? '正在压缩…' : '压缩蓝图') : (busy ? '校验中…' : '开始校验')}
        </button>}
      </div>
    </div>
  </SelectorDialog>
}
