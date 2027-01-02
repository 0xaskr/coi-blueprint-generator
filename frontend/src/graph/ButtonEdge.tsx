// Sextant app/factory/graph/edges/ButtonEdge.tsx · adapted 2026-12-27 · GPL-3.0-only
import { BaseEdge, EdgeLabelRenderer, type EdgeProps, getSmoothStepPath, Position } from '@xyflow/react'
import { memo, useContext } from 'react'
import { color } from '../Icons'
import { fmtRate, materialName } from '../model'
import { Highlight } from './highlight'
import type { FlowEdge } from './network'

function ButtonEdge(props: EdgeProps<FlowEdge>) {
  const { sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition, data, selected } = props
  const [svgPathString, edgeCenterX, edgeCenterY] = getSmoothStepPath({
    sourceX, sourceY, sourcePosition, targetX, targetY, targetPosition, borderRadius: 12,
    centerY: sourcePosition === Position.Bottom && targetY - sourceY > 150 ? sourceY + 38 : undefined,
  })
  const highlight = useContext(Highlight)
  const { product, rate } = data!
  const classes = ['baseEdge']
  if (highlight.product === product || selected) classes.push('highlightFlow')
  else if (highlight.product) classes.push('mutedFlow')
  const stroke = color(product)
  return <>
    <BaseEdge path={svgPathString} style={{ stroke }} className={classes.join(' ')} />
    <EdgeLabelRenderer>
      <button className="nodrag nopan absolute z-10 text-xs font-semibold bg-zinc-950 border rounded px-2 py-1"
        title={materialName(product) + ' ' + fmtRate(product, rate)}
        onClick={() => highlight.show(product)}
        style={{
          transform: `translate(-50%, -50%) translate(${edgeCenterX}px,${edgeCenterY}px)`,
          pointerEvents: 'all', color: stroke, borderColor: stroke,
        }}>{fmtRate(product, rate, '/ 分')}</button>
    </EdgeLabelRenderer>
  </>
}

export default memo(ButtonEdge)
