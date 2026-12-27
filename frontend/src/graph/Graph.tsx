// Sextant app/factory/graph/graph.tsx · adapted 2026-12-27 · GPL-3.0-only
import {
  Background, ControlButton, Controls, ReactFlow, useNodesState, useReactFlow, useStore,
} from '@xyflow/react'
import { ArrowPathIcon } from '@heroicons/react/24/outline'
import { useEffect, useMemo, useState } from 'react'
import type { Plan } from '../model'
import { network, type FlowNode, type FlowEdge } from './network'
import { Highlight } from './highlight'
import { FactoryOverlayBar } from './FactoryOverlayBar'
import { PortNodeView, RecipeNodeView } from './RecipeNodeView'
import { controls, Viewport } from './Viewport'
import ButtonEdge from './ButtonEdge'

const nodeTypes = { recipe: RecipeNodeView, port: PortNodeView }
const edgeTypes = { flow: ButtonEdge }
const portraitOptions = { padding: { top: '18px', bottom: '64px', x: '14px' }, maxZoom: 1.3 } as const
const landscapeOptions = { padding: .16, maxZoom: 1.3 }

export function Graph({ plan }: { plan: Plan }) {
  const vertical = useStore(s => s.width > 0 && s.width < 680 && s.height > s.width)
  const options = vertical ? portraitOptions : landscapeOptions
  const initial = useMemo(() => network(plan, vertical), [plan, vertical])
  const [nodes, setNodes, onNodesChange] = useNodesState(initial.nodes)
  const [product, setProduct] = useState<string>()
  const [shift, setShift] = useState(false)
  const { fitView } = useReactFlow()

  useEffect(() => setNodes(initial.nodes), [initial, setNodes])

  useEffect(() => {
    const key = (e: KeyboardEvent) => setShift(e.shiftKey)
    const blur = () => setShift(false)
    window.addEventListener('keydown', key)
    window.addEventListener('keyup', key)
    window.addEventListener('blur', blur)
    return () => {
      window.removeEventListener('keydown', key)
      window.removeEventListener('keyup', key)
      window.removeEventListener('blur', blur)
    }
  }, [])

  return <Highlight.Provider value={{ product, show: id => setProduct(product === id ? undefined : id) }}>
    <FactoryOverlayBar />
    <ReactFlow<FlowNode, FlowEdge>
      className={shift ? 'shift-held' : ''}
      nodes={nodes}
      nodeTypes={nodeTypes}
      onNodesChange={onNodesChange}
      edges={initial.edges}
      edgeTypes={edgeTypes}
      onEdgeClick={(_, edge) => setProduct(edge.data?.product)}
      onPaneClick={() => setProduct(undefined)}
      minZoom={0.1}
      colorMode="dark"
      ariaLabelConfig={controls}
      nodesConnectable={false} deleteKeyCode={null}
    >
      <Viewport {...options} />
      <Background gap={18} size={1.2} color="#3b424a" />
      <Controls fitViewOptions={options} position={vertical ? 'bottom-center' : 'bottom-left'}
        orientation={vertical ? 'horizontal' : 'vertical'}>
        <ControlButton onClick={() => { setNodes(initial.nodes); void fitView(options) }}
          title="整理生产网络" aria-label="整理生产网络">
          <ArrowPathIcon />
        </ControlButton>
      </Controls>
    </ReactFlow>
  </Highlight.Provider>
}
