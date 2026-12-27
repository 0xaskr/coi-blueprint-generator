import { useState } from 'react'
import type { ResearchNode } from './model'

function ready({ parents, any_parent }: ResearchNode, active: Set<string>) {
  const has = (id: string) => active.has(id)
  return !parents.length || (any_parent ? parents.some(has) : parents.every(has))
}

type Props = {
  nodes: ResearchNode[]
  completed?: string[]
  onChange: (ids?: string[]) => void
}

export default function ResearchPicker({ nodes, completed, onChange }: Props) {
  const [query, setQuery] = useState('')
  const active = new Set(completed)
  for (const node of nodes) if (node.initial) active.add(node.id)
  const search = query.trim().toLowerCase()
  const matches = nodes.filter(node => node.id.toLowerCase().includes(search))
  const mode = !completed ? '探索全部' : completed.length ? '手动 ' + completed.length + ' 项' : '仅初始'

  function toggle(id: string) {
    if (!active.has(id)) return onChange([...(completed ?? []), id])
    const remaining = new Set(active)
    remaining.delete(id)
    // 目录不保证按依赖顺序排列，逐轮移除失去前置的下游。
    let size
    do {
      size = remaining.size
      for (const node of nodes) {
        if (!node.initial && !ready(node, remaining)) remaining.delete(node.id)
      }
    } while (remaining.size !== size)
    onChange(completed?.filter(key => remaining.has(key)))
  }

  return <details className="min-w-0 rounded border border-gray-700 bg-gray-800 text-xs">
    <summary className="cursor-pointer px-2.5 py-2 hover:text-blue-300">
      科技进度 <span className="float-right text-teal-300">{mode}</span>
    </summary>
    <div className="grid gap-2 px-2.5 pb-2">
      <div className="flex gap-2">
        <button type="button" className="action grow" disabled={!completed}
          onClick={() => onChange(undefined)}>探索全部</button>
        <button type="button" className="action grow" disabled={completed?.length === 0}
          onClick={() => onChange([])}>仅初始</button>
      </div>
      <p className="text-gray-400">勾选已完成科技。取消时一并移除不再满足前置的科技。</p>
      <input type="search" aria-label="搜索科技 ID" placeholder="搜索科技 ID"
        className="w-full min-w-0 rounded border border-gray-600 bg-gray-900 p-2"
        value={query} onChange={e => setQuery(e.target.value)}
        onKeyDown={e => { if (e.key === 'Enter') e.preventDefault() }} />
      <div className="max-h-48 overflow-y-auto">
        {!matches.length && <p className="text-gray-400">没有匹配的科技</p>}
        {matches.map(node => {
          const locked = !node.initial && !ready(node, active)
          return <label key={node.id} className="flex items-start gap-2 py-1.5 break-all hover:bg-gray-700">
            <input type="checkbox" className="mt-0.5 shrink-0 accent-teal-500" aria-label={node.id}
              checked={active.has(node.id)} disabled={node.initial || locked} onChange={() => toggle(node.id)} />
            <span>{node.id}{node.initial && ' · 初始'}
              {locked && <span className="block text-gray-400">
                还需{node.any_parent ? '任一' : '全部'}前置　{node.parents.filter(id => !active.has(id)).join('、')}
              </span>}
            </span>
          </label>
        })}
      </div>
    </div>
  </details>
}
