import { Background, BackgroundVariant, Controls, ReactFlow, useNodesState, type Node, type NodeProps } from '@xyflow/react'
import { XMarkIcon } from '@heroicons/react/24/outline'
import { color, MachineBadge } from './Icons'
import { lineLevels, projectRoute, type PlotPoint as Point2 } from './elevation'
import { controls, Viewport } from './graph/Viewport'
import {
  fmt, isDirect, isMiniZip, machine, machineIcon, materialName, percent, productIcon, recipeInfo,
  type AppliedStorage, type Blueprint, type Entity, type Footprint, type Plan, type Report, type Run, type Surface,
} from './model'

type Port = NonNullable<Entity['ports']>[number]
const sides = ['top', 'right', 'bottom', 'left'] as const
const steps = [[0, -1], [1, 0], [0, 1], [-1, 0]]
type Load = { run: Run; fraction: number; utilization: number }

type VisualPort = {
  key: string
  entity: Entity
  connected: boolean
  raisedAccess: boolean
  material: string
  input: boolean
  side: typeof sides[number]
  x: number
  y: number
}

type Terminal = {
  key: string
  track: number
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
  kind: 'internal' | 'external' | 'direct'
  invalid?: boolean
}

type PlotData = {
  blueprint: Blueprint
  footprint?: Footprint | null
  surface?: Surface
  plan: Plan
  report: Report
  selected?: Entity
  layer?: number
  pick: (entity?: Entity) => void
}

type Plot = Node<PlotData, 'plot'>

const EPSILON = 1e-6
const TERMINAL_WIDTH = 7.5
const TERMINAL_HEIGHT = 2.25
const TERMINAL_GAP = 3.25
const TERMINAL_ROW_HEIGHT = TERMINAL_HEIGHT + .45
const TERMINAL_COLUMN_WIDTH = TERMINAL_WIDTH + .8
const layeredPadding = { x: .12, top: '52px', bottom: '120px' } as const
const groundPadding = { left: '56px', right: .08, y: .12 } as const
type Bounds = ReturnType<typeof blueprintBounds>

function entitySize(entity: Entity) {
  const rotated = !entity.metadata?.native_bounds && (entity.rotation ?? 0) % 2
  return {
    width: rotated ? entity.length : entity.width,
    height: rotated ? entity.width : entity.length,
  }
}

function blueprintBounds(blueprint: Blueprint, footprint?: Footprint | null) {
  if (footprint) {
    const { x, y, width, length } = footprint
    return { left: x, top: y, right: x + width, bottom: y + length }
  }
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

function portBaseId(entity: Entity, id: string) {
  return entity.metadata?.native_bounds ? id : id.split('@', 1)[0]
}

function worldPort(entity: Entity, port: Port, fraction: number) {
  let { width, length } = entity
  let direction = port.direction ?? (isInputPort(port) ? 3 : 1)
  // 旧蓝图没有偏移时，才按同侧端口顺序分布。
  let [x, y] = port.offset ?? [
    direction === 1 ? width : direction === 3 ? 0 : width * fraction,
    direction === 2 ? length : direction === 0 ? 0 : length * fraction,
  ]
  // 快照已给出旋转后的占格、格心和朝向，合成模板用局部格点。
  if (entity.metadata?.native_bounds) {
    return { x: entity.position[0] + x + .5, y: entity.position[1] + y + .5, side: sides[direction] }
  }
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

function machineLoads(blueprint: Blueprint, plan: Plan) {
  const runs = new Map(plan.recipe_runs.map(run => [run.recipe_id, run]))
  const indices = new Map<string, number>()
  const loads = new Map<Entity, Load>()
  for (const entity of blueprint.entities) {
    const run = entity.recipe && runs.get(entity.recipe)
    if (!run || run.machine_id !== entity.prototype) continue
    const index = indices.get(run.recipe_id) ?? 0
    indices.set(run.recipe_id, index + 1)
    const fraction = run.load_fractions?.[index] ?? 1 / run.machine_count
    const utilization = run.machine_equivalents == null ? run.utilization : run.machine_equivalents * fraction
    loads.set(entity, { run, fraction, utilization })
  }
  return loads
}

function collectPorts(blueprint: Blueprint) {
  const raised = new Set(blueprint.metadata?.pipe_access?.map(([entity, port]) => entity + ':' + port))
  const connected = new Map<string, boolean>()
  for (const line of blueprint.connections) {
    if (line.source_port) connected.set(`${line.source_entity}:${line.source_port}`, false)
    if (line.target_port) connected.set(`${line.target_entity}:${line.target_port}`, true)
  }

  const ports: VisualPort[] = []
  for (const entity of blueprint.entities) {
    // @编号只是同一端口的线路别名，朝向以线路实际引用的端口为准。
    const unique = new Map<string, Port>()
    for (const port of entity.ports ?? []) {
      const id = portBaseId(entity, port.id)
      const previous = unique.get(id)
      if (!previous || connected.has(`${entity.id}:${port.id}`)) {
        unique.set(id, { ...port, offset: port.offset ?? previous?.offset })
      }
    }
    const all = [...unique.values()]
    const header = isMiniZip(entity) && entity.metadata?.external_ports === 1
    const inlet = header && all.some(port => connected.get(`${entity.id}:${port.id}`) === false)
    for (const [id, port] of unique) {
      const input = connected.get(`${entity.id}:${port.id}`)
      const supply = entity.metadata?.external_input === port.id
      if (isMiniZip(entity) && input === undefined && !supply && !header) continue
      const material = portMaterial(port)
      if (!material) continue
      const sameSide = all.filter(p => p.direction === port.direction)
      const fraction = (sameSide.indexOf(port) + 1) / (sameSide.length + 1)
      ports.push({
        key: `${entity.id}:${id}`,
        entity,
        material,
        input: input ?? (header ? inlet : supply || isInputPort(port)),
        connected: input !== undefined,
        raisedAccess: raised.has(entity.id + ':' + port.id),
        ...worldPort(entity, port, fraction),
      })
    }
  }
  return ports
}

function plotFrame(blueprint: Blueprint, footprint: Footprint | null | undefined, plan: Plan) {
  const bounds = blueprintBounds(blueprint, footprint)
  const count = Math.max(Object.keys(plan.external_inputs).length, Object.keys(plan.net_outputs).length)
  const width = bounds.right - bounds.left
  const height = bounds.bottom - bounds.top
  const wide = blueprint.metadata?.layout_mode === 'native_snapshot' &&
    width > height * 1.45 && count * TERMINAL_COLUMN_WIDTH <= width + 4
  const plotWidth = wide ? Math.max(width + 5, count * TERMINAL_COLUMN_WIDTH + 2)
    : width + 2 * (TERMINAL_WIDTH + TERMINAL_GAP) + 2
  const plotHeight = wide ? height + 13 : Math.max(height + 5, count * TERMINAL_ROW_HEIGHT + 5)
  return { wide, bounds, plotWidth, plotHeight }
}

function boundaryPorts(ports: VisualPort[], material: string, input: boolean) {
  const matches = ports.filter(port => port.material === material && port.input === input)
  // 同一种物料可以同时外购、自产和外销。厂界卡片和虚线只定位到对应方向的仓外口。
  const stores = matches.filter(port => !port.connected && port.entity.metadata?.stored_product === material)
  return stores.length ? stores : matches
}

function makeTerminals(
  rates: Record<string, number>,
  input: boolean,
  ports: VisualPort[],
  bounds: Bounds,
  wide: boolean,
): Terminal[] {
  const entries = Object.entries(rates).filter(([, flow]) => flow > EPSILON)
  const axis = wide ? 'x' : 'y'
  const spacing = wide ? TERMINAL_COLUMN_WIDTH : TERMINAL_ROW_HEIGHT
  const middle = wide ? (bounds.left + bounds.right) / 2 : (bounds.top + bounds.bottom) / 2
  const span = Math.max((wide ? bounds.right - bounds.left : bounds.bottom - bounds.top), entries.length * spacing)
  let next = middle - span / 2
  return entries
    .map(([material, flow]) => {
      const matches = boundaryPorts(ports, material, input)
      const anchor = matches.length ? matches.reduce((total, port) => total + port[axis], 0) / matches.length : middle
      return { material, flow, anchor }
    })
    .sort((a, b) => a.anchor - b.anchor)
    .map(({ material, flow, anchor }, index) => {
      const limit = middle + span / 2 - (entries.length - index) * spacing
      const position = Math.min(limit, Math.max(anchor - spacing / 2, next))
      next = position + spacing
      return {
        key: `${input ? 'input' : 'output'}:${material}`,
        track: (index + 1) / (entries.length + 1),
        material,
        flow,
        input,
        x: wide ? position + .4 : input ? bounds.left - TERMINAL_WIDTH - TERMINAL_GAP : bounds.right + TERMINAL_GAP,
        y: wide ? (input ? bounds.top - 5.8 : bounds.bottom + 2.8) : position + .225,
        width: TERMINAL_WIDTH,
        height: TERMINAL_HEIGHT,
      }
    })
}

function front(port: VisualPort) {
  const [dx, dy] = steps[sides.indexOf(port.side)]
  return { x: port.x + dx, y: port.y + dy }
}

// 外接虚线仅用于读图，绕开设备、内部线路和其他端口的首格。
function externalPath(port: VisualPort, terminal: Terminal, bounds: Bounds, wide: boolean, blocked: Set<string>) {
  const { input } = terminal
  const target = wide
    ? { x: terminal.x + terminal.width / 2, y: terminal.y + (input ? terminal.height : 0) }
    : { x: terminal.x + (input ? terminal.width : 0), y: terminal.y + terminal.height / 2 }
  const axis = wide ? 'y' : 'x'
  const boundary = wide ? (input ? bounds.top : bounds.bottom) : (input ? bounds.left : bounds.right)
  const edge = boundary + (input ? -1.5 : 1.5)
  const track = boundary + (input ? -2 - terminal.track : 1.5 + terminal.track)
  const queue = [{ ...front(port), prev: -1 }]
  const seen = new Set<string>()
  for (let i = 0; i < queue.length; i++) {
    const { x, y } = queue[i]
    if (x < bounds.left - 1.5 || x > bounds.right + 1.5 || y < bounds.top - 1.5 || y > bounds.bottom + 1.5) continue
    const key = x + ',' + y
    if (seen.has(key) || (i > 0 && blocked.has(key))) continue
    seen.add(key)
    if (queue[i][axis] === edge) {
      const points = [target, { ...target, [axis]: track }, { x, y, [axis]: track }]
      for (let j = i; j >= 0; j = queue[j].prev) points.push(queue[j])
      points.push(port)
      return input ? points : points.reverse()
    }
    for (const [a, b] of steps) queue.push({ x: x + a, y: y + b, prev: i })
  }
  return []
}

function terminalWires(
  terminal: Terminal,
  ports: VisualPort[],
  blueprint: Blueprint,
  loads: Map<Entity, Load>,
  bounds: Bounds,
  wide: boolean,
  blocked: Set<string>,
): VisualWire[] {
  const matches = boundaryPorts(ports, terminal.material, terminal.input)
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
    const load = loads.get(entity)
    let available = 0
    if (load) {
      const rates = terminal.input ? load.run.input_rates : load.run.output_rates
      available = Math.max(0, (rates[terminal.material] ?? 0) * load.fraction - internal)
    } else if (entity.metadata?.stored_product === terminal.material &&
               entity.metadata.buffer_side === (terminal.input ? 'inputs' : 'outputs')) {
      available = entity.metadata.buffer_rate ?? 0
    } else if ((terminal.input && entity.metadata?.external_input) ||
               (isMiniZip(entity) && entity.metadata?.external_ports && group.some(port => !port.connected))) {
      available = blueprint.connections.filter(line =>
        (terminal.input ? line.source_entity : line.target_entity) === entity.id && line.material === terminal.material)
        .reduce((total, line) => total + (line.flow ?? 0), 0)
    }
    const flow = Math.min(remaining, available)
    if (flow <= EPSILON) continue
    const outside = entity.metadata?.stored_product ? group.filter(port => !port.connected)
      : [group.find(port => !port.connected) ?? group[0]]
    for (const port of outside) {
      const terminalPoint = {
        x: terminal.input ? terminal.x + terminal.width : terminal.x,
        y: terminal.y + terminal.height / 2,
      }
      const bendX = terminal.input ? port.x - 1.2 : port.x + 1.2
      const points = port.raisedAccess ? [] : entity.metadata?.native_bounds ? externalPath(port, terminal, bounds, wide, blocked) : terminal.input
        ? [terminalPoint, { x: bendX, y: terminalPoint.y }, { x: bendX, y: port.y }, { x: port.x, y: port.y }]
        : [{ x: port.x, y: port.y }, { x: bendX, y: port.y }, { x: bendX, y: terminalPoint.y }, terminalPoint]
      if (points.length) wires.push({
        id: `${terminal.key}:${port.key}`,
        material: terminal.material,
        flow: flow / outside.length,
        kind: 'external',
        points,
      })
    }
    remaining -= flow
  }
  return wires
}

function internalWires(blueprint: Blueprint, report: Report): (VisualWire & ReturnType<typeof projectRoute>)[] {
  const invalid = new Set(report.issues.flatMap(issue => issue.connection_id ? [issue.connection_id] : []))
  const center = blueprint.entities.some(entity => entity.metadata?.native_bounds) ? .5 : 0
  return blueprint.connections.filter(line => line.path.length > 1).map(line => ({
    id: line.id,
    material: line.material ?? '',
    flow: line.flow ?? 0,
    ...projectRoute(line.path, center),
    kind: isDirect(line) ? 'direct' : 'internal',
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

function labelSize(name: string, available: number, preferred: number) {
  const ems = [...name].reduce((n, char) => n + (char.charCodeAt(0) < 128 ? .65 : 1), 0)
  return Math.min(preferred, available / Math.max(ems, 1))
}

function linePoints(points: Point2[]) {
  return points.map(point => `${point.x},${point.y}`).join(' ')
}

function junctionName(ports: VisualPort[]) {
  const inputs = ports.filter(p => p.input).length
  return inputs === 1 ? '分流器' : inputs === ports.length - 1 ? '合流器' : '分合流器'
}

function deviceName(entity: Entity, ports: VisualPort[]) {
  if (isMiniZip(entity) && entity.metadata?.external_ports) {
    return ports.some(port => !port.connected && port.input) ? '直管入口' : '直管出口'
  }
  if (isMiniZip(entity)) return junctionName(ports)
  if (entity.prototype.startsWith('Zipper_')) return '平衡器'
  if (entity.prototype.startsWith('LiftIoPortShape_')) {
    const type = entity.prototype.includes('FlatConveyor') ? '平板' : '散料'
    return type + '升降机 ' + (entity.prototype.includes('__') ? '↓' : '↑') + 'Z' + entity.prototype.split('_').at(-1)
  }
  if (entity.metadata?.stored_product) {
    return materialName(entity.metadata.stored_product) + (entity.metadata.buffer_side === 'inputs' ? '进料仓' : '出料仓')
  }
  return machine(entity.prototype)?.name ?? entity.prototype
}

function deviceNumber(blueprint: Blueprint, entity: Entity) {
  const junction = isMiniZip(entity)
  return blueprint.entities.filter(item => isMiniZip(item) === junction).indexOf(entity) + 1
}

function JunctionMark({ ports, accent }: { ports: VisualPort[]; accent: string }) {
  return <g className="blueprint-junction">
    {ports.map(port => {
      const [dx, dy] = steps[sides.indexOf(port.side)]
      return <line key={port.key} x1=".5" y1=".5" x2={.5 + dx / 2} y2={.5 + dy / 2}
        stroke={port.input ? '#edf7ff' : accent} strokeWidth=".2"/>
    })}
    <circle cx=".5" cy=".5" r=".15" fill={accent} stroke="#061016" strokeWidth=".065"/>
  </g>
}

function PlotView({ data: { blueprint, footprint, surface, plan, report, selected, pick, layer } }: NodeProps<Plot>) {
  const { entities } = blueprint
  const ports = collectPorts(blueprint)
  const loads = machineLoads(blueprint, plan)
  const { bounds, wide, plotWidth, plotHeight } = plotFrame(blueprint, footprint, plan)
  const terminals = [
    ...makeTerminals(plan.external_inputs, true, ports, bounds, wide),
    ...makeTerminals(Object.fromEntries(Object.entries(plan.net_outputs)
      .filter(([id]) => !id.startsWith('Product_Virtual_'))), false, ports, bounds, wide),
  ]
  const internal = internalWires(blueprint, report)
  const blocked = new Set(internal.flatMap(line => line.points.filter(p => !p.z).map(({x,y}) => x + ',' + y)))
  for (const port of ports) {
    const { x, y } = front(port)
    blocked.add(x + ',' + y)
  }
  for (const entity of entities) {
    if (!entity.metadata?.native_bounds) continue
    const [left, top] = entity.position
    for (let x = left + .5; x < left + entity.width; x++) {
      for (let y = top + .5; y < top + entity.length; y++) blocked.add(x + ',' + y)
    }
  }
  const wires = [
    ...terminals.flatMap(terminal => terminalWires(terminal, ports, blueprint, loads, bounds, wide, blocked)),
    ...internal.flatMap(line => line.spans.filter(span => span.level === 0)
      .map(span => ({ ...line, points: span.points }))),
  ]
  const elevated = internal.flatMap(line => line.spans
    .filter(span => span.level > 0 && (layer == null || layer === span.level))
    .map(span => ({ ...span, line }))).sort((a, b) => a.level - b.level)
  const invalidEntities = new Set(report.issues.flatMap(issue => issue.entity_id ? [issue.entity_id] : []))
  const materials = [...new Set(wires.filter(wire => wire.kind === 'internal').map(wire => wire.material))]
  const left = (bounds.left + bounds.right - plotWidth) / 2
  const top = (bounds.top + bounds.bottom - plotHeight) / 2
  return <svg className="block overflow-hidden" viewBox={`${left} ${top} ${plotWidth} ${plotHeight}`} width="100%" height="100%">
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
    {surface && <g className="blueprint-surface" transform={`translate(${bounds.left - 1} ${bounds.top - 1})`}>
      <title>混凝土表面 {surface.width} × {surface.length} · {fmt(surface.area)} 格</title>
      <rect width={surface.width} height={surface.length} fill="#52616e" stroke="#91a0ab" strokeWidth=".055"/>
      <rect width={surface.width} height={surface.length} fill="url(#blueprint-grid)"/>
    </g>}
    {footprint ? <g className="blueprint-footprint" transform={`translate(${footprint.x} ${footprint.y})`}>
      <rect width={footprint.width} height={footprint.length} fill="#142430" />
      <rect width={footprint.width} height={footprint.length} fill="url(#blueprint-grid)" />
      <rect x="-.22" y="-.22" width={footprint.width + .44} height={footprint.length + .44}
        fill="none" stroke="#5edac8" strokeWidth=".07" strokeDasharray=".34 .22" />
      <path d={`M0 -1.6 v.6 M0 -1.3 h${footprint.width} m0 -.3 v.6 M-1.2 0 h.6 M-.9 0 v${footprint.length} m-.3 0 h.6`}
        fill="none" stroke="#69c8bb" strokeWidth=".045" />
      <text x={footprint.width / 2} y="-1.62" textAnchor="middle" fontSize=".72" fill="#83e2d5">X · {footprint.width}</text>
      <text transform={`translate(-1.17 ${footprint.length / 2}) rotate(-90)`} textAnchor="middle" fontSize=".72" fill="#83e2d5">Y · {footprint.length}</text>
    </g> : null}

    <g opacity={layer ? .12 : 1} pointerEvents={layer ? 'none' : undefined}>
    {wires.filter(wire => wire.kind !== 'direct').map((wire, index) => {
      const lineColor = wire.invalid ? '#ff6b6b' : color(wire.material)
      const name = materialName(wire.material)
      const internal = wire.kind === 'internal'
      return <g key={index} className="blueprint-wire" data-kind={wire.kind} pointerEvents={layer ? 'none' : 'stroke'}>
        <title>{`${internal ? wire.id : '外接示意'} · ${name} · ${fmt(wire.flow)} / 分钟`}</title>
        {internal && <polyline points={linePoints(wire.points)} fill="none" stroke="#061016" strokeWidth=".38" strokeLinecap="round" strokeLinejoin="round"/>}
        <polyline points={linePoints(wire.points)} fill="none" stroke={lineColor} strokeWidth={internal ? .18 : .12}
          strokeDasharray={internal ? undefined : '.4 .3'} strokeLinecap="round" strokeLinejoin="round"
          markerEnd={internal && !wire.invalid ? `url(#${markerId(wire.material)})` : undefined}/>
      </g>
    })}
    </g>

    <g opacity={layer ? .35 : 1}>
    {terminals.map(terminal => {
      const lineColor = color(terminal.material)
      const icon = productIcon(terminal.material)
      const name = materialName(terminal.material)
      return <g key={terminal.key} className="blueprint-terminal" filter="url(#blueprint-shadow)">
        <title>{name} · {fmt(terminal.flow)} / 分钟</title>
        <rect x={terminal.x} y={terminal.y} width={terminal.width} height={terminal.height} rx=".24"
          fill="#192734" stroke={lineColor} strokeOpacity=".7" strokeWidth=".055"/>
        <rect x={terminal.x + .25} y={terminal.y + .25} width="1.75" height="1.75" rx=".2" fill={lineColor} fillOpacity=".12"/>
        {icon
          ? <image href={icon} x={terminal.x + .44} y={terminal.y + .43} width="1.36" height="1.36" preserveAspectRatio="xMidYMid meet"/>
          : <circle cx={terminal.x + 1.1} cy={terminal.y + 1.1} r=".38" fill={lineColor} stroke="#071018" strokeWidth=".1"/>}
        <text x={terminal.x + 2.3} y={terminal.y + .85} fontSize=".48" fill="#a5b7c5">{terminal.input ? '外部输入' : '净输出'}</text>
        <text x={terminal.x + 2.3} y={terminal.y + 1.65} fontSize={labelSize(name, 2.5, .67)} fontWeight="600" fill="#f4f8fa">{name}</text>
        <text x={terminal.x + terminal.width - .36} y={terminal.y + 1.6} textAnchor="end" fontSize=".56" fill={lineColor}>{fmt(terminal.flow)} / 分</text>
      </g>
    })}

    {entities.map(entity => {
      const [x, y, z] = entity.position
      if (z && layer != null && layer !== z) return null
      const { width: entityWidth, height: entityHeight } = entitySize(entity)
      const load = loads.get(entity)
      const ownPorts = ports.filter(port => port.entity === entity)
      const junction = isMiniZip(entity)
      const lift = entity.prototype.startsWith('LiftIoPortShape_')
      const name = deviceName(entity, ownPorts)
      const number = deviceNumber(blueprint, entity)
      const primaryMaterial = entity.metadata?.stored_product ?? ownPorts.find(port => !port.input && port.connected)?.material
        ?? (load && Object.keys(load.run.output_rates)[0])
      const accent = invalidEntities.has(entity.id) ? '#ff6b6b' : color(primaryMaterial ?? entity.prototype)
      const icon = entity.metadata?.stored_product ? productIcon(entity.metadata.stored_product) : machineIcon(entity.prototype)
      const landscape = !!icon && entityWidth > entityHeight * 2
      const showImage = !!icon && entityWidth >= 3 && entityHeight >= 3
      const textWidth = landscape ? entityWidth * .45 : entityWidth - 1.3
      const textX = landscape ? entityWidth * .7 : entityWidth / 2
      const textY = !showImage || landscape ? entityHeight / 2 : entityHeight - 1.38
      const caption = `${entityWidth} × ${entityHeight}` + (load && textWidth > 4.6 ? ' · ' + percent(load.utilization) : '')
      return <g key={entity.id} transform={`translate(${x} ${y})`} tabIndex={0} role="button"
        className="blueprint-device pointer-events-auto cursor-pointer hover:brightness-125" aria-label={`${name} ${number}`}
        onClick={() => pick(entity)} onKeyDown={event => {
          if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault()
            pick(entity)
          }
        }}>
        <title>{`${name} ${number} · ${x}, ${y}, Z${z ?? 0} · ${entityWidth} × ${entityHeight} 格`}</title>
        <rect x=".055" y=".055" width={entityWidth - .11} height={entityHeight - .11} rx=".18"
          fill="#1c2c39" stroke={selected === entity ? '#ffffff' : accent} strokeOpacity={selected === entity ? 1 : .84}
          strokeWidth={selected === entity ? '.16' : '.065'} filter="url(#blueprint-shadow)"/>
        <rect x=".12" y=".12" width={entityWidth - .24} height={entityHeight - .24} fill={accent} fillOpacity=".06"/>
        <rect x=".12" y=".12" width={entityWidth - .24} height={entityHeight - .24} fill="url(#blueprint-grid)" opacity=".48"/>
        {junction && <JunctionMark ports={ownPorts} accent={accent}/>}
        {entity.prototype === 'SmokeStack' && <circle cx=".5" cy=".5" r=".31" fill="#17202c" stroke="#d1d5db" strokeWidth=".11"/>}
        {showImage && <image href={icon} x={landscape ? .75 : .65} y=".33"
          width={landscape ? entityWidth * .4 : entityWidth - 1.3}
          height={landscape ? entityHeight - .66 : entityHeight - 2.52}
          preserveAspectRatio="xMidYMid meet" filter="url(#blueprint-shadow)"/>}
        {lift && <text x={entityWidth/2} y={entityHeight/2 + .2} fontSize=".62"
          textAnchor="middle" fill="#f4f8fb" fontWeight="700">{entity.prototype.includes('__') ? '↓' : '↑'}</text>}
        {!lift && entityWidth >= 2 && <text x={textX} y={textY} fontSize={labelSize(name, textWidth, .72)}
          textAnchor="middle" fill="#f4f8fb" fontWeight="600">{name}</text>}
        {entityHeight >= 2.5 && entityWidth >= 2 &&
          <text x={textX} y={textY + .73} fontSize={labelSize(caption, textWidth, .5)} textAnchor="middle" fill={accent}>{caption}</text>}
      </g>
    })}

    {ports.filter(port => !isMiniZip(port.entity)).map(port => {
      const accent = color(port.material)
      const lineStart = port.side === 'left' ? port.x - .65 : port.side === 'right' ? port.x + .65 : port.x
      const lineEnd = port.side === 'left' ? port.x : port.side === 'right' ? port.x : port.y
      return <g key={port.key} className="blueprint-port" pointerEvents="none">
        {(port.side === 'left' || port.side === 'right') && <line x1={lineStart} y1={port.y} x2={lineEnd} y2={port.y} stroke={accent} strokeWidth=".1"/>}
        {(port.side === 'top' || port.side === 'bottom') && <line x1={port.x} y1={port.side === 'top' ? port.y - .65 : port.y} x2={port.x} y2={port.side === 'top' ? port.y : port.y + .65} stroke={accent} strokeWidth=".1"/>}
        <circle cx={port.x} cy={port.y} r=".2" fill={accent} stroke="#071018" strokeWidth=".09"/>
        <circle cx={port.x} cy={port.y} r=".055" fill="#f8fbfd"/>
        <title>{`${port.input ? '输入' : '输出'} · ${materialName(port.material)}`}</title>
      </g>
    })}
    {ports.filter(port => port.raisedAccess).map(port => {
      const { x, y } = front(port)
      return <g key={port.key} className="blueprint-raised-port" pointerEvents="all">
        <title>{materialName(port.material)} · 需架高外接，外接线路不随蓝图导出</title>
        <circle cx={x} cy={y} r=".36" stroke="#ffd17b" strokeWidth=".11" fill="#0b1825"/>
        <circle cx={x} cy={y} r=".16" fill={color(port.material)}/>
      </g>
    })}
    {internal.filter(wire => wire.kind === 'direct').map(wire => {
      const [a, b] = wire.points
      const angle = Math.atan2(b.y - a.y, b.x - a.x) * 180 / Math.PI
      return <g key={wire.id} className="blueprint-wire" data-kind="direct"
        transform={`translate(${(a.x + b.x) / 2} ${(a.y + b.y) / 2}) rotate(${angle})`}>
        <title>端口直连 · {materialName(wire.material)} · {fmt(wire.flow)} / 分钟</title>
        <path d="M-.16 -.22 L.18 0 L-.16 .22 Z" fill={wire.invalid ? '#ff6b6b' : color(wire.material)}
          stroke="#061016" strokeLinejoin="round" strokeWidth=".09"/>
      </g>
    })}
    </g>

    {elevated.map(({ level, points, line }, index) => {
      const route = linePoints(points)
      return <g key={index} className="blueprint-elevated" data-level={level} pointerEvents="stroke"
        fill="none" strokeLinecap="round" strokeLinejoin="round">
        <title>{`架高线路 Z${level} · ${materialName(line.material)} · ${fmt(line.flow)} / 分钟`}</title>
        <polyline points={route} stroke="#071018" strokeWidth=".56"/>
        <polyline points={route} stroke={line.invalid ? '#ff6b6b' : '#ffd17b'} strokeWidth=".36"/>
        <polyline points={route} stroke="#0b1825" strokeWidth=".21"/>
        <polyline points={route} stroke={color(line.material)} strokeWidth=".13"/>
      </g>
    })}
    {internal.flatMap(line => line.transitions.map(({ x, y, from, to }, index) => {
      if (layer != null && (layer < Math.min(from, to) || layer > Math.max(from, to))) return null
      const rising = to > from
      return <g key={line.id + ':' + index} className="blueprint-elevation" data-from={from} data-to={to}
        transform={`translate(${x} ${y})`} pointerEvents="all">
        <title>{`${rising ? '上升' : '下降'} Z${from} → Z${to} · ${materialName(line.material)}`}</title>
        <circle r=".43" stroke="#071018" strokeWidth=".1" fill={line.invalid ? '#ff6b6b' : '#ffd17b'}/>
        <path d="M-.2 0 L0 -.21 L.2 0 M0 -.19 V.21" transform={rising ? undefined : 'rotate(180)'}
          stroke="#111c28" strokeWidth=".11" fill="none" strokeLinecap="round" strokeLinejoin="round"/>
      </g>
    }))}
  </svg>
}

const nodeTypes = { plot: PlotView }

function Inspector({ blueprint, plan, selected, pick, storage }: {
  blueprint: Blueprint
  plan: Plan
  selected: Entity
  storage?: AppliedStorage
  pick: (entity?: Entity) => void
}) {
  const number = deviceNumber(blueprint, selected)
  const load = machineLoads(blueprint, plan).get(selected)
  const run = load?.run
  const junction = isMiniZip(selected)
  const ports = collectPorts(blueprint).filter(port => port.entity === selected)
  const name = deviceName(selected, ports)
  const { width, height } = entitySize(selected)
  const source = run && recipeInfo(run.recipe_id)?.rate_source
  const portCount = new Set(selected.ports?.map(port => portBaseId(selected, port.id))).size
  const rows = load ? [
    ...Object.entries(load.run.input_rates).map(([material, flow]) => ({ direction: '接收', material, flow: flow * load.fraction })),
    ...Object.entries(load.run.output_rates).map(([material, flow]) => ({ direction: '送出', material, flow: flow * load.fraction })),
  ] : []
  return <aside className="inspector blueprint-inspector">
    <button className="float-right" onClick={() => pick(undefined)} aria-label="关闭设备详情">
      <XMarkIcon className="size-5" /></button>
    <div className="flex items-center gap-3 mb-2">
      {junction ? <svg width="42" height="42" viewBox="0 0 1 1" aria-hidden="true">
        <JunctionMark ports={ports} accent={color(ports[0]?.material ?? '')}/>
      </svg> : <MachineBadge id={selected.prototype} size={58} />}
      <div><h2>{name} #{number}</h2><p className="text-xs text-gray-400">
        {junction ? `${materialName(ports[0]?.material ?? '')} · 白色为输入，彩色为输出`
          : selected.metadata?.stored_product ? `${selected.prototype} · ${fmt(selected.metadata.buffer_rate ?? 0)}/min`
          : selected.recipe ?? '内部蓝图设备'}
      </p></div>
    </div>
    <p>坐标 ({selected.position.join(', ')}) · 占地 {width} × {height} 格</p>
    {junction ? <p>已接入 {ports.filter(p => p.input).length} 个输入口、{ports.filter(p => !p.input).length} 个输出口</p>
      : <p>旋转 {(selected.rotation ?? 0) * 90}°{selected.mirror && ' · 镜像'} · 端口 {portCount} 个</p>}
    {selected.metadata?.stored_product && <p>厂外接口 {selected.metadata.external_ports ?? 1} 个 ·
      每口 {fmt((selected.metadata.buffer_rate ?? 0) / (selected.metadata.external_ports ?? 1))} / 分</p>}
    {storage && <p className="text-teal-300">
      {storage.role === 'inputs' ? '卡车进料' : storage.role === 'outputs' ? '成品外运' : '副产物外运'}
      {' · P'}{storage.priority} · {storage.role === 'inputs' ? '补至' : '运至'} {storage.percent}%
    </p>}
    {selected.metadata?.external_input && <p>白色输入口需接外供，流量为下方两条支路之和。</p>}
    {load && <p>单台利用率 {percent(load.utilization)}</p>}
    {source && <p className="text-xs mt-1 text-gray-400">配方数据来自{source === 'prototype_snapshot' ? '原版快照' : '社区规则包'}</p>}
    <div className="blueprint-inspector-section">物料端口</div>
    {ports.filter(port => port.raisedAccess).map(port =>
      <p key={port.key} className="text-amber-300">{materialName(port.material)}需架高外接，外接管道不随蓝图导出。</p>)}
    {rows.length ? rows.map(row => <div key={`${row.direction}:${row.material}`} className="flex justify-between gap-3">
      <span>{row.direction} {materialName(row.material)}</span><strong>{fmt(row.flow)} / 分</strong>
    </div>) : !junction && !selected.metadata?.stored_product && <p className="text-gray-400">暂无配方流量</p>}
    {blueprint.connections.filter(line => [line.target_entity, line.source_entity].includes(selected.id)).map(line => {
      const input = line.target_entity === selected.id
      const port = input ? line.target_port : line.source_port
      return <div key={line.id} className="flex justify-between gap-3">
        <span>{junction && `${port} · ${input ? '输入' : '输出'} · `}{isDirect(line) ? '直连' : '运输线'}
          {!junction && ` · ${materialName(line.material ?? '')}`}</span>
        <strong>{fmt(line.flow ?? 0)} / 分</strong>
      </div>
    })}
  </aside>
}

export function Layout({ blueprint, footprint, surface, report, plan, storageLogistics }:
  Omit<PlotData, 'selected' | 'pick'> & { storageLogistics?: Record<string, AppliedStorage> }) {
  const { plotWidth, plotHeight } = plotFrame(blueprint, footprint, plan)
  const [nodes, setNodes, onNodesChange] = useNodesState<Plot>([{
    id: 'plot', position: { x: 0, y: 0 }, type: 'plot',
    width: plotWidth * 32, height: plotHeight * 32,
    data: { blueprint, footprint, surface, plan, report, pick },
  }])
  const { selected, layer } = nodes[0].data
  const { height, levels } = lineLevels(blueprint)
  const padding = levels.length > 1 ? layeredPadding : groundPadding

  function pick(selected?: Entity) {
    setNodes(([plot]) => [{ ...plot, data: { ...plot.data, selected } }])
  }

  const search = blueprint.metadata?.search
  const flowByMaterial = new Map<string, number>()
  const junctions = new Set(blueprint.entities.filter(isMiniZip).map(entity => entity.id))
  const transfers = new Set(blueprint.entities.filter(e => e.prototype.startsWith('LiftIoPortShape_') ||
    e.prototype.startsWith('Zipper_')).map(e => e.id))
  for (const { material, flow, source_entity } of blueprint.connections) {
    // 同一物料经过若干级分合流，每分钟的流量只按生产机出口计一次。
    if (junctions.has(source_entity) || transfers.has(source_entity)) continue
    if (material && flow) flowByMaterial.set(material, (flowByMaterial.get(material) ?? 0) + flow)
  }
  return <div className="blueprint-layout">
    {(footprint || search) && <div className="blueprint-caption">
      {footprint && <dl>
        <div><dt>XY 包围盒</dt><dd>{footprint.width} × {footprint.length}</dd></div>
        <div><dt>占地面积</dt><dd>{fmt(footprint.area)} <small>格</small></dd></div>
        {surface && <div title={`普通混凝土共 ${fmt(surface.area)} 格，厂区四边各多铺一格`}>
          <dt>混凝土表面</dt><dd>{surface.width} × {surface.length}</dd>
        </div>}
        {report.valid && footprint.area > 0 &&
          <div title="生产设备、仓库、烟囱和物流设备占地之和 ÷ 包围盒面积"><dt>设备占比</dt><dd>{percent(footprint.machine_area / footprint.area)}</dd></div>}
        <div title="按端口格心间距计算，每条直连计 1 格"><dt>线路总长</dt><dd>{fmt(footprint.route_length)} <small>格</small></dd></div>
        {report.valid && <div title={`地面为 Z0，最高为 Z${height - 1}`}><dt>蓝图高度</dt><dd>{height} <small>层</small></dd></div>}
      </dl>}
      {search && <div className="search-metrics">
        <span>{search.method}</span>
        {search.dense_diagnostic ? <span>并行搜索不可用，已保留常规搜索结果</span> : search.dense_workers &&
          <span>{search.dense_workers} 个并行进程 · {fmt(search.dense_joins ?? 0)} 次拼接检查 · {fmt(search.dense_moves ?? 0)} 次退火移动</span>}
        <span>{fmt(search.total_iterations ?? search.iterations)} 次搜索 · {fmt(search.total_feasible ?? search.feasible)} 个可行候选 · {search.area_proven
          ? height === 1 ? '固定设备与物流下，单层矩形模型面积最小' : '固定设备与物流下，当前模型面积最小'
          : '未证明最优'}</span>
      </div>}
    </div>}
    <div className="relative flex-1 min-h-0">
      <ReactFlow nodes={nodes} onNodesChange={onNodesChange} nodeTypes={nodeTypes} nodesDraggable={false} nodesConnectable={false}
        elementsSelectable={false} deleteKeyCode={null} colorMode="dark" minZoom={0.001}
        ariaLabelConfig={controls} onPaneClick={() => pick(undefined)}>
        <Viewport padding={padding} />
        <Background id="grid" variant={BackgroundVariant.Lines} gap={32} color="#1b2834" lineWidth={.65} />
        <Background id="points" gap={128} color="#3a4e60" size={1.65} />
        <Controls showInteractive={false} fitViewOptions={{ padding }} />
      </ReactFlow>
      {levels.length > 1 && <div className="blueprint-layers" role="group" aria-label="线路图层">
        {[undefined, ...levels].map(z => <button key={z ?? 'all'} type="button" aria-pressed={layer === z}
          onClick={() => setNodes(([plot]) => [{ ...plot, data: { ...plot.data, layer: z } }])}>
          {z == null ? '全部' : z === 0 ? '地面 Z0' : `架高 Z${z}`}
        </button>)}
      </div>}
      <div className="blueprint-legend pointer-events-none">
        <span><i className="blueprint-legend-dot"/>设备端口</span>
        {levels.length > 1 && <span><i className="blueprint-legend-elevated"/>架高线路 · ↑ 上升 ↓ 下降</span>}
        {!!blueprint.metadata?.pipe_access?.length && <span><i className="blueprint-legend-access"/>需架高外接</span>}
        {junctions.size > 0 && <span>┳ 分合流器</span>}
        {blueprint.connections.some(isDirect) && <span>▶ 端口直连</span>}
        {flowByMaterial.size > 3 ? <span><i className="blueprint-legend-line"/>内部物流</span>
          : [...flowByMaterial].map(([material, flow]) => <span key={material}>
            <i className="blueprint-legend-line" style={{ background: color(material) }}/>
            {materialName(material)} {fmt(flow)} / 分
          </span>)}
        <span><i className="blueprint-legend-dash"/>外接示意不随蓝图导出</span>
      </div>
      {selected && <Inspector blueprint={blueprint} plan={plan} selected={selected} pick={pick}
        storage={storageLogistics?.[selected.id]}/>}
    </div>
  </div>
}
