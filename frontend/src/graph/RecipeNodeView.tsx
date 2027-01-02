// Sextant app/factory/graph/nodes/RecipeNodeView.tsx · adapted 2026-12-27 · GPL-3.0-only
import { ArrowsRightLeftIcon, BoltIcon, ChartPieIcon, Squares2X2Icon } from '@heroicons/react/24/outline'
import { Handle, Position, useStore, useUpdateNodeInternals, type NodeProps } from '@xyflow/react'
import { useContext, useState } from 'react'
import { color, MachineIcon, ProductIcon } from '../Icons'
import { fmt, fmtRate, machine, materialName, percent, recipeInfo } from '../model'
import HandleList from './HandleList'
import { Highlight } from './highlight'
import type { PortNode, RecipeNode } from './network'
import { ProductHandle } from './ProductHandle'

const dot = (id: string) => ({ background: color(id), width: 10, height: 10, border: 'none' })

export function RecipeNodeView({ id, data: { run, vertical } }: NodeProps<RecipeNode>) {
  const [ltr, setLtr] = useState(true)
  const { product: highlight, show } = useContext(Highlight)
  const zoomLevel = useStore(s => {
    const z = s.transform[2]
    return z < .35 ? 3 : z < .55 ? 2 : z < .85 ? 1 : 0
  })
  const update = useUpdateNodeInternals()
  const device = machine(run.machine_id)!
  const output = Object.keys(run.output_rates)[0]
  const count = run.machine_count

  function handles(position: Position, inputs: boolean) {
    const rates = inputs ? run.input_rates : run.output_rates
    return <HandleList pos={position} inputs={inputs}>
      {Object.entries(rates).map(([product, quantity]) =>
        <ProductHandle key={product} product={product} quantity={quantity}
          position={position} isInput={inputs} vertical={vertical} highlight={highlight}
          onShow={() => show(product)} />
      )}
    </HandleList>
  }

  return (
    <div data-zoomlevel={zoomLevel}
      className="recipe-node h-full relative p-2 bg-gray-800 rounded-lg shadow-md border border-white/10">
      {vertical && Object.keys(run.input_rates).map(product =>
        <Handle key={product} id={product} type="target" isConnectable={false} position={Position.Top} style={dot(product)} />)}
      <div className="recipe-node-title-bar flex justify-between border-white/20 pb-2 border-b items-center">
        <button title="翻转进出料方向" aria-label="翻转进出料方向"
          className="nodrag text-white/50 hover:text-white hover:bg-gray-500/30 p-1 rounded"
          onClick={() => { setLtr(!ltr); update(id) }}>
          <ArrowsRightLeftIcon className="size-5" />
        </button>
        <span className="text-base font-semibold">{materialName(output)}生产线</span>
        <span className="text-sm px-1.5 rounded bg-black/25 text-gray-300">×{count}</span>
      </div>
      <div className="products flex gap-2 justify-between items-center my-3">
        {handles(Position.Left, ltr)}
        <div className="recipe-machine text-center">
          <div className="bg-gray-400/10 rounded-lg shadow-md/20" style={{ transform: ltr ? '' : 'scaleX(-1)' }}>
            <MachineIcon product={output} machineId={run.machine_id} advanced={device.tech === 'advanced'}/>
          </div>
          <div className="mt-1 text-sm">{device.name}</div>
        </div>
        {handles(Position.Right, !ltr)}
      </div>
      <div className="recipe-node-infra-bar flex justify-around text-sm border-white/20 pt-2 border-t">
        <InfrastructureIcon icon={BoltIcon} name="电力" amount={fmt((recipeInfo(run.recipe_id)?.power ?? device.power) * count) + ' kW'} />
        <InfrastructureIcon icon={ChartPieIcon} name="平均利用率" amount={percent(run.utilization)} />
        <InfrastructureIcon icon={Squares2X2Icon} name="设备占地" amount={fmt(device.width * device.length * count) + ' 格'} />
      </div>
      {vertical && <Handle id={output} type="source" isConnectable={false} position={Position.Bottom} style={dot(output)} />}
    </div>
  )
}

function InfrastructureIcon({ icon: Icon, name, amount }: { icon: typeof BoltIcon; name: string; amount: string }) {
  return <div className="text-center text-gray-300" title={name + ' ' + amount}>
    <Icon aria-label={name} className="size-4 mx-auto mb-0.5 text-gray-400" />
    {amount}
  </div>
}

export function PortNodeView({ data: { product, label, rate, vertical } }: NodeProps<PortNode>) {
  const { show } = useContext(Highlight)
  return <div className="recipe-node relative h-full bg-gray-800 border border-white/10 rounded-lg shadow-md">
    {label !== '外部供应' && <Handle id={product} type="target" isConnectable={false}
      position={vertical ? Position.Top : Position.Left} style={dot(product)} />}
    <div className="text-center mx-2 py-1.5 text-gray-300 border-b border-white/20 text-sm">{label}</div>
    <button className="nodrag flex w-full items-center justify-center gap-2 py-2 hover:brightness-125"
      onClick={() => show(product)}>
      <ProductIcon id={product} size={36} />
      <span className="text-left leading-tight">{materialName(product)}
        <strong className="block mt-1" style={{ color: color(product) }}>{fmtRate(product, rate)}</strong>
      </span>
    </button>
    {label !== '净输出' && <Handle id={product} type="source" isConnectable={false}
      position={vertical ? Position.Bottom : Position.Right} style={dot(product)} />}
  </div>
}
