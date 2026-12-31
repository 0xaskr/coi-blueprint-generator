import type { Blueprint, Point } from './model'

export type PlotPoint = { x: number; y: number; z?: number }
type Span = { level: number; points: PlotPoint[] }
type Transition = { x: number; y: number; from: number; to: number }

export function lineLevels(blueprint: Blueprint) {
  const levels = new Set([0])
  let height = blueprint.height ?? 1
  for (const line of blueprint.connections) {
    for (let i = 0; i < line.path.length; i++) {
      const [x, y, z = 0] = line.path[i]
      height = Math.max(height, z + 1)
      const previous = line.path[i - 1]
      if (previous && (previous[0] !== x || previous[1] !== y)) levels.add(Math.max(z, previous[2] ?? 0))
    }
  }
  return { levels: [...levels].sort((a, b) => a - b), height }
}

// 分开投影各层，隐藏高架时不能在地面留下同一段线。
export function projectRoute(path: Point[], center: number) {
  const points = path.map(([x, y, z = 0]) => ({ x: x + center, y: y + center, z }))
  const spans: Span[] = []
  const transitions: Transition[] = []
  for (let i = 1; i < points.length; i++) {
    const a = points[i - 1], b = points[i]
    if (a.z !== b.z) {
      const { x, y } = a.z < b.z ? a : b
      const last = transitions.at(-1)
      // 同一格逐层升降时只画一个标记，保留完整的起止层。
      if (last && last.x === x && last.y === y && last.to === a.z && (last.to > last.from) === (b.z > a.z)) {
        last.to = b.z
      } else {
        transitions.push({ x, y, from: a.z, to: b.z })
      }
    }
    if (a.x === b.x && a.y === b.y) continue
    const level = Math.max(a.z, b.z)
    const last = spans.at(-1)
    if (last?.level === level && last.points.at(-1) === a) last.points.push(b)
    else spans.push({ level, points: [a, b] })
  }
  return { points, spans, transitions }
}
