import { Dialog, DialogBackdrop, DialogPanel, DialogTitle } from '@headlessui/react'
import {
  ArrowPathIcon, ArrowUturnLeftIcon, BeakerIcon, CheckIcon,
  LockClosedIcon, MagnifyingGlassIcon, SignalIcon, XMarkIcon,
} from '@heroicons/react/24/outline'
import { Background, Controls, Handle, MiniMap, Position, ReactFlow, ReactFlowProvider, useReactFlow,
  useStore, type Edge, type Node, type NodeProps } from '@xyflow/react'
import { useEffect, useMemo, useRef, useState } from 'react'
import type { ResearchNode } from './model'
import { activeNodes, matchesTech, ready, toggleTech, type ResearchSync } from './research'
import { controls } from './graph/Viewport'
import { ResearchModes } from './ResearchPicker'

const states = { start: '初始', done: '已完成', ongoing: '研究中', ready: '可选', locked: '需前置' }
const colors = { start: '#54cbb8', done: '#54cbb8', ongoing: '#efb959', ready: '#82c0f2', locked: '#4e6171' }
type Status = keyof typeof states
type Card = Node<{ node: ResearchNode; status: Status; focused: boolean; dim: boolean }, 'technology'>
const name = (n: ResearchNode) => n.name ?? n.id
const W = 168, H = 62

function TechCard({ data: { node, status, focused, dim } }: NodeProps<Card>) {
  return <button type="button" className="tech-card" data-status={status} data-focused={focused} data-dim={dim}
    title={name(node) + ' · ' + node.id}>
    <Handle type="target" position={Position.Left}/>
    {node.icon ? <img loading="lazy" src={node.icon} alt=""/> : <BeakerIcon className="size-7"/>}
    <span><b>{name(node)}</b><span>
      {status === 'done' || status === 'start' ? <CheckIcon/> : status === 'locked' ? <LockClosedIcon/> : <i/>}
      {states[status]}
    </span></span>
    <Handle type="source" position={Position.Right}/>
  </button>
}

const nodeTypes = { technology: TechCard }

function positions(nodes: ResearchNode[]) {
  // 新快照沿用游戏的网格。旧快照或合成图按前置深度排列。
  const map = new Map(nodes.map(n => [n.id, n]))
  const depths = new Map<string, number>()
  const rows = new Map<number, number>()
  function depth(id: string): number {
    if (!depths.has(id)) depths.set(id, 1 + Math.max(-1, ...(map.get(id)?.parents ?? []).map(depth)))
    return depths.get(id)!
  }
  return new Map(nodes.map(node => {
    if (node.grid) return [node.id, { x: node.grid[0] * 53, y: node.grid[1] * 22 }]
    const col = depth(node.id), row = rows.get(col) ?? 0
    rows.set(col, row+1)
    return [node.id, { x: col * 212, y: row * 88 }]
  }))
}

function ProgressSource({ sync, nodes }: { sync: ResearchSync; nodes: ResearchNode[] }) {
  if (sync.mode !== 'auto') return <div className="tech-source">
    <b>{sync.mode === 'initial' ? '已重置为初始科技' : '手动点选科技'}</b>
    <p>点击目标科技，自动补齐所需前置。取消一项科技时，会移除依赖它且不再满足条件的后续科技。</p>
  </div>
  const { progress, warning, reading, refresh } = sync
  const { live, save } = progress ?? {}
  const current = nodes.find(n => n.id === save?.current)
  const same = live && live.tick === save?.tick
  const date = live?.date.replace(/(\d+)-(\d+)-(\d+)/, '$1年$2月$3日')
  const timestamp = save && new Date(save.modified).toLocaleString('zh-CN', { hour12: false })
  return <div className="tech-source">
    <div className="tech-source-title"><SignalIcon className="size-4"/>
      <b>{live ? '游戏已连接' : reading ? '正在读取' : '游戏未连接'}</b>
      {live && <span title={'模拟步 ' + live.tick}>{live.paused ? '暂停' : '运行'} · {date}</span>}
      <button type="button" aria-label="刷新游戏进度" title="刷新游戏进度" disabled={reading}
        onClick={refresh}><ArrowPathIcon className={reading ? 'animate-spin' : ''}/></button>
    </div>
    {warning ? <p className="text-amber-300" role="status">{warning} {sync.completed.length ? '保留上次进度。' : '暂用初始科技。'}</p> : save ?
      <div className="tech-reading">
        <b title={save.world + ' / ' + save.name}>{save.world}</b>
        <span>存档已完成 {save.completed} / {save.total}　·　{save.version}</span>
        <span>{same ? '与当前游戏同一步' : live && '比当前游戏早 ' + (live.tick-save.tick) + ' 步'}</span>
        <span>{timestamp}</span>
        {current && <span className="text-amber-200">研究中 · {name(current)}</span>}
        {!!save.unmapped && <span>另有 {save.unmapped} 项未收录，未用于规划</span>}
      </div> : <p>正在按当前对局匹配存档…</p>}
    <small>每 10 秒检查当前局，科技在存盘后更新。</small>
  </div>
}

function Tree({ nodes, sync }: { nodes: ResearchNode[]; sync: ResearchSync }) {
  const { completed, progress, mode, manual } = sync
  const [query, setQuery] = useState('')
  const [focus, setFocus] = useState<string>()
  const [filter, setFilter] = useState('all')
  const [history, setHistory] = useState<string[][]>([])
  const [notice, setNotice] = useState('')
  const [sourcesOpen, setSourcesOpen] = useState(false)
  const { setCenter, getZoom, viewportInitialized } = useReactFlow()
  const width = useStore(s => s.width)
  const height = useStore(s => s.height)
  const viewport = useRef<string>()
  const centered = useRef<string>()
  const xy = useMemo(() => positions(nodes), [nodes])
  const active = useMemo(() => activeNodes(nodes, completed), [nodes, completed])
  const current = progress?.save?.current
  const ordered = useMemo(() => [...nodes].sort((a,b) =>
    xy.get(a.id)!.x - xy.get(b.id)!.x || xy.get(a.id)!.y - xy.get(b.id)!.y), [nodes, xy])
  const done = nodes.filter(n => active.has(n.id)).length
  const available = ordered.filter(n => !active.has(n.id) && ready(n, active))
  const target = ordered.find(n => n.id === current) ?? available[0] ?? ordered[0]
  const focused = nodes.find(n => n.id === focus) ?? target
  const search = query.trim().toLowerCase()
  const matches = ordered.filter(n => matchesTech(n, search) && (filter === 'all' ||
    (filter === 'done' ? active.has(n.id) : filter === 'ready' ? available.includes(n) : !active.has(n.id))))
  const matchIds = new Set(matches.map(n => n.id))
  function locate(id: string) {
    const p = xy.get(id)
    if (!p) return
    setFocus(id)
    void setCenter(p.x+W/2, p.y+H/2, { zoom: 1, duration: 240 })
  }
  useEffect(() => {
    const size = width + 'x' + height
    if (!viewportInitialized || !width || !height || viewport.current === size || nodes.length < 10) return
    const initial = !viewport.current
    viewport.current = size
    const p = xy.get(focused.id)!
    const x = initial ? Math.max(Math.min(355, width/2 - 18), p.x+W/2) : p.x+W/2
    void setCenter(x, p.y+H/2, { zoom: initial ? .92 : getZoom() })
  }, [viewportInitialized, nodes, xy, setCenter, getZoom, focused, width, height])
  useEffect(() => {
    if (mode === 'manual') {
      centered.current = undefined
      return
    }
    if (!viewportInitialized || !width || !height || centered.current === mode) return
    setHistory([])
    setFocus(undefined)
    setNotice('')
    if (mode === 'auto' && !progress?.save) return
    centered.current = mode
    if (nodes.length < 10) return
    const p = xy.get(mode === 'initial' ? ordered[0].id : target.id)!
    void setCenter(p.x+W/2, p.y+H/2, { zoom: 1, duration: 250 })
  }, [mode, progress?.save, viewportInitialized, width, height, setCenter, target, xy, ordered, nodes])
  function change(ids: string[], text: string) {
    setHistory(previous => [...previous.slice(-29), completed])
    manual(ids)
    setNotice(text)
  }
  function toggle(n: ResearchNode) {
    setFocus(n.id)
    if (n.initial) return
    const next = toggleTech(nodes, completed, n.id)
    const after = activeNodes(nodes, next)
    const diff = nodes.filter(x => after.has(x.id) !== active.has(x.id)).length
    change(next, (after.has(n.id) ? '已选中 ' : '已取消 ') + name(n) +
      (diff > 1 ? (after.has(n.id) ? '，补齐 ' : '，移除 ') + (diff-1) + (after.has(n.id) ? ' 项前置' : ' 项后继') : ''))
  }
  function status(n: ResearchNode): Status {
    return n.initial ? 'start' : n.id === current ? 'ongoing' : active.has(n.id) ? 'done' : ready(n, active) ? 'ready' : 'locked'
  }
  const cards: Card[] = nodes.map(node => ({
    id: node.id, type: 'technology', position: xy.get(node.id)!, width: W, height: H,
    ariaLabel: name(node) + ' · ' + states[status(node)],
    data: { node, status: status(node), focused: focused.id === node.id, dim: !matchIds.has(node.id) },
  }))
  const edges: Edge[] = nodes.flatMap(node => node.parents.map(parent => {
    const highlight = node.id === focused.id || parent === focused.id
    const built = active.has(parent) && active.has(node.id)
    return { id: parent + '>' + node.id, source: parent, target: node.id, type: 'smoothstep',
      selectable: false, focusable: false, style: { stroke: highlight ? '#ffca73' : built ? '#489b91' : '#425568',
        strokeWidth: highlight ? 2.8 : 1.5, strokeDasharray: node.any_parent ? '6 4' : undefined } }
  }))
  return <>
    <div className="tech-title">
      <BeakerIcon className="size-6 text-teal-300"/><DialogTitle>科技树</DialogTitle>
      <ResearchModes sync={sync}/>
      <div className="tech-total" title="按本机规则包中可点选的科技统计，存档的统计范围可能不同">
        <span>规划已解锁 {done} / {nodes.length}</span>
        <span className="tech-meter"><i style={{ width: 100*done/nodes.length + '%' }}/></span>
      </div>
      {mode === 'auto' && <button className="tech-mobile-sync" aria-expanded={sourcesOpen}
        onClick={() => setSourcesOpen(!sourcesOpen)}><SignalIcon/>游戏进度</button>}
      <button data-autofocus aria-label="关闭科技树" onClick={sync.close}><XMarkIcon className="size-6"/></button>
    </div>
    <div className="tech-content">
      <aside className="tech-aside" data-show={mode === 'auto' && sourcesOpen}>
        <ProgressSource sync={sync} nodes={nodes}/>
        <div className="tech-explorer">
          <label><MagnifyingGlassIcon className="size-4"/><input type="search" value={query}
            placeholder="搜索科技、设备或物料" aria-label="搜索科技树"
            onChange={e => setQuery(e.target.value)}
            onKeyDown={e => { if (e.key === 'Enter' && matches[0]) locate(matches[0].id) }}/></label>
          <div className="tech-filter">
            {Object.entries({ all: '全部', ready: '可选', done: '已完成', locked: '未完成' }).map(([id,label]) =>
              <button key={id} aria-pressed={filter === id} onClick={() => setFilter(id)}>{label}</button>)}
          </div>
          <div className="tech-results">
            {!matches.length && <p>没有匹配的科技</p>}
            {matches.map(n => <button key={n.id} data-current={n.id === focused.id} title={'定位 ' + name(n)}
              onClick={() => locate(n.id)} aria-label={'定位 ' + name(n)}>
              <i style={{ background: colors[status(n)] }}/><span>{name(n)}</span>
              {n.id === current ? <b>研究中</b> : active.has(n.id) ? <CheckIcon/> : !ready(n, active) && <LockClosedIcon/>}
            </button>)}
          </div>
        </div>
      </aside>
      <div className="tech-map">
        <nav>
          <button onClick={() => locate(target.id)}>{current ? '定位当前研究' : '定位可选科技'}</button>
          <button onClick={() => locate(ordered[0].id)}>起点</button>
          {ordered.filter(n => n.id.startsWith('ResearchResearchLab')).map(n =>
            <button key={n.id} onClick={() => locate(n.id)}>{name(n).replace('研究实验室', '实验室')}</button>)}
        </nav>
        <div className="min-h-0 relative">
          <ReactFlow<Card> nodes={cards} edges={edges} nodeTypes={nodeTypes} colorMode="dark"
            ariaLabelConfig={controls} minZoom={.085} maxZoom={1.65} fitView={nodes.length < 10}
            fitViewOptions={{maxZoom: 1.1, padding: .15}} nodesDraggable={false} nodesConnectable={false}
            elementsSelectable={false} nodesFocusable={false} deleteKeyCode={null} onNodeClick={(_, node) => toggle(node.data.node)}
            onNodeMouseMove={(e, node) => { if (!e.buttons && (e.movementX || e.movementY)) setFocus(node.id) }}>
            <Background gap={22} size={1.3} color="#314451"/>
            <MiniMap pannable zoomable ariaLabel="科技树缩略图" nodeColor={n => colors[(n as Card).data.status]}
              maskColor="#08131cb5" maskStrokeColor="#9ec9dc" maskStrokeWidth={3}/>
            <Controls showInteractive={false}/>
          </ReactFlow>
        </div>
        <div className="tech-inspect">
          <div><b>{name(focused)}</b><span style={{ color: colors[status(focused)] === colors.locked ? '#afbfd0' : colors[status(focused)] }}>{states[status(focused)]}</span>
            {focused.parents.length > 0 && <span>{focused.any_parent ? '任一前置' : '前置'}</span>}
            {focused.parents.map(k => <button key={k} onClick={() => locate(k)}>{nodes.find(n => n.id === k)?.name ?? k}</button>)}
          </div>
          <p title={focused.items?.join('、')}>{focused.items?.length ? '关联设备与物料　' + focused.items.join('、') : focused.id}</p>
        </div>
      </div>
    </div>
    <div className="tech-bottom">
      <p role="status">{notice || (mode === 'auto' ? '点选卡片会切换为手动进度，并自动补齐前置科技。' : '点选科技自动补齐前置，再点取消。拖动画布或滚轮缩放。')}</p>
      <button disabled={!history.length} onClick={() => {
        manual(history[history.length-1]); setHistory(history.slice(0,-1)); setNotice('已撤销上一步')
      }}><ArrowUturnLeftIcon/>撤销</button>
      <button className="action primary" onClick={sync.close}>完成</button>
    </div>
  </>
}

export function ResearchDialog({ nodes, sync }: { nodes: ResearchNode[]; sync: ResearchSync }) {
  return <Dialog open onClose={sync.close} className="tech-dialog">
    <DialogBackdrop className="fixed inset-0 bg-black/65"/>
    <DialogPanel className="tech-panel">
      <ReactFlowProvider><Tree nodes={nodes} sync={sync}/></ReactFlowProvider>
    </DialogPanel>
  </Dialog>
}
