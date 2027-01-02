import {
  BoltIcon, CheckCircleIcon, CubeIcon, ExclamationTriangleIcon,
  MapIcon, RectangleGroupIcon, ShareIcon, TableCellsIcon,
} from '@heroicons/react/24/outline'
import { fmt, geometryProblem, isDirect, isMiniZip, type Result } from './model'

const views = [
  ['layout', '蓝图预览', MapIcon],
  ['graph', '生产网络', ShareIcon],
  ['balance', '物料平衡', TableCellsIcon],
] as const

export type View = typeof views[number][0]

export function FactoryControls({ result, view, setView, status }: {
  result?: Result
  view: View
  setView: (view: View) => void
  status: string
}) {
  const { plan, blueprint, report } = result ?? {}
  const problem = result && blueprint && geometryProblem(result)
  const preview = !!blueprint?.entities.length && !!report
  const ok = plan?.feasible && !problem
  const junctions = blueprint?.entities.filter(isMiniZip).length ?? 0
  const lifts = blueprint?.entities.filter(e => e.prototype.startsWith('LiftIoPortShape_')).length ?? 0
  const balancers = blueprint?.entities.filter(e => e.prototype.startsWith('Zipper_')).length ?? 0
  const stores = blueprint?.entities.filter(e => e.metadata?.stored_product) ?? []
  const inStores = stores.filter(e => e.metadata?.buffer_side === 'inputs').length
  const storageArea = stores.reduce((sum, e) => sum + e.width * e.length, 0)
  const direct = blueprint?.connections.filter(isDirect).length ?? 0
  return <div className="factoryActions flex flex-wrap items-center gap-x-4 border-b border-gray-700">
    <nav className="flex grow">
      {views.map(([key, label, Icon]) =>
        <button key={key} aria-pressed={view === key} onClick={() => setView(key)}
          title={key === 'layout' && !preview ? problem || '生成蓝图后查看预览' : label}
          disabled={key === 'layout' && !preview}>
          <Icon className="size-4"/>{label}
        </button>)}
    </nav>
    <div className="stats flex flex-wrap items-center justify-end gap-3 px-4 text-sm">
      {plan && <>
        <span title="生产设备数量"><CubeIcon />生产机 {plan.machine_count} 台</span>
        {stores.length > 0 && <span title={`进料仓 ${inStores} 座，出料仓 ${stores.length - inStores} 座。仓库占地已计入 XY 包围盒`}>
          缓冲仓 {stores.length} 座 · {fmt(storageArea)} 格
        </span>}
        {lifts > 0 && <span>升降机 {lifts} 台</span>}
        {balancers > 0 && <span>平衡器 {balancers} 台</span>}
        {junctions > 0 && <span title="分合流器单独计数"><ShareIcon />分合流器 {junctions} 个</span>}
        <span title="电力需求"><BoltIcon className="text-amber-400" />电力 {fmt(plan.resource_usage.power ?? 0)} kW</span>
      </>}
      {blueprint && <span title="相邻端口直连无需铺设运输格">
        <RectangleGroupIcon />连接 {blueprint.connections.length} 条{direct > 0 && ` · 直连 ${direct} 条`}
      </span>}
      <span role="status" className={status ? 'text-amber-300' : ok ? 'text-green-300' : 'text-red-300'}>
        {status || (ok ? <><CheckCircleIcon/>{blueprint ? '内部几何校验通过' : '生产可行'}</>
          : <><ExclamationTriangleIcon/>{problem || '规划不可行'}</>)}
      </span>
    </div>
  </div>
}
