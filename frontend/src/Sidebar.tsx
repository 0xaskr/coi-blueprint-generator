// Sextant app/factory/graph/sidebar.tsx · adapted 2026-12-27 · GPL-3.0-only
import { Switch } from '@headlessui/react'
import { ArrowPathIcon, CheckIcon, ChevronDownIcon, PlusIcon, XMarkIcon } from '@heroicons/react/24/outline'
import { PlayIcon } from '@heroicons/react/24/solid'
import { useState } from 'react'
import { ProductIcon } from './Icons'
import ProductSelector from './ProductSelector'
import ResearchPicker from './ResearchPicker'
import {
  fmt, materialName, materials, machine, recipeCandidates, recipeInfo, technologyInfo,
  type Plan, type RateRow, type Settings, usingGameData, versionInfo,
} from './model'

type GoalCardProps = {
  goal: RateRow
  resultCount?: number
  status: string
  input: boolean
  onUpdate: (goal: RateRow) => void
  onEdit: () => void
  onRemove: () => void
}

function GoalCard({ goal, input, resultCount, status, onUpdate, onEdit, onRemove }: GoalCardProps) {
  const name = materialName(goal.id)
  const fulfilled = resultCount !== undefined && (input || resultCount >= +goal.rate)
  return <div data-goal-fulfilled={fulfilled || undefined}
    className="output-goal rounded border border-gray-700 bg-gray-800 overflow-hidden">
    <div className="flex items-center justify-between gap-2 px-2.5 py-2">
      <button type="button" className="flex items-center gap-1.5 hover:text-blue-300"
        onClick={onEdit} title="更换物品">
        <ProductIcon id={goal.id} />
        <span className="font-medium">{name}</span>
        <ChevronDownIcon className="size-3.5 text-gray-400"/>
      </button>
      <input className="w-19 text-right" type="number" inputMode="decimal" step="any"
        min="0" required aria-label={name + (input ? '外供上限' : '目标净产量')}
        value={goal.rate} onChange={e => onUpdate({ ...goal, rate: e.target.value })} />
      <button type="button" className="text-gray-400 hover:text-red-300" title="移除"
        aria-label={'移除' + name + (input ? '外供' : '目标')} onClick={onRemove}>
        <XMarkIcon className="size-4" />
      </button>
    </div>
    {resultCount === undefined ? <div className="text-xs px-3 py-1 text-gray-400">{status}</div> : (
      <div className={`flex items-center justify-end gap-1.5 px-3 py-1 text-xs
        ${fulfilled ? 'bg-green-900/60 text-green-200' : 'bg-red-900/60 text-red-200'}`}>
        <span className="mr-auto">{input ? '实际外供' : '净输出'}</span>
        {fulfilled && <CheckIcon className="size-3.5" />}
        <span>{fmt(resultCount)} / 分钟</span>
      </div>
    )}
  </div>
}

type Props = {
  settings: Settings
  plan?: Plan
  busy: boolean
  error: string
  onEdit: (change: Partial<Settings>) => void
  onRun: (mode: 'plan' | 'generate') => void
  onCancel: () => void
  onReset: () => void
}

export function Sidebar({ settings, plan, busy, error, onEdit, onRun, onCancel, onReset }: Props) {
  type Kind = 'targets' | 'supply'
  const [picker, setPicker] = useState<{kind: Kind; index: number}>()
  const tech = technologyInfo()
  const version = versionInfo()
  const research = tech.available && tech.nodes?.length ? tech.nodes : undefined
  const available = (kind: Kind, index: number) =>
    materials.filter(id => !settings[kind].some((row, i) => i !== index && row.id === id))

  function update(kind: Kind, index: number, value?: RateRow) {
    const rows = settings[kind].slice()
    if (value) rows[index] = value
    else rows.splice(index, 1)
    onEdit({ [kind]: rows })
  }

  function goals(kind: Kind, title: string) {
    const rows = settings[kind]
    const input = kind === 'supply'
    const rates = plan?.feasible ? (input ? plan.external_inputs : plan.net_outputs) : undefined
    const status = busy ? '计算中…' : error ? '计算失败' : plan ? '方案不可行' : '待计算'
    return <section>
      <div className="flex items-center mb-2">
        <h2>{title}</h2>
        <span className="ml-auto text-xs text-gray-400">{input ? '上限' : '目标'} / 分钟</span>
      </div>
      <div className="grid gap-2">
        {rows.map((goal, i) => (
          <GoalCard key={goal.id} goal={goal} input={input} status={status}
            resultCount={rates && (rates[goal.id] ?? 0)}
            onUpdate={row => update(kind, i, row)}
            onEdit={() => setPicker({ kind, index: i })}
            onRemove={() => update(kind, i)} />
        ))}
        {rows.length < materials.length &&
          <button type="button" className="add-item" onClick={() => setPicker({ kind, index: rows.length })}>
            <PlusIcon className="size-4"/>{input ? '添加外供物品' : '添加目标物品'}
          </button>}
      </div>
    </section>
  }

  function recipeChoices() {
    if (!plan?.recipe_runs.length && !research) return null
    return <section>
      <div className="flex items-center mb-2">
        <h2>配方与科技</h2>
        {!!plan?.recipe_runs.length && <span className="ml-auto text-xs text-gray-400">可锁定替代配方</span>}
      </div>
      <div className="grid gap-2">
        {research && <ResearchPicker nodes={research} completed={settings.completedTech}
          onChange={completedTech => onEdit({ completedTech })} />}
        {plan?.recipe_runs.map(run => {
          const output = recipeInfo(run.recipe_id)?.primary_output
            ?? Object.keys(run.output_rates).find(id => recipeCandidates(id).length > 1)
            ?? Object.keys(run.output_rates)[0]
          const choices = recipeCandidates(output)
          if (!output || choices.length < 2) return null
          const selected = settings.lockedRecipes[output] ?? run.recipe_id
          return <label key={run.recipe_id} className="grid gap-1 rounded border border-gray-700 bg-gray-800 px-2.5 py-2 text-xs">
            <span className="flex items-center justify-between gap-2 text-gray-300">
              <span>{materialName(output)}</span>
              <span className="text-gray-500">{machine(run.machine_id)?.name ?? run.machine_id}</span>
            </span>
            <select value={selected} onChange={e => onEdit({
              lockedRecipes: { ...settings.lockedRecipes, [output]: e.target.value },
            })}>
              {choices.map(recipe => <option key={recipe.id} value={recipe.id}>
                {recipe.name}{recipe.tier ? ` · 阶段 ${recipe.tier}` : ''}
              </option>)}
            </select>
          </label>
        })}
      </div>
    </section>
  }

  return <form className="sidebar flex flex-col h-full" onSubmit={e => { e.preventDefault(); onRun('generate') }}>
    <div className="overflow-y-auto grow min-h-0">
      {goals('targets', '生产目标')}
      {goals('supply', '外部供应')}
      <section>
        <h2>地块尺寸</h2>
        <div className="flex items-end gap-3 mt-2 text-gray-300">
          <label className="min-w-0">宽度
            <input type="number" min="1" required className="w-full mt-1" value={settings.width}
              onChange={e => onEdit({ width: e.target.value })} />
          </label>
          <span className="mb-2 text-gray-400">×</span>
          <label className="min-w-0">长度
            <input type="number" min="1" required className="w-full mt-1" value={settings.length}
              onChange={e => onEdit({ length: e.target.value })} />
          </label>
        </div>
      </section>
      <section className="grid gap-3">
        <h2>科技与资源</h2>
        {usingGameData() ? <>
          <label className="flex items-center justify-between text-gray-300">
            机器阶段上限
            <select className="w-29" value={settings.maxTier}
              onChange={e => onEdit({ maxTier: e.target.value })}>
              <option value="">自动</option>
              {(tech.tier_options ?? []).map(tier =>
                <option key={tier} value={tier}>阶段 {tier}</option>)}
            </select>
          </label>
          <div className="text-xs text-gray-400 grid gap-1">
            <p>{tech.tier_description}</p>
            {version && <p>社区数据 {version.game_version} · {version.steam_build
              ? '原型 Steam Build ' + version.steam_build : '缺少原型快照'}
              {!version.community_build_verified && '。社区数据构建未核验。'}</p>}
            <p className="text-amber-300">{tech.description ?? '真实科技解锁图未导出，阶段上限只用于规划约束。'}</p>
          </div>
        </> : <label className="flex items-center justify-between text-gray-300">
          解锁高级甲机
          <Switch aria-label="解锁高级甲机" checked={settings.advanced} onChange={advanced => onEdit({ advanced })}
            className="group inline-flex h-5 w-9 items-center rounded-full bg-gray-700 data-checked:bg-teal-600">
            <span className="translate-x-1 group-data-checked:translate-x-5 size-3 rounded-full bg-white transition"/>
          </Switch>
        </label>}
        <label className="flex items-center justify-between text-gray-300">
          电力上限
          <input type="number" step="any" min="0" className="w-29 text-right" placeholder="不限制"
            value={settings.power} onChange={e => onEdit({ power: e.target.value })}/>
        </label>
        {settings.power && <label className="flex justify-between items-center text-gray-300">
          超出预算时
          <select className="w-29" value={settings.strict ? 'strict' : 'planning'}
            onChange={e => onEdit({ strict: e.target.value === 'strict' })}>
            <option value="strict">排除方案</option>
            <option value="planning">显示差额</option>
          </select>
        </label>}
      </section>
      {recipeChoices()}
    </div>
    <div className="shrink-0 border-t border-gray-700 p-4 grid gap-2 bg-zinc-950">
      {error && <div className="md:hidden text-amber-300" role="alert">{error}</div>}
      {busy ? <button type="button" className="action" onClick={onCancel}>取消计算</button> :
        <button className="action primary" type="submit"><PlayIcon className="size-4" />生成蓝图</button>}
      <div className="flex gap-2">
        <button className="action grow" type="button" disabled={busy} onClick={() => onRun('plan')}>仅规划生产</button>
        <button className="action" type="button" onClick={onReset} title="恢复示例目标" aria-label="恢复示例目标"><ArrowPathIcon className="size-4"/></button>
      </div>
    </div>
    {picker && <ProductSelector available={available(picker.kind, picker.index)}
      onClose={() => setPicker(undefined)}
      onSelect={id => {
        const { kind, index } = picker
        update(kind, index, { id, rate: settings[kind][index]?.rate ?? '10' })
        setPicker(undefined)
      }} />}
  </form>
}
