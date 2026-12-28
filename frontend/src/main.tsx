import { ReactFlowProvider } from '@xyflow/react'
import { useCallback, useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { ZoneHeader } from './ZoneHeader'
import { Sidebar } from './Sidebar'
import { Factory } from './Factory'
import { FactoryControls, type View } from './FactoryControls'
import { Graph } from './graph/Graph'
import { Balance } from './Balance'
import { Layout } from './Layout'
import { DataDialog, issues } from './DataDialog'
import { SextantMark } from './Icons'
import { localizeDiagnostic, setCatalog, solve, type Catalog, type Settings, type Result } from './model'

type WorkspaceProps = { catalog: Catalog; defaults: Settings }
const coi = new URLSearchParams(window.location.search).get('data') === 'coi'

async function loadCatalog(signal: AbortSignal): Promise<Catalog> {
  const response = await fetch(coi ? '/catalog?data=coi' : '/catalog', { signal })
  if (!response.ok) {
    const message = await response.text()
    let detail
    try { detail = JSON.parse(message).error } catch { detail = message }
    throw Error(detail || '本地目录请求失败（HTTP ' + response.status + '）')
  }
  const catalog = await response.json()
  if (catalog.mode !== (coi ? 'community_export' : 'synthetic')) {
    throw Error(catalog.error || '本地服务返回的目录与所选模式不符')
  }
  return catalog
}

function App() {
  const [workspace, setWorkspace] = useState<WorkspaceProps>()
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    loadCatalog(controller.signal).then(catalog => {
      if (!controller.signal.aborted) setWorkspace({ catalog, defaults: setCatalog(catalog) })
    }).catch(e => {
      if (!controller.signal.aborted) setError(e instanceof Error ? e.message : '无法读取本地物料目录')
    })
    return () => controller.abort()
  }, [attempt])

  if (workspace) return <Workspace {...workspace} />
  return <main className="m-auto grid gap-4 max-w-lg p-5">
    <h1 className="flex items-center gap-2 text-lg font-semibold"><SextantMark /> COI 蓝图规划器</h1>
    {error ? <>
      <div role="alert" className="grid gap-2">
        <h2>{coi ? 'COI 规则包加载失败' : '合成示例加载失败'}</h2>
        <p className="text-amber-300 break-all">{error}</p>
        <p className="text-gray-300">请检查本地服务和规则包配置，修复后重试。</p>
      </div>
      <button className="action primary" onClick={() => { setError(''); setAttempt(n => n + 1) }}>重试加载</button>
    </> : <p role="status">正在加载{coi ? ' COI 规则包' : '合成示例'}…</p>}
  </main>
}

function Workspace({ catalog, defaults }: WorkspaceProps) {
  const [settings, setSettings] = useState(defaults)
  const [result, setResult] = useState<Result>()
  const [busy, setBusy] = useState(true)
  const [stale, setStale] = useState(false)
  const [error, setError] = useState('')
  const [expanded, setExpanded] = useState(() => window.innerWidth >= 768)
  const [view, setView] = useState<View>('layout')
  const [dialog, open] = useState<'check' | 'export'>()
  const [revision, setRevision] = useState(0)
  const pending = useRef<AbortController>()
  const toggle = () => setExpanded(v => !v)

  function invalidate() {
    pending.current?.abort()
    setStale(true)
    setBusy(false)
    setError('')
  }

  const run = useCallback(async (config: Settings, mode: 'plan' | 'generate') => {
    pending.current?.abort()
    const controller = new AbortController()
    pending.current = controller
    setBusy(true)
    setError('')
    try {
      const next = await solve(config, mode, controller.signal)
      if (controller.signal.aborted) return
      setResult(next)
      setRevision(v => v + 1)
      setStale(false)
      setView(next.blueprint?.entities.length && next.report ? 'layout' : 'graph')
      if (window.innerWidth < 768) setExpanded(false)
    } catch (e) {
      if (controller.signal.aborted) return
      setStale(true)
      setError(e instanceof Error ? e.message : '本地规划失败')
    } finally {
      if (!controller.signal.aborted) setBusy(false)
    }
  }, [])

  useEffect(() => {
    void run(defaults, 'generate')
    return () => pending.current?.abort()
  }, [defaults, run])

  useEffect(() => {
    const desktop = window.matchMedia('(min-width: 48rem)')
    const resize = () => setExpanded(desktop.matches)
    desktop.addEventListener('change', resize)
    return () => desktop.removeEventListener('change', resize)
  }, [])

  const { plan, blueprint, report } = result ?? {}
  const [firstConflict, ...otherConflicts] = issues(report)
  const notices = [...(plan?.diagnostics ?? []), ...(result?.blueprint_code_diagnostics ?? [])]
  const unverified = [
    result?.blueprint_code && '游戏兼容性尚未核验',
    catalog.version && !catalog.version.community_build_verified && '社区数据构建未核验',
  ].filter(Boolean).join(' · ')
  const detailsCount = otherConflicts.length + notices.length
  const status = busy ? '正在计算…' : error ? '计算失败' : stale ? '结果已过期' : ''

  return <>
    <ZoneHeader catalog={catalog} toggle={toggle} disabled={!result || !!status} open={open} />
    <Factory expanded={expanded} toggle={toggle}
      sidebar={<Sidebar settings={settings} plan={status ? undefined : plan} busy={busy}
        error={error}
        onEdit={change => { invalidate(); setSettings({ ...settings, ...change }) }}
        onCancel={invalidate} onRun={mode => run(settings, mode)}
        onReset={() => { setSettings(defaults); void run(defaults, 'generate') }} />}>
      <FactoryControls view={view} setView={setView} result={result} status={status} />
      {(error || !status && (firstConflict || detailsCount || unverified)) &&
        <div role="alert" className="diagnostics">
          {error ? <p className="font-semibold text-red-200">{error}</p> : <>
            {firstConflict && <p className="font-semibold text-red-200">布局冲突 · {localizeDiagnostic(firstConflict)}</p>}
            {detailsCount > 1 ? <details key={revision}>
              <summary>{unverified && `${unverified} · `}诊断详情（{detailsCount} 条）</summary>
              <div className="diagnostics-list" role="region" aria-label="诊断详情" tabIndex={0}>
                {otherConflicts.map((message, i) => <p className="text-red-200" key={i}>{localizeDiagnostic(message)}</p>)}
                {notices.map((message, i) => <p key={i}>{localizeDiagnostic(message)}</p>)}
              </div>
            </details> : <>
              {unverified && <p>{unverified}</p>}
              {otherConflicts[0] && <p className="text-red-200">{localizeDiagnostic(otherConflicts[0])}</p>}
              {notices[0] && <p>{localizeDiagnostic(notices[0])}</p>}
            </>}
          </>}
        </div>}
      <div className="stage" key={revision} data-stale={!!status}>
        {plan && view === 'graph' &&
          <ReactFlowProvider><Graph plan={plan}/></ReactFlowProvider>}
        {view === 'layout' && blueprint && report && plan && <Layout blueprint={blueprint} report={report} plan={plan}/>}
        {plan && view === 'balance' && <Balance plan={plan}/>}
      </div>
    </Factory>
    {dialog && <DataDialog result={dialog === 'export' ? result : undefined} close={() => open(undefined)}/>}
  </>
}

createRoot(document.getElementById('root')!).render(<App />)
