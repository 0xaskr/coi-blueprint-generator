// Sextant app/factory/graph/sidebar.tsx · adapted 2026-12-27 · GPL-3.0-only
import { Switch } from '@headlessui/react'
import {
  ArrowLeftStartOnRectangleIcon, ArrowPathIcon, ArrowRightEndOnRectangleIcon,
  ArrowsPointingInIcon, CheckIcon, ChevronDownIcon, Cog6ToothIcon, PlusIcon, XMarkIcon,
} from '@heroicons/react/24/outline'
import { PlayIcon } from '@heroicons/react/24/solid'
import { useState, type ReactNode } from 'react'
import { ProductIcon } from './Icons'
import ProductSelector from './ProductSelector'
import ResearchPicker from './ResearchPicker'
import {
  fmt, machine, materialName, materials, recipeCandidates, recipeInfo, technologyInfo,
  type Plan, type RateRow, type Settings, usingGameData, versionInfo,
} from './model'

const examples = [
  { target: { id: 'Product_Bread', rate: '24' }, supply: [{ id: 'Product_Wheat', rate: '16' }] },
  { target: { id: 'Product_Cement', rate: '9' }, supply: [
    { id: 'Product_Limestone', rate: '27' }, { id: 'Product_Coal', rate: '4.5' },
  ] },
]

type GoalCardProps = {
  goal: RateRow
  resultCount?: number
  status: string
  input: boolean
  onUpdate: (goal: RateRow) => void
  onEdit: () => void
  onRemove: () => void
  recipe?: ReactNode
}

function GoalCard({ goal, input, resultCount, status, onUpdate, onEdit, onRemove, recipe }: GoalCardProps) {
  const name = materialName(goal.id)
  const fulfilled = resultCount !== undefined && (input || resultCount >= +goal.rate)
  return <div data-goal-fulfilled={fulfilled || undefined}
    className="output-goal min-w-0 overflow-hidden">
    <div className="flex items-center justify-between gap-2 px-2.5 py-2">
      <button type="button" className="flex grow items-center gap-1.5 hover:text-blue-300"
        onClick={onEdit} title="更换物品">
        <ProductIcon id={goal.id} size={32} />
        <span className="font-medium">{name}</span>
        <ChevronDownIcon className="size-3.5 text-gray-400"/>
      </button>
      <input className="w-19 shrink-0 text-right" type="number" inputMode="decimal" step="any"
        min="0" required aria-label={name + (input ? '外供上限' : '目标净产量')}
        value={goal.rate} onChange={e => onUpdate({ ...goal, rate: e.target.value })} />
      <button type="button" className="text-gray-400 hover:text-red-300" title="移除"
        aria-label={'移除' + name + (input ? '外供' : '目标')} onClick={onRemove}>
        <XMarkIcon className="size-4" />
      </button>
    </div>
    {recipe}
    <div className="goal-rate flex items-center gap-1.5 px-3 py-1.5 text-xs">
      {resultCount === undefined ? status : <>
        <span className="mr-auto">{input ? '实际外供' : '预计净输出'}</span>
        {fulfilled && <CheckIcon className="size-3.5" />}
        <span>{fmt(resultCount)} / 分钟</span>
      </>}
    </div>
  </div>
}

type Props = {
  settings: Settings
  plan?: Plan
  busy: boolean
  error: string
  onEdit: (change: Partial<Settings>) => void
  onRun: (mode: 'plan' | 'generate') => void
  onExample: (settings: Settings) => void
  onCancel: () => void
  onReset: () => void
}

export function Sidebar({ settings, plan, busy, error, onEdit, onRun, onExample, onCancel, onReset }: Props) {
  type Kind = 'targets' | 'supply'
  const [picker, setPicker] = useState<{kind: Kind; index: number}>()
  const tech = technologyInfo()
  const version = versionInfo()
  const research = tech.available && tech.nodes?.length ? tech.nodes : undefined
  const presets = usingGameData() ? examples.filter(({ target, supply }) =>
    [target, ...supply].every(row => materials.includes(row.id))) : []
  const available = (kind: Kind, index: number) =>
    materials.filter(id => !settings[kind].some((row, i) => i !== index && row.id === id))

  function update(kind: Kind, index: number, value?: RateRow) {
    const rows = settings[kind].slice()
    if (value) rows[index] = value
    else rows.splice(index, 1)
    onEdit({ [kind]: rows })
  }

  function recipeChoice(output: string) {
    const choices = recipeCandidates(output)
    if (choices.length < 2) return null
    const locked = settings.lockedRecipes[output]
    const selected = locked ?? plan?.recipe_runs.find(run => run.output_rates[output])?.recipe_id
    const name = materialName(output)
    function select(id?: string) {
      const lockedRecipes = { ...settings.lockedRecipes }
      if (id) lockedRecipes[output] = id
      else delete lockedRecipes[output]
      onEdit({ lockedRecipes })
    }
    return <div key={output} className="flex min-w-0 gap-2 px-2.5 pb-2 items-center text-xs">
      <select aria-label={name + '配方'} className="min-w-0 flex-1" value={selected ?? ''} title={selected}
        onChange={e => select(e.target.value)}>
        <option value="">自动选择配方</option>
        {choices.map(recipe => {
          const inputs = Object.keys(recipe.inputs).map(materialName).join('、')
          const label = recipe.primary_output ? machine(recipe.machine)?.name : recipe.name
          return <option key={recipe.id} value={recipe.id}>
            {label ?? recipe.name}{inputs && ' ← ' + inputs}
          </option>
        })}
      </select>
      <button type="button" className={locked ? 'text-amber-300' : 'text-teal-300'} disabled={!selected}
        aria-label={(locked ? '解除锁定' : '锁定') + name + '配方'} title={locked ? '恢复自动选择' : '锁定当前配方'}
        onClick={() => select(locked ? undefined : selected)}>{locked ? '已锁定' : '自动'}</button>
    </div>
  }

  function goals(kind: Kind) {
    const rows = settings[kind]
    const input = kind === 'supply'
    const rates = plan?.feasible ? (input ? plan.external_inputs : plan.net_outputs) : undefined
    const status = busy ? '计算中…' : error ? '计算失败' : plan ? '方案不可行' : '待计算'
    return <section>
      <div className="flex items-center mb-1">
        <h2>{input
          ? <><ArrowRightEndOnRectangleIcon/>外部输入</>
          : <><ArrowLeftStartOnRectangleIcon/>目标输出</>}</h2>
        <span className="ml-auto text-xs text-gray-400">{input ? '上限' : '目标'} / 分钟</span>
      </div>
      <div className="grid gap-2">
        {rows.map((goal, i) => (
          <GoalCard key={goal.id} goal={goal} input={input} status={status}
            recipe={!input && recipeChoice(goal.id)}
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
      {input && usingGameData() && <p className="text-xs text-gray-400">未指定时按规则自动外供，填 0 可禁止。</p>}
    </section>
  }

  function recipeChoices() {
    const outputs = new Set(Object.keys(settings.lockedRecipes))
    for (const run of plan?.recipe_runs ?? []) {
      if (settings.targets.some(row => run.output_rates[row.id])) continue
      const output = Object.keys(run.output_rates).find(id => plan?.internal_flow[id])
        ?? recipeInfo(run.recipe_id)?.primary_output
      if (output && recipeCandidates(output).length > 1) outputs.add(output)
    }
    for (const target of settings.targets) outputs.delete(target.id)
    if (!outputs.size && !research) return null
    return <div className="grid gap-2">
      {research && <ResearchPicker nodes={research} completed={settings.completedTech}
        onChange={completedTech => onEdit({ completedTech })} />}
      {[...outputs].map(output => <div key={output} className="min-w-0 rounded border border-gray-700 bg-gray-800">
        <div className="px-2.5 py-2">{materialName(output)}</div>
        {recipeChoice(output)}
      </div>)}
    </div>
  }

  return <form className="sidebar flex flex-col h-full" onSubmit={e => { e.preventDefault(); onRun('generate') }}>
    <div className="overflow-y-auto grow min-h-0">
      {!!presets.length && <div className="preset-bar">
        <span>快速示例</span>
        {presets.map(({ target, supply }) =>
          <button type="button" key={target.id} disabled={busy} title="替换目标和外供后生成蓝图"
            onClick={() => onExample({ ...settings, targets: [target], supply })}>
            <ProductIcon id={target.id} size={20}/>{materialName(target.id)} {target.rate}
          </button>)}
      </div>}
      {goals('targets')}
      {goals('supply')}
      {usingGameData() && <section>
        <h2><ArrowsPointingInIcon/>最小化 XY 占地</h2>
        <p className="text-[13px] text-gray-400">满足产量和连线要求后，先最小化面积，同面积优先接近正方形，再缩短线路。</p>
        <div className="grid grid-cols-[1fr_auto] gap-3 text-gray-300">
          <label className="grid gap-1.5 min-w-0">
            紧凑搜索
            <select className="min-w-0" value={settings.layoutIterations} title="每种连接方案的基础预算。复杂产线会追加分组搜索，安装加速器后可多进程并行，深入档可能需要几分钟。"
              onChange={e => onEdit({ layoutIterations: +e.target.value })}>
              <option value={300}>快速 · 300 次</option>
              <option value={3000}>标准 · 3,000 次</option>
              <option value={30000}>深入 · 30,000 起</option>
            </select>
          </label>
          <label className="grid gap-1.5">
            运输等级
            <select value={settings.transportTier} title="平带最高 T3，散货带和管道最高 T4，熔融金属槽不分等级。"
              onChange={e => onEdit({ transportTier: +e.target.value })}>
              {[1, 2, 3, 4].map(tier => <option key={tier} value={tier}>T{tier}{tier === 3 && ' · 默认'}</option>)}
            </select>
          </label>
        </div>
        {settings.transportTier === 4 && <p className="text-xs text-gray-400">平带最高 T3，散货带和管道使用 T4。</p>}
        <p className="text-xs text-gray-400">进出厂同料共仓，吞吐不足时增仓。剩余废气就近接烟囱，全部设备计入占地。</p>
      </section>}
      <section className="grid gap-3">
        <h2><Cog6ToothIcon/>配方与科技</h2>
        {recipeChoices()}
        {usingGameData() ? <label className="flex items-center justify-between text-gray-300">
          机器阶段上限
          <select className="w-29" value={settings.maxTier}
            onChange={e => onEdit({ maxTier: e.target.value })}>
            <option value="">自动</option>
            {(tech.tier_options ?? []).map(tier =>
              <option key={tier} value={tier}>阶段 {tier}</option>)}
          </select>
        </label> : <label className="flex items-center justify-between text-gray-300">
          解锁高级甲机
          <Switch aria-label="解锁高级甲机" checked={settings.advanced} onChange={advanced => onEdit({ advanced })}
            className="group inline-flex h-5 w-9 items-center rounded-full bg-gray-700 data-checked:bg-teal-600">
            <span className="translate-x-1 group-data-checked:translate-x-5 size-3 rounded-full bg-white transition"/>
          </Switch>
        </label>}
        <label className="flex items-center justify-between text-gray-300">
          电力上限 (kW)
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
        {usingGameData() && <div className="text-xs text-gray-400 grid gap-1">
          <p>{tech.tier_description}</p>
          <p>{tech.description ?? '真实科技解锁图未导出，阶段上限只用于规划约束。'}</p>
          {version && <p>{version.game_version} · {version.steam_build
            ? '原型 Steam Build ' + version.steam_build : '缺少原型快照'}
            {!!version.native_recipe_count && ' · 原版核对 ' + version.native_recipe_count + ' 条配方'}
            {version.verified_on && ' · ' + version.verified_on}
            {!version.community_build_verified && '。社区数据构建未核验。'}</p>}
        </div>}
      </section>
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
