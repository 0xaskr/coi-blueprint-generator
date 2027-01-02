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
import { BlueprintMark } from './Icons'
import { ResearchDialog } from './ResearchDialog'
import { useResearchSync } from './research'
import {
  exportableCode, gameProgress, loadDraft, localizeDiagnostic, quickExamples, recipeInfo, saveDraft, setCatalog, solve,
  type Catalog, type GameProgress, type Settings, type Result,
} from './model'

type WorkspaceProps = { catalog: Catalog; defaults: Settings; initialProgress?: GameProgress }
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
    loadCatalog(controller.signal).then(async catalog => {
      if (controller.signal.aborted) return
      const defaults = setCatalog(catalog)
      let initialProgress: GameProgress | undefined
      if (catalog.technology?.available && catalog.technology.nodes?.length) {
        // 首次求解也必须使用当前科技。暂时无匹配存盘时仅开放开局科技。
        initialProgress = await gameProgress(controller.signal)
        defaults.completedTech = initialProgress.save?.completed_tech ?? []
      }
      if (!controller.signal.aborted) setWorkspace({ catalog, defaults, initialProgress })
    }).catch(e => {
      if (!controller.signal.aborted) setError(e instanceof Error ? e.message : '无法读取本地物料目录')
    })
    return () => controller.abort()
  }, [attempt])

  if (workspace) return <Workspace {...workspace} />
  return <main className="m-auto grid gap-4 max-w-lg p-5">
    <h1 className="flex items-center gap-2 text-lg font-semibold"><BlueprintMark /> COI 蓝图规划器</h1>
    {error ? <>
      <div role="alert" className="grid gap-2">
        <h2>{coi ? 'COI 规则包加载失败' : '合成示例加载失败'}</h2>
        <p className="text-amber-300 break-all">{error}</p>
        <p className="text-gray-300">请检查本地服务和规则包配置，修复后重试。</p>
      </div>
      <button className="action primary" onClick={() => { setError(''); setAttempt(n => n + 1) }}>重试加载</button>
    </> : <p role="status">正在加载{coi ? ' COI 规则包与科技进度' : '合成示例'}…</p>}
  </main>
}

function Calculation({ cancel }: { cancel: () => void }) {
  const [seconds, setSeconds] = useState(0)
  useEffect(() => {
    const start = performance.now()
    const timer = setInterval(() => setSeconds(Math.floor((performance.now() - start) / 1000)), 1000)
    return () => clearInterval(timer)
  }, [])
  if (!seconds) return null
  return <div className="calculation">
    <span className="size-4 rounded-full border-2 border-teal-300 border-t-transparent motion-safe:animate-spin"/>
    已计算 {seconds} 秒
    <button className="text-teal-300" onClick={cancel} title="停止等待结果，本地计算可能继续执行">取消等待</button>
  </div>
}

function Workspace({ catalog, defaults, initialProgress }: WorkspaceProps) {
  const [draft] = useState(() => loadDraft(catalog, defaults))
  const [settings, setSettings] = useState(draft ?? defaults)
  const [saveFailed, setSaveFailed] = useState(false)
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

  function edit(next: Settings) {
    setSettings(next)
    setSaveFailed(!saveDraft(catalog, next))
  }

  function invalidate() {
    pending.current?.abort()
    setStale(true)
    setBusy(false)
    setError('')
  }

  const research = useResearchSync(initialProgress, settings.completedTech, completedTech => {
    invalidate()
    setSettings(current => ({ ...current, completedTech }))
  })
  const nodes = catalog.technology?.available && catalog.technology.nodes

  const run = useCallback(async (config: Settings, mode: 'plan' | 'generate', example = false) => {
    pending.current?.abort()
    const controller = new AbortController()
    pending.current = controller
    setBusy(true)
    setError('')
    try {
      let next = await solve(config, mode, controller.signal)
      if (controller.signal.aborted) return
      // 仅在没有草稿或主动恢复示例时尝试备选示例。
      if (example && config.completedTech && !next.plan?.feasible) {
        for (const { target, supply } of quickExamples()) {
          if (config.targets.some(row => row.id === target.id)) continue
          const alternative = { ...config, targets: [target], supply }
          const result = await solve(alternative, mode, controller.signal)
          if (controller.signal.aborted) return
          if (!result.plan?.feasible || !result.report?.valid) continue
          setSettings(alternative)
          next = result
          break
        }
      }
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
    void run(draft ?? defaults, 'generate', !draft)
    return () => pending.current?.abort()
  }, [defaults, draft, run])

  useEffect(() => {
    const desktop = window.matchMedia('(min-width: 48rem)')
    const resize = () => setExpanded(desktop.matches)
    desktop.addEventListener('change', resize)
    return () => desktop.removeEventListener('change', resize)
  }, [])

  const { plan, blueprint, report, footprint, surface } = result ?? {}
  const [firstConflict, ...otherConflicts] = issues(report)
  const notices = [...(result?.blueprint_code_diagnostics ?? []), ...(plan?.diagnostics ?? [])]
  const blocked = blueprint?.metadata?.layout_mode === 'native_preview'
  const reason = blocked ? notices.shift() : undefined
  const nativeRates = !!plan?.recipe_runs.length &&
    plan.recipe_runs.every(run => recipeInfo(run.recipe_id)?.rate_source === 'prototype_snapshot')
  const unverified = [
    blocked && '未生成游戏蓝图码',
    result?.blueprint_code && '游戏兼容性尚未核验',
    catalog.version && !nativeRates && !catalog.version.community_build_verified && '社区数据构建未核验',
  ].filter(Boolean).join(' · ')
  const detailsCount = otherConflicts.length + notices.length
  const status = busy ? '正在计算…' : error ? '计算失败' : stale ? '结果已过期' : ''

  return <>
    <ZoneHeader catalog={catalog} toggle={toggle} disabled={!result || !!status} code={exportableCode(result)}
      open={open} research={nodes && nodes.length ? research : undefined}/>
    {nodes && research.visible && <ResearchDialog nodes={nodes} sync={research}/>}
    <Factory expanded={expanded} toggle={toggle}
      sidebar={<Sidebar settings={settings} plan={status ? undefined : plan} busy={busy} sync={research}
        error={error} saveFailed={saveFailed}
        onEdit={change => { invalidate(); edit({ ...settings, ...change }) }}
        onCancel={invalidate} onRun={mode => run(settings, mode)}
        onExample={example => { edit(example); void run(example, 'generate') }}
        onReset={() => {
          const next = { ...defaults, completedTech: settings.completedTech }
          setSaveFailed(!saveDraft(catalog, null))
          setSettings(next)
          void run(next, 'generate', true)
        }} />}>
      <FactoryControls view={view} setView={setView} result={result} status={status} />
      <div className="stage" key={revision} data-stale={!!status}>
        {busy && <Calculation cancel={invalidate} />}
        {plan && view === 'graph' &&
          <ReactFlowProvider><Graph plan={plan}/></ReactFlowProvider>}
        {view === 'layout' && blueprint && report && plan &&
          <Layout blueprint={blueprint} report={report} plan={plan} footprint={footprint} surface={surface}
            storageLogistics={result?.storage_logistics}/>}
        {plan && view === 'balance' && <Balance plan={plan}/>}
      </div>
      {(error || !status && (firstConflict || reason || detailsCount || unverified)) &&
        <div role="alert" className="diagnostics">
          {error ? <p className="font-semibold text-red-200">{error}</p> : <>
            {firstConflict && <p className="font-semibold text-red-200">布局冲突 · {localizeDiagnostic(firstConflict)}</p>}
            {reason && <p className="font-semibold text-amber-200">{localizeDiagnostic(reason)}</p>}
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
    </Factory>
    {dialog && <DataDialog result={dialog === 'export' ? result : undefined} close={() => open(undefined)}/>}
  </>
}

createRoot(document.getElementById('root')!).render(<App />)
