import { useCallback, useEffect, useRef, useState } from 'react'
import { gameProgress, type GameProgress, type ResearchNode } from './model'

export function activeNodes(nodes: ResearchNode[], completed?: string[]) {
  const active = new Set(completed)
  for (const node of nodes) if (node.initial) active.add(node.id)
  return active
}

export function lockedPrototypes(nodes: ResearchNode[], completed?: string[]) {
  const active = activeNodes(nodes, completed)
  // 与规划器一致，同一原型由任意一项已完成的研究解锁即可。
  const locked = new Set(nodes.flatMap(node => node.unlocks ?? []))
  for (const node of nodes) {
    if (active.has(node.id)) for (const id of node.unlocks ?? []) locked.delete(id)
  }
  return locked
}

export function ready({ parents, any_parent }: ResearchNode, active: Set<string>) {
  const has = (id: string) => active.has(id)
  return !parents.length || (any_parent ? parents.some(has) : parents.every(has))
}

export function toggleTech(nodes: ResearchNode[], completed: string[], id: string) {
  const byId = new Map(nodes.map(n => [n.id, n]))
  const active = activeNodes(nodes, completed)
  if (byId.get(id)?.initial) return completed
  if (active.delete(id)) {
    // 另一条前置分支仍然满足条件时，保留后继。
    let size
    do {
      size = active.size
      for (const node of nodes) if (!node.initial && !ready(node, active)) active.delete(node.id)
    } while (active.size !== size)
    return completed.filter(key => active.has(key) && !byId.get(key)?.initial)
  }

  // 目录已在服务器验证为有向无环图。任选前置时优先补齐新增节点较少的一支。
  function add(key: string, into: Set<string>) {
    const node = byId.get(key)
    if (!node || into.has(key)) return
    if (node.any_parent && !ready(node, into)) {
      const branches = node.parents.map(p => {
        const branch = new Set(into)
        add(p, branch)
        return branch
      })
      for (const parent of branches.sort((a, b) => a.size - b.size)[0]) into.add(parent)
    } else if (!node.any_parent) {
      for (const p of node.parents) add(p, into)
    }
    into.add(key)
  }
  add(id, active)
  return [...active].filter(key => !byId.get(key)?.initial)
}

export function matchesTech(node: ResearchNode, search: string) {
  // 游戏里的“钢铁冶炼”等名称也可以用“炼钢”找到。
  const han = /^[\u3400-\u9fff]{2,}$/.test(search)
  return [node.id, node.name, ...(node.items ?? [])].some(text =>
    text && (text.toLowerCase().includes(search) || (han && [...search].every(c => text.includes(c)))))
}

export type ResearchMode = 'auto' | 'manual' | 'initial'

export function useResearchSync(initial: GameProgress | undefined, completed: string[] | undefined,
  apply: (ids: string[]) => void) {
  const [visible, setVisible] = useState(false)
  const [mode, setMode] = useState<ResearchMode>('auto')
  const [progress, setProgress] = useState(initial)
  const [reading, setReading] = useState(false)
  const pending = useRef<AbortController>()
  const latest = useRef({ completed, apply })
  latest.current = { completed, apply }

  const refresh = useCallback(async () => {
    if (pending.current) return
    const controller = new AbortController()
    pending.current = controller
    setReading(true)
    try {
      const data = await gameProgress(controller.signal)
      if (controller.signal.aborted) return
      setProgress(data)
      // 同步失败或只有游戏时钟跳动时保留已有方案。
      const next = data.save?.completed_tech
      const current = latest.current.completed
      if (next && (!current || current.length !== next.length || next.some(id => !current.includes(id)))) {
        latest.current.apply(next)
      }
    } catch (error) {
      if (!controller.signal.aborted) throw error
    } finally {
      if (!controller.signal.aborted) {
        pending.current = undefined
        setReading(false)
      }
    }
  }, [])

  useEffect(() => {
    if (!initial || mode !== 'auto') return
    function poll() {
      if (!document.hidden) void refresh()
    }
    const timer = window.setInterval(poll, 10000)
    document.addEventListener('visibilitychange', poll)
    return () => {
      window.clearInterval(timer)
      document.removeEventListener('visibilitychange', poll)
    }
  }, [mode, initial, refresh])
  useEffect(() => () => pending.current?.abort(), [])

  function choose(next: ResearchMode) {
    setMode(next)
    if (next === 'auto') {
      void refresh()
      return
    }
    // 手动接管时取消未结束的读盘，防止延迟返回的数据覆盖点选或重置。
    pending.current?.abort()
    pending.current = undefined
    setReading(false)
    setProgress(undefined)
    if (next === 'initial' && completed?.length) apply([])
    if (next === 'manual') setVisible(true)
  }

  function manual(ids: string[]) {
    choose('manual')
    apply(ids)
  }
  return { visible, open: () => setVisible(true), close: () => setVisible(false), mode, choose,
    progress, reading, warning: progress?.warning, refresh, manual, completed: completed ?? [] }
}

export type ResearchSync = ReturnType<typeof useResearchSync>
