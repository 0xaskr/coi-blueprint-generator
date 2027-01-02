import { ArrowPathIcon, CursorArrowRaysIcon, SignalIcon } from '@heroicons/react/24/outline'
import type { ResearchNode } from './model'
import { activeNodes, type ResearchSync } from './research'

const modes = [
  ['auto', '自动同步', SignalIcon],
  ['manual', '手动点选', CursorArrowRaysIcon],
  ['initial', '重置为初始科技', ArrowPathIcon],
] as const

export function ResearchModes({ sync }: { sync: ResearchSync }) {
  return <div role="group" aria-label="科技进度" className="tech-modes">
    {modes.map(([mode, label, Icon]) =>
      <button key={mode} type="button" aria-pressed={sync.mode === mode} onClick={() => sync.choose(mode)}>
        <Icon/>{label}
      </button>)}
  </div>
}

export default function ResearchPicker({ nodes, sync }: { nodes: ResearchNode[]; sync: ResearchSync }) {
  const active = activeNodes(nodes, sync.completed)
  const count = nodes.filter(n => active.has(n.id)).length
  const save = sync.progress?.save
  const summary = sync.mode === 'initial' ? '仅初始科技' : sync.mode === 'manual' ? '手动进度'
    : save ? save.world : sync.warning ? '等待游戏同步' : '正在同步…'
  return <div className="tech-picker" aria-hidden={sync.visible}>
    <ResearchModes sync={sync}/>
    <button type="button" aria-label="打开科技树" onClick={sync.open} className="tech-quick">
      <span className={'truncate ' + (sync.warning ? 'text-amber-300' : '')} title={sync.warning ?? summary}>{summary}</span>
      <span>{count} / {nodes.length}　查看科技树 ›</span>
      <span className="tech-meter"><i style={{ width: 100*count/nodes.length + '%' }}/></span>
    </button>
  </div>
}
