import dagre from '@dagrejs/dagre'
import type { Edge, Node } from '@xyflow/react'
import { materialName, type Plan, type Run } from '../model'

export type RecipeNode = Node<{ run: Run; vertical: boolean }, 'recipe'>
export type PortNode = Node<{ product: string; label: string; rate: number; vertical: boolean }, 'port'>
export type FlowNode = RecipeNode | PortNode
export type FlowEdge = Edge<{ product: string; rate: number }, 'flow'>

export function network(plan: Plan, vertical: boolean) {
  const nodes: FlowNode[] = []
  const edges: FlowEdge[] = []
  const at = { x: 0, y: 0 }

  function port(product: string, label: string, rate: number) {
    const id = label + '-' + product
    nodes.push({ id, type: 'port', position: at, width: vertical ? 160 : 184, height: 96, data: { product, rate, label, vertical },
      ariaLabel: label + materialName(product) })
    return id
  }

  for (const run of plan.recipe_runs) {
    nodes.push({ id: run.recipe_id, type: 'recipe', position: at, width: 282, height: 222,
      data: { run, vertical }, ariaLabel: materialName(Object.keys(run.output_rates)[0]) + '生产线' })
  }

  for (const product of new Set([...Object.keys(plan.gross_rates), ...Object.keys(plan.external_inputs)])) {
    function connect(source: string, target: string, rate: number) {
      edges.push({ id: [product, source, target].join('/'), type: 'flow', source, target,
        sourceHandle: product, targetHandle: product, data: { product, rate } })
    }
    const producers = plan.recipe_runs.filter(r => r.output_rates[product])
    const external = plan.external_inputs[product] || 0
    const supply = external ? port(product, '外部供应', external) : null
    let source = supply ?? producers[0].recipe_id
    // 求解结果只给出物料总量。多来源先汇总，避免虚构某台设备的供料分配。
    if (producers.length + Number(!!supply) > 1) {
      source = port(product, '汇流', plan.gross_rates[product] + external)
      if (supply) connect(supply, source, external)
      for (const run of producers) connect(run.recipe_id, source, run.output_rates[product])
    }
    const net = plan.net_outputs[product]
    if (net > 0) connect(source, port(product, '净输出', net), net)
    for (const run of plan.recipe_runs) {
      if (run.input_rates[product]) connect(source, run.recipe_id, run.input_rates[product])
    }
  }

  const graph = new dagre.graphlib.Graph()
    .setGraph(vertical
      ? { rankdir: 'TB', nodesep: 52, ranksep: 76, ranker: 'longest-path' }
      : { rankdir: 'LR', nodesep: 204, ranksep: 118, ranker: 'longest-path' })
    .setDefaultEdgeLabel(() => ({}))
  for (const n of nodes) graph.setNode(n.id, { width: n.width, height: n.height })
  for (const e of edges) graph.setEdge(e.source, e.target)
  dagre.layout(graph)
  for (const n of nodes) {
    const { x, y, width, height } = graph.node(n.id)
    n.position = { x: x - width / 2, y: y - height / 2 }
  }
  return { nodes, edges }
}
