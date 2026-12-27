import { useNodesInitialized, useReactFlow, useStore, type FitViewOptions } from '@xyflow/react'
import { useEffect } from 'react'

export const controls = {
  'controls.ariaLabel': '画布控制',
  'controls.zoomIn.ariaLabel': '放大',
  'controls.zoomOut.ariaLabel': '缩小',
  'controls.fitView.ariaLabel': '适应画布',
  'controls.interactive.ariaLabel': '切换拖动锁定',
}

export function Viewport({ padding, maxZoom }: FitViewOptions) {
  const ready = useNodesInitialized()
  const width = useStore(s => s.width)
  const height = useStore(s => s.height)
  const { fitView } = useReactFlow()

  // 等所有节点完成测量。拖动节点或手动缩放时保留用户视角。
  useEffect(() => {
    if (ready && width && height) void fitView({ padding, maxZoom })
  }, [ready, width, height, fitView, padding, maxZoom])
  return null
}
