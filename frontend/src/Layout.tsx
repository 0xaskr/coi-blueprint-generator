import { Background, Controls, ReactFlow, useNodesState, type Node, type NodeProps } from '@xyflow/react'
import { XMarkIcon } from '@heroicons/react/24/outline'
import { color, MachineBadge } from './Icons'
import { controls, Viewport } from './graph/Viewport'
import { fmt, machine, machineIcon, materialName, productIcon, type Blueprint, type Entity, type Plan, type Report } from './model'

type Port = NonNullable<Entity['ports']>[number]
type Point2 = { x: number; y: number }
const sides = ['top', 'right', 'bottom', 'left'] as const

type VisualPort = {
  key: string
  entity: Entity
  connected: boolean
  material: string
  input: boolean
  side: typeof sides[number]
  x: number
  y: number
}

type Terminal = {
  key: string
  material: string
  flow: number
  input: boolean
  x: number
  y: number
  width: number
  height: number
}

type VisualWire = {
  id: string
  material: string
  flow: number
  points: Point2[]
  kind: 'internal' | 'external'
  invalid?: boolean
}

type PlotData = {
  blueprint: Blueprint
  plan: Plan
  report: Report
  selected?: Entity
  pick: (entity?: Entity) => void
}

type Plot = Node<PlotData, 'plot'>

const EPSILON = 1e-6
const TERMINAL_WIDTH = 7.5
const TERMINAL_HEIGHT = 1.7
const TERMINAL_GAP = 1.5
const TERMINAL_ROW_HEIGHT = TERMINAL_HEIGHT + .45

function entitySize(entity: Entity) {
  const rotated = (entity.rotation ?? 0) % 2
  return {
    width: rotated ? entity.length : entity.width,
    height: rotated ? entity.width : entity.length,
  }
}

function blueprintBounds(blueprint: Blueprint) {
  if (!blueprint.entities.length) return { left: 0, top: 0, right: blueprint.width, bottom: blueprint.length }
  let left = Infinity
  let top = Infinity
  let right = -Infinity
  let bottom = -Infinity
  for (const entity of blueprint.entities) {
    const [x, y] = entity.position
    const size = entitySize(entity)
    left = Math.min(left, x)
    top = Math.min(top, y)
    right = Math.max(right, x + size.width)
    bottom = Math.max(bottom, y + size.height)
  }
  return { left, top, right, bottom }
}

function isInputPort(port: Port) {
  return port.id.startsWith('in:') || !port.id.startsWith('out:') && port.direction === 3
}

function portMaterial(port: Port) {
  return port.material || port.id.replace(/^(in:|out:)/, '').split('@')[0]
}

function portBaseId(id: string) {
  return id.split('@', 1)[0]
}

function worldPort(entity: Entity, port: Port, fraction: number) {
  let { width, length } = entity
  let direction = port.direction ?? (isInputPort(port) ? 3 : 1)
  // 旧蓝图没有偏移时，才按同侧端口顺序分布。
  let [x, y] = port.offset ?? [
    direction === 1 ? width : direction === 3 ? 0 : width * fraction,
    direction === 2 ? length : direction === 0 ? 0 : length * fraction,
  ]
  // 与内部几何校验一致，先镜像，再绕占格边界按四分之一圈旋转。
  if (entity.mirror) {
    x = width - x
    direction = (4 - direction) % 4
  }
  const turns = ((entity.rotation ?? 0) % 4 + 4) % 4
  for (let i = 0; i < turns; i++) {
    [x, y, width, length] = [length - y, x, length, width]
  }
  return { x: entity.position[0] + x, y: entity.position[1] + y, side: sides[(direction + turns) % 4] }
}

function machineRun(entity: Entity, plan: Plan) {
  return plan.recipe_runs.find(run => run.recipe_id === entity.recipe && run.machine_id === entity.prototype)
}

function entityRate(entity: Entity, material: string, input: boolean, plan: Plan) {
  const run = machineRun(entity, plan)
  if (!run) return 0
  const rates = input ? run.input_rates : run.output_rates
  return (rates[material] ?? 0) / Math.max(1, run.machine_count)
}

function collectPorts(blueprint: Blueprint) {
  const connected = new Set<string>()
  for (const line of blueprint.connections) {
    if (line.source_port) connected.add(`${line.source_entity}:${line.source_port}`)
    if (line.target_port) connected.add(`${line.target_entity}:${line.target_port}`)
  }

  const ports: VisualPort[] = []
  for (const entity of blueprint.entities) {
    // @编号只是同一端口的线路别名，朝向以线路实际引用的端口为准。
    const unique = new Map<string, Port>()
    for (const port of entity.ports ?? []) {
      const id = portBaseId(port.id)
      const previous = unique.get(id)
      if (!previous || connected.has(`${entity.id}:${port.id}`)) {
        unique.set(id, { ...port, offset: port.offset ?? previous?.offset })
      }
    }
    const all = [...unique.values()]
    for (const [id, port] of unique) {
      const material = portMaterial(port)
      if (!material) continue
      const sameSide = all.filter(p => p.direction === port.direction)
      const fraction = (sameSide.indexOf(port) + 1) / (sameSide.length + 1)
      ports.push({
        key: `${entity.id}:${id}`,
        entity,
        material,
        input: isInputPort(port),
        connected: connected.has(`${entity.id}:${port.id}`),
        ...worldPort(entity, port, fraction),
      })
    }
  }
  return ports
}

function averagePortY(ports: VisualPort[], material: string, input: boolean) {
  const matches = ports.filter(port => port.material === material && port.input === input)
  return matches.length ? matches.reduce((total, port) => total + port.y, 0) / matches.length : 1.5
}

function makeTerminals(
  rates: Record<string, number>,
  input: boolean,
  ports: VisualPort[],
  anchors: { left: number; right: number },
): Terminal[] {
  let nextY = .65
  return Object.entries(rates)
    .filter(([, flow]) => flow > EPSILON)
    .map(([material, flow]) => ({ material, flow, portY: averagePortY(ports, material, input) }))
    .sort((a, b) => a.portY - b.portY)
    .map(({ material, flow, portY }) => {
      const y = Math.max(portY - TERMINAL_HEIGHT / 2, nextY)
      nextY = y + TERMINAL_ROW_HEIGHT
      return {
        key: `${input ? 'input' : 'output'}:${material}`,
        material,
        flow,
        input,
        x: input ? anchors.left : anchors.right,
        y,
        width: TERMINAL_WIDTH,
        height: TERMINAL_HEIGHT,
      }
    })
}

function terminalWires(
  terminal: Terminal,
  ports: VisualPort[],
  blueprint: Blueprint,
  plan: Plan,
): VisualWire[] {
  const matches = ports.filter(port => port.material === terminal.material && port.input === terminal.input)
  const byEntity = new Map<string, VisualPort[]>()
  for (const port of matches) byEntity.set(port.entity.id, [...(byEntity.get(port.entity.id) ?? []), port])
  let remaining = terminal.flow
  const wires: VisualWire[] = []
  for (const group of byEntity.values()) {
    if (remaining <= EPSILON) break
    const entity = group[0].entity
    const internal = blueprint.connections
      .filter(line => line.material === terminal.material &&
        (terminal.input ? line.target_entity : line.source_entity) === entity.id)
      .reduce((total, line) => total + (line.flow ?? 0), 0)
    const available = Math.max(0, entityRate(entity, terminal.material, terminal.input, plan) - internal)
    const flow = Math.min(remaining, available)
    if (flow <= EPSILON) continue
    const port = group.find(visual => !visual.connected) ?? group[0]
    const terminalPoint = {
      x: terminal.input ? terminal.x + terminal.width : terminal.x,
      y: terminal.y + terminal.height / 2,
    }
    const bendX = terminal.input ? port.x - 1.2 : port.x + 1.2
    const points = terminal.input
      ? [terminalPoint, { x: bendX, y: terminalPoint.y }, { x: bendX, y: port.y }, { x: port.x, y: port.y }]
      : [{ x: port.x, y: port.y }, { x: bendX, y: port.y }, { x: bendX, y: terminalPoint.y }, terminalPoint]
    wires.push({
      id: `${terminal.key}:${entity.id}`,
      material: terminal.material,
      flow,
      kind: 'external',
      points,
    })
    remaining -= flow
  }
  return wires
}

function internalWires(blueprint: Blueprint, report: Report): VisualWire[] {
  const invalid = new Set(report.issues.flatMap(issue => issue.connection_id ? [issue.connection_id] : []))
  return blueprint.connections.filter(line => line.path.length > 1).map(line => ({
    id: line.id,
    material: line.material ?? '',
    flow: line.flow ?? 0,
    points: line.path.map(([x, y]) => ({ x, y })),
    kind: 'internal',
    invalid: invalid.has(line.id),
  }))
}

function hash(value: string) {
  let result = 0
  for (const character of value) result = (result * 31 + character.charCodeAt(0)) >>> 0
  return result.toString(36)
}

function markerId(material: string) {
  return `blueprint-arrow-${hash(material)}`
}

function labelPoint(points: Point2[]): Point2 {
  if (points.length < 2) return points[0] ?? { x: 0, y: 0 }
  let total = 0
  const lengths = points.slice(1).map((point, index) => {
    const previous = points[index]
    const length = Math.hypot(point.x - previous.x, point.y - previous.y)
    total += length
    return length
  })
  let distance = total / 2
  for (let index = 0; index < lengths.length; index += 1) {
    const length = lengths[index]
    if (distance <= length) {
      const start = points[index]
      const end = points[index + 1]
      const ratio = length ? distance / length : 0
      return { x: start.x + (end.x - start.x) * ratio, y: start.y + (end.y - start.y) * ratio }
    }
    distance -= length
  }
  return points.at(-1) ?? { x: 0, y: 0 }
}

function linePoints(points: Point2[]) {
  return points.map(point => `${point.x},${point.y}`).join(' ')
}

function PlotView({ data: { blueprint, plan, report, selected, pick } }: NodeProps<Plot>) {
  const { width, length, connections, entities } = blueprint
  const ports = collectPorts(blueprint)
  const bounds = blueprintBounds(blueprint)
  const terminalAnchors = {
    left: bounds.left - TERMINAL_WIDTH - TERMINAL_GAP,
    right: bounds.right + TERMINAL_GAP,
  }
  const terminals = [
    ...makeTerminals(plan.external_inputs, true, ports, terminalAnchors),
    ...makeTerminals(plan.net_outputs, false, ports, terminalAnchors),
  ]
  const wires = [
    ...terminals.flatMap(terminal => terminalWires(terminal, ports, blueprint, plan)),
    ...internalWires(blueprint, report),
  ]
  const invalidEntities = new Set(report.issues.flatMap(issue => issue.entity_id ? [issue.entity_id] : []))
  const materials = [...new Set(wires.filter(wire => wire.kind === 'internal').map(wire => wire.material))]
  const terminalBottom = terminals.reduce((bottom, terminal) => Math.max(bottom, terminal.y + terminal.height), bounds.bottom)
  const canvas = {
    left: terminalAnchors.left - TERMINAL_GAP,
    top: Math.min(0, bounds.top - 2),
    right: terminalAnchors.right + TERMINAL_WIDTH + TERMINAL_GAP,
    bottom: terminalBottom + 2.5,
  }
  const viewWidth = canvas.right - canvas.left
  const viewHeight = canvas.bottom - canvas.top

  return <svg className="block overflow-visible" viewBox={`${canvas.left} ${canvas.top} ${viewWidth} ${viewHeight}`} width="100%" height="100%">
    <defs>
      <pattern id="blueprint-grid" width="1" height="1" patternUnits="userSpaceOnUse">
        <path d="M 0 1 V 0 H 1" stroke="#344b5d" strokeWidth=".045" fill="none"/>
      </pattern>
      <filter id="blueprint-shadow" x="-30%" y="-30%" width="160%" height="160%">
        <feDropShadow dx="0" dy=".16" stdDeviation=".16" floodColor="#02070b" floodOpacity=".8"/>
      </filter>
      {materials.map(material => <marker key={material} id={markerId(material)} markerWidth=".8" markerHeight=".8" refX=".67" refY=".4" orient="auto" markerUnits="userSpaceOnUse">
        <path d="M0,0 L.8,.4 L0,.8 Z" fill={color(material)}/>
      </marker>)}
    </defs>
    <rect x={canvas.left} y={canvas.top} width={viewWidth} height={viewHeight} fill="#0d171f"/>
    <rect x="0" y="0" width={width} height={length} fill="#142430"/>
    <rect x="0" y="0" width={width} height={length} fill="url(#blueprint-grid)"/>
    <rect x="-.18" y="-.18" width={width + .36} height={length + .36} rx=".18" fill="none" stroke="#6ca5c7" strokeWidth=".12"/>
    <rect x={bounds.left - .35} y={bounds.top - .35} width={bounds.right - bounds.left + .7} height={bounds.bottom - bounds.top + .7}
      rx=".2" fill="none" stroke="#45687e" strokeWidth=".07" strokeDasharray=".35 .25"/>
    <text x={canvas.left + 1} y={canvas.top + .8} fontSize=".6" fill="#88a9bc" letterSpacing=".05em">蓝图内部布局 · 设备与物流</text>

    {wires.map(wire => {
      const point = labelPoint(wire.points)
      const lineColor = wire.invalid ? '#ff6b6b' : color(wire.material)
      const name = materialName(wire.material)
      const labelWidth = Math.max(4.1, Math.min(10, name.length * .48 + 2.8))
      const internal = wire.kind === 'internal'
      return <g key={wire.id} className="blueprint-wire" data-kind={wire.kind} pointerEvents="stroke">
        <title>{`${internal ? wire.id : '外接示意'} · ${name} · ${fmt(wire.flow)} / 分钟`}</title>
        {internal && <polyline points={linePoints(wire.points)} fill="none" stroke="#061016" strokeWidth=".38" strokeLinecap="round" strokeLinejoin="round"/>}
        <polyline points={linePoints(wire.points)} fill="none" stroke={lineColor} strokeWidth={internal ? .18 : .12}
          strokeDasharray={internal ? undefined : '.4 .3'} strokeLinecap="round" strokeLinejoin="round"
          markerEnd={internal && !wire.invalid ? `url(#${markerId(wire.material)})` : undefined}/>
        {internal && <g transform={`translate(${point.x} ${point.y})`} pointerEvents="none">
          <rect x={-labelWidth / 2} y="-.56" width={labelWidth} height="1.12" rx=".18" fill="#0a141c" fillOpacity=".94" stroke={lineColor} strokeWidth=".06"/>
          <text y="-.08" textAnchor="middle" fontSize=".46" fill="#eef7fb">{name}</text>
          <text y=".38" textAnchor="middle" fontSize=".38" fill={lineColor}>{fmt(wire.flow)} / 分</text>
        </g>}
      </g>
    })}

    {terminals.map(terminal => {
      const lineColor = color(terminal.material)
      const icon = productIcon(terminal.material)
      return <g key={terminal.key} className="blueprint-terminal" filter="url(#blueprint-shadow)">
        <rect x={terminal.x} y={terminal.y} width={terminal.width} height={terminal.height} rx=".2" fill="#1b2f3d" stroke={lineColor} strokeWidth=".1"/>
        <rect x={terminal.x} y={terminal.y} width=".15" height={terminal.height} rx=".08" fill={lineColor}/>
        {icon
          ? <image href={icon} x={terminal.x + .35} y={terminal.y + .3} width="1.1" height="1.1" preserveAspectRatio="xMidYMid meet"/>
          : <circle cx={terminal.x + .9} cy={terminal.y + .85} r=".38" fill={lineColor} stroke="#071018" strokeWidth=".1"/>}
        <text x={terminal.x + 1.7} y={terminal.y + .5} fontSize=".48" fill="#9db5c3">{terminal.input ? '外部供应' : '净输出'}</text>
        <text x={terminal.x + 1.7} y={terminal.y + 1.1} fontSize=".62" fill="#f4f8fa">{materialName(terminal.material)}</text>
        <text x={terminal.x + terminal.width - .35} y={terminal.y + 1.1} textAnchor="end" fontSize=".5" fill={lineColor}>{fmt(terminal.flow)} / 分</text>
      </g>
    })}

    {entities.map((entity, index) => {
      const [x, y] = entity.position
      const { width: entityWidth, height: entityHeight } = entitySize(entity)
      const run = machineRun(entity, plan)
      const output = run ? Object.keys(run.output_rates).map(materialName).join(' · ') : entity.recipe ?? ''
      const name = machine(entity.prototype)?.name ?? entity.prototype
      const primaryMaterial = run ? Object.keys(run.output_rates)[0] : ports.find(port => port.entity.id === entity.id && !port.input)?.material
      const accent = invalidEntities.has(entity.id) ? '#ff6b6b' : color(primaryMaterial ?? entity.prototype)
      const icon = machineIcon(entity.prototype)
      const nameSize = Math.min(.88, Math.max(.58, entityWidth / 15), entityHeight * .5)
      return <g key={entity.id} transform={`translate(${x} ${y})`} tabIndex={0} role="button"
        className="pointer-events-auto cursor-pointer hover:brightness-125" aria-label={`${name} ${index + 1}`}
        onClick={() => pick(entity)} onKeyDown={event => {
          if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault()
            pick(entity)
          }
        }}>
        <title>{`${name} ${index + 1} · ${x}, ${y} · ${entityWidth} × ${entityHeight} 格`}</title>
        <rect width={entityWidth} height={entityHeight} rx=".2" fill="#1e3546" stroke={selected === entity ? '#ffffff' : invalidEntities.has(entity.id) ? '#ff6b6b' : '#57778d'} strokeWidth={selected === entity ? '.2' : '.1'} filter="url(#blueprint-shadow)"/>
        <rect x=".08" y=".08" width={Math.max(0, entityWidth - .16)} height=".15" rx=".06" fill={accent}/>
        <rect x=".34" y=".38" width=".62" height=".62" rx=".14" fill={accent}/>
        <text x=".65" y=".82" textAnchor="middle" fontSize=".38" fill="#071018" fontWeight="700">{index + 1}</text>
        {icon && entityWidth >= 3 && entityHeight >= 2
          ? <><rect x={entityWidth - 3.45} y=".28" width="3.1" height="2.62" rx=".16" fill="#10212d" stroke="#496d81" strokeWidth=".05"/>
            <image href={icon} x={entityWidth - 3.35} y=".35" width="2.9" height="2.45" preserveAspectRatio="xMidYMid meet"/></>
          : null}
        {entityWidth > 1 && <text x="1.22" y={Math.min(1.14, entityHeight - .18)} fontSize={nameSize} fill="#f4f8fb" fontWeight="600">{name}</text>}
        {entityHeight >= 2.2 && <>
          <text x="1.22" y="1.76" fontSize=".48" fill="#9eb6c4">{output || '无产出信息'} · 利用率 {fmt(run?.utilization ?? 0)}×</text>
          <text x=".45" y={entityHeight - .42} fontSize=".48" fill={accent}>占地 {entityWidth} × {entityHeight} 格</text>
        </>}
      </g>
    })}

    {ports.map(port => {
      const accent = color(port.material)
      const lineStart = port.side === 'left' ? port.x - .35 : port.side === 'right' ? port.x + .35 : port.x
      const lineEnd = port.side === 'left' ? port.x : port.side === 'right' ? port.x : port.y
      return <g key={port.key} className="blueprint-port" pointerEvents="none">
        {(port.side === 'left' || port.side === 'right') && <line x1={lineStart} y1={port.y} x2={lineEnd} y2={port.y} stroke={accent} strokeWidth=".1"/>}
        {(port.side === 'top' || port.side === 'bottom') && <line x1={port.x} y1={port.side === 'top' ? port.y - .35 : port.y} x2={port.x} y2={port.side === 'top' ? port.y : port.y + .35} stroke={accent} strokeWidth=".1"/>}
        <circle cx={port.x} cy={port.y} r=".2" fill={accent} stroke="#071018" strokeWidth=".09"/>
        <circle cx={port.x} cy={port.y} r=".055" fill="#f8fbfd"/>
        <title>{`${port.input ? '输入' : '输出'} · ${materialName(port.material)}`}</title>
      </g>
    })}
  </svg>
}

const nodeTypes = { plot: PlotView }

function Inspector({ blueprint, plan, selected, pick }: {
  blueprint: Blueprint
  plan: Plan
  selected: Entity
  pick: (entity?: Entity) => void
}) {
  const index = blueprint.entities.indexOf(selected)
  const run = machineRun(selected, plan)
  const name = machine(selected.prototype)?.name ?? selected.prototype
  const { width, height } = entitySize(selected)
  const portCount = new Set(selected.ports?.map(port => portBaseId(port.id))).size
  const rows = [
    ...Object.entries(run?.input_rates ?? {}).map(([material, flow]) => ({ direction: '接收', material, flow: flow / Math.max(1, run?.machine_count ?? 1) })),
    ...Object.entries(run?.output_rates ?? {}).map(([material, flow]) => ({ direction: '送出', material, flow: flow / Math.max(1, run?.machine_count ?? 1) })),
  ]
  return <aside className="inspector blueprint-inspector">
    <button className="float-right" onClick={() => pick(undefined)} aria-label="关闭设备详情">
      <XMarkIcon className="size-5" /></button>
    <div className="flex items-center gap-3 mb-2">
      <MachineBadge id={selected.prototype} size={58} />
      <div><h2>{name} #{index + 1}</h2><p className="text-xs text-gray-400">{selected.recipe ?? '内部蓝图设备'}</p></div>
    </div>
    <p>坐标 ({selected.position.join(', ')}) · 占地 {width} × {height} 格</p>
    <p>旋转 {selected.rotation ?? 0}{selected.mirror && ' · 镜像'} · 端口 {portCount} 个</p>
    <div className="blueprint-inspector-section">物料端口</div>
    {rows.length ? rows.map(row => <div key={`${row.direction}:${row.material}`} className="flex justify-between gap-3">
      <span>{row.direction} {materialName(row.material)}</span><strong>{fmt(row.flow)} / 分</strong>
    </div>) : <p className="text-gray-400">暂无配方流量</p>}
    {blueprint.connections.filter(line => [line.target_entity, line.source_entity].includes(selected.id)).map(line =>
      <div key={line.id} className="text-xs text-gray-400">线路 {line.id} · {materialName(line.material ?? '')} {fmt(line.flow ?? 0)} / 分</div>)}
  </aside>
}

export function Layout({ blueprint, report, plan }: { blueprint: Blueprint; report: Report; plan: Plan }) {
  const bounds = blueprintBounds(blueprint)
  const plotWidth = bounds.right - bounds.left + TERMINAL_WIDTH * 2 + TERMINAL_GAP * 2 + 3
  const terminalRows = Math.max(Object.keys(plan.external_inputs).length, Object.keys(plan.net_outputs).length)
  const plotHeight = Math.max(bounds.bottom - bounds.top + 5, terminalRows * TERMINAL_ROW_HEIGHT + 5.2)
  const [nodes, setNodes, onNodesChange] = useNodesState<Plot>([{
    id: 'plot', position: { x: 0, y: 0 }, type: 'plot',
    width: plotWidth * 32, height: plotHeight * 32,
    data: { blueprint, plan, report, pick },
  }])
  const { selected } = nodes[0].data

  function pick(selected?: Entity) {
    setNodes(([plot]) => [{ ...plot, data: { ...plot.data, selected } }])
  }

  const externalCount = Object.keys(plan.external_inputs).length + Object.keys(plan.net_outputs).length
  return <>
    <ReactFlow nodes={nodes} onNodesChange={onNodesChange} nodeTypes={nodeTypes} nodesDraggable={false} nodesConnectable={false}
      elementsSelectable={false} deleteKeyCode={null} colorMode="dark" minZoom={0.001}
      ariaLabelConfig={controls} onPaneClick={() => pick(undefined)}>
      <Viewport padding={.12} />
      <Background gap={20} color="#25333e" />
      <Controls showInteractive={false} fitViewOptions={{ padding: .12 }} />
    </ReactFlow>
    <div className="blueprint-caption pointer-events-none">
      <strong>蓝图预览</strong><span>{blueprint.entities.length} 台设备</span><span>{blueprint.connections.length} 条内部线路</span><span>{externalCount} 个外接物料</span><span>{blueprint.width} × {blueprint.length} 格</span>
    </div>
    <div className="blueprint-legend pointer-events-none">
      <span><i className="blueprint-legend-dot"/>设备端口</span>
      <span><i className="blueprint-legend-line"/>内部运输线路</span>
      <span><i className="blueprint-legend-dash"/>外接示意不随蓝图导出</span>
    </div>
    {selected && <Inspector blueprint={blueprint} plan={plan} selected={selected} pick={pick}/>}
  </>
}
