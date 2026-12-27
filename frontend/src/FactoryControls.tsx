import {
  BoltIcon, CheckCircleIcon, CircleStackIcon, CubeIcon, ExclamationTriangleIcon,
  MapIcon, RectangleGroupIcon, ShareIcon, TableCellsIcon,
} from '@heroicons/react/24/outline'
import { fmt, geometryProblem, type Result } from './model'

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
  return <div className="factoryActions flex flex-wrap items-center gap-x-4 border-b border-gray-700">
    <nav className="flex grow">
      {views.map(([key, label, Icon]) =>
        <button key={key} aria-pressed={view === key} onClick={() => setView(key)}
          title={key === 'layout' && !preview ? problem || '生成蓝图后查看预览' : label}
          disabled={key === 'layout' && !preview}>
          <Icon className="size-4"/>{label}
        </button>)}
    </nav>
    <div className="stats flex items-center justify-end gap-3 px-4 text-sm">
      {plan && <>
        <span title="设备数量"><CubeIcon />{plan.machine_count} 台</span>
        <span title="电力需求"><BoltIcon className="text-amber-400" />电力 {fmt(plan.resource_usage.power ?? 0)}</span>
      </>}
      {blueprint && <>
        <span title="内部线路"><RectangleGroupIcon />{blueprint.connections.length} 条</span>
        <span title="地块尺寸" className="max-xl:hidden"><CircleStackIcon />{blueprint.width} × {blueprint.length}</span>
      </>}
      <span role="status" className={status ? 'text-amber-300' : ok ? 'text-green-300' : 'text-red-300'}>
        {status || (ok ? <><CheckCircleIcon/>{blueprint ? '内部几何校验通过' : '生产可行'}</>
          : <><ExclamationTriangleIcon/>{problem || '规划不可行'}</>)}
      </span>
    </div>
  </div>
}
