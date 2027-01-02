import { MachineBadge, ProductIcon } from './Icons'
import { fmtRate, machine, materialName, percent, type Plan, type Rates } from './model'

export function Balance({ plan }: { plan: Plan }) {
  const { gross_rates, internal_flow, external_inputs, net_outputs } = plan
  const products = new Set([gross_rates, internal_flow, external_inputs, net_outputs].flatMap(Object.keys))
  const rates = (items: Rates) => Object.entries(items).map(([id, v]) => materialName(id) + ' ' + fmtRate(id, v, '')).join('、') || '—'

  return <div className="balance grow overflow-auto p-6">
    <h2>物料平衡 <span className="text-gray-400 text-sm font-normal">每分钟</span></h2>
    <table><thead><tr><th>物料</th><th>自产</th><th>外供</th><th>内部消耗</th><th>净输出</th></tr></thead>
      <tbody>{[...products].map(id =>
        <tr key={id}>
          <th><span className="flex items-center gap-2"><ProductIcon id={id} />{materialName(id)}</span></th>
          {[gross_rates, external_inputs, internal_flow, net_outputs].map((values, i) =>
            <td key={i}>{fmtRate(id, values[id] ?? 0, '')}</td>)}
        </tr>)}</tbody>
    </table>
    <h2>生产设备</h2>
    {plan.recipe_runs.length ? <table>
      <thead><tr><th>设备</th><th>数量</th><th>输入 / 分</th><th>产出 / 分</th><th>平均利用率</th></tr></thead>
      <tbody>{plan.recipe_runs.map(run =>
        <tr key={run.recipe_id}><th><span className="flex items-center gap-2">
          <MachineBadge id={run.machine_id} />
          {machine(run.machine_id)?.name}
        </span></th><td>{run.machine_count} 台</td>
          <td>{rates(run.input_rates)}</td><td>{rates(run.output_rates)}</td><td>{percent(run.utilization)}</td>
        </tr>)}</tbody>
    </table> : <p className="text-gray-400 mt-2">全部物料由外部供应</p>}
  </div>
}
