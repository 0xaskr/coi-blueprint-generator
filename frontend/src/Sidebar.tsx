// Sextant app/factory/graph/sidebar.tsx · adapted 2026-12-27 · GPL-3.0-only
import { Switch } from '@headlessui/react'
import {
  ArrowLeftStartOnRectangleIcon, ArrowPathIcon, ArrowRightEndOnRectangleIcon,
  CalculatorIcon, CheckIcon, ChevronDownIcon, Cog6ToothIcon, PlusIcon, XMarkIcon,
} from '@heroicons/react/24/outline'
import { PlayIcon } from '@heroicons/react/24/solid'
import { useMemo, useState, type ReactNode } from 'react'
import { ProductIcon } from './Icons'
import ProductSelector from './ProductSelector'
import RecipePicker from './RecipePicker'
import ResearchPicker from './ResearchPicker'
import { lockedPrototypes, type ResearchSync } from './research'
import {
  calculationOptions, fmtRate, isPower, machine, materialName, materials, quickExamples, recipeCandidates, recipeInfo, recipeUnlocked, technologyInfo,
  type Plan, type RateRow, type Settings, usingGameData, versionInfo,
} from './model'

type GoalCardProps = {
  goal: RateRow
  resultCount?: number
  shortfall?: number
  status: string
  input: boolean
  onUpdate: (goal: RateRow) => void
  onEdit: () => void
  onRemove: () => void
  recipe?: ReactNode
}

function GoalCard({ goal, input, resultCount, shortfall = 0, status, onUpdate, onEdit, onRemove, recipe }: GoalCardProps) {
  const name = materialName(goal.id)
  const unused = input && resultCount === 0 && +goal.rate > 0
  const fulfilled = resultCount !== undefined && !unused && (input || resultCount >= +goal.rate)
  const needed = shortfall && +goal.rate > 0 ? Number((+goal.rate + shortfall).toFixed(9)) : 0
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
      {needed ? <>
        <span className="mr-auto">缺 {fmtRate(goal.id, shortfall)}</span>
        <button type="button" className="text-teal-300 hover:underline"
          onClick={() => onUpdate({ ...goal, rate: String(needed) })}>上限调至 {needed}</button>
      </> : unused ? '当前方案未用到该输入' : resultCount === undefined ? status : <>
        <span className="mr-auto">{input ? '实际外供' : isPower(goal.id) ? '计划发电功率' : '预计净输出'}</span>
        {fulfilled && <CheckIcon className="size-3.5" />}
        <span>{fmtRate(goal.id, resultCount)}</span>
      </>}
    </div>
  </div>
}

type Props = {
  settings: Settings
  sync: ResearchSync
  plan?: Plan
  busy: boolean
  error: string
  saveFailed: boolean
  onEdit: (change: Partial<Settings>) => void
  onRun: (mode: 'plan' | 'generate') => void
  onExample: (settings: Settings) => void
  onCancel: () => void
  onReset: () => void
}

export function Sidebar({ settings, sync, plan, busy, error, saveFailed, onEdit, onRun, onExample, onCancel, onReset }: Props) {
  type Kind = 'targets' | 'supply'
  const [picker, setPicker] = useState<{kind: Kind; index: number}>()
  const [pickingRecipe, setPickingRecipe] = useState(false)
  const tech = technologyInfo()
  const version = versionInfo()
  const research = tech.available && tech.nodes?.length ? tech.nodes : undefined
  const unavailable = useMemo(() => lockedPrototypes(research ?? [], settings.completedTech),
    [research, settings.completedTech])
  const presets = quickExamples()
  const available = (kind: Kind, index: number) =>
    materials.filter(id => !settings[kind].some((row, i) => i !== index && row.id === id))

  function update(kind: Kind, index: number, value?: RateRow) {
    const rows = settings[kind].slice()
    if (value) rows[index] = value
    else rows.splice(index, 1)
    onEdit({ [kind]: rows })
  }

  function selectRecipe(output: string, id?: string) {
    const lockedRecipes = { ...settings.lockedRecipes }
    if (id) lockedRecipes[output] = id
    else delete lockedRecipes[output]
    onEdit({ lockedRecipes })
    setPickingRecipe(false)
  }

  function recipeChoice(output: string) {
    const candidates = recipeCandidates(output)
    const choices = candidates.filter(recipe => recipeUnlocked(recipe, unavailable))
    const locked = settings.lockedRecipes[output]
    if (!locked && candidates.length && !choices.length) {
      return <p className="px-2.5 pb-2 text-xs text-amber-300">当前科技尚未解锁可用配方</p>
    }
    if (!locked && candidates.length < 2) return null
    const selected = locked ?? plan?.recipe_runs.find(run => run.output_rates[output])?.recipe_id
    const name = materialName(output)
    return <div key={output} className="flex min-w-0 gap-2 px-2.5 pb-2 items-center text-xs">
      <select aria-label={name + '配方'} className="min-w-0 flex-1" value={selected ?? ''} title={selected}
        onChange={e => selectRecipe(output, e.target.value)}>
        <option value="">自动选择配方</option>
        {locked && !choices.some(recipe => recipe.id === locked) &&
          <option value={locked} disabled>科技未解锁 · {recipeInfo(locked)?.name ?? locked}</option>}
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
        onClick={() => selectRecipe(output, locked ? undefined : selected)}>{locked ? '已锁定' : '自动'}</button>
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
        <span className="ml-auto text-xs text-gray-400">{input ? '上限' : '目标'}{rows.some(row => isPower(row.id)) ? '（电力按 kW）' : ' / 分钟'}</span>
      </div>
      <div className="grid gap-2">
        {rows.map((goal, i) => (
          <GoalCard key={goal.id} goal={goal} input={input} status={status}
            recipe={!input && recipeChoice(goal.id)}
            resultCount={rates && (rates[goal.id] ?? 0)}
            shortfall={input && !settings.targets.some(row => row.id === goal.id)
              ? plan?.shortfalls?.[goal.id] : undefined}
            onUpdate={row => update(kind, i, row)}
            onEdit={() => setPicker({ kind, index: i })}
            onRemove={() => update(kind, i)} />
        ))}
        {rows.length < materials.length &&
          <button type="button" className="add-item" onClick={() => setPicker({ kind, index: rows.length })}>
            <PlusIcon className="size-4"/>{input ? '添加外供物品' : '添加目标物品'}
          </button>}
      </div>
      {input && usingGameData() && <p className="text-xs text-gray-400">外供不影响配方排序。足量时跳过上游，不足时只补产差额。填 0 禁止该项外供。</p>}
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
    if (!outputs.size) return null
    return <div className="grid gap-2">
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
      {research && <ResearchPicker nodes={research} sync={sync} />}
      {goals('targets')}
      {goals('supply')}
      <section className="grid gap-3">
        <div className="flex items-center justify-between">
          <h2><Cog6ToothIcon/>配方</h2>
          <button type="button" className="flex items-center gap-1 text-teal-300 hover:text-teal-100"
            onClick={() => setPickingRecipe(true)}><PlusIcon className="size-4"/>手动选择配方</button>
        </div>
        {recipeChoices()}
        {!usingGameData() && <label className="flex items-center justify-between text-gray-300">
          解锁高级甲机
          <Switch aria-label="解锁高级甲机" checked={settings.advanced} onChange={advanced => onEdit({ advanced })}
            className="group inline-flex h-5 w-9 items-center rounded-full bg-gray-700 data-checked:bg-teal-600">
            <span className="translate-x-1 group-data-checked:translate-x-5 size-3 rounded-full bg-white transition"/>
          </Switch>
        </label>}
        {usingGameData() && <div className="text-xs text-gray-400 grid gap-1">
          {tech.description && <p>{tech.description}</p>}
          {version && <p>{version.game_version} · {version.steam_build
            ? '原型 Steam Build ' + version.steam_build : '缺少原型快照'}
            {!!version.native_recipe_count && ' · 原版核对 ' + version.native_recipe_count + ' 条配方'}
            {version.verified_on && ' · ' + version.verified_on}
            {!version.community_build_verified && '。社区数据构建未核验。'}</p>}
        </div>}
      </section>
    </div>
    <div className="shrink-0 border-t border-gray-700 p-4 grid gap-2 bg-zinc-950">
      {usingGameData() && <div className="flex items-center justify-between gap-2 mb-1">
        <h2 id="calculation-count" className="flex items-center gap-2 shrink-0"><CalculatorIcon/>计算次数</h2>
        <select aria-labelledby="calculation-count" className="min-w-0" value={settings.layoutIterations}
          title="每种连接方案的基础次数。复杂产线会追加搜索。"
          onChange={e => onEdit({ layoutIterations: +e.target.value })}>
          {calculationOptions.map(({ value, label }) => <option key={value} value={value}>{label}</option>)}
        </select>
      </div>}
      {saveFailed && <p className="text-xs text-amber-300" role="status">浏览器未能保存更改，刷新后可能丢失。</p>}
      {error && <div className="md:hidden text-amber-300" role="alert">{error}</div>}
      {busy ? <button type="button" className="action" onClick={onCancel}>取消计算</button> :
        <button className="action primary" type="submit"><PlayIcon className="size-4" />生成蓝图</button>}
      <div className="flex gap-2">
        <button className="action grow" type="button" disabled={busy} onClick={() => onRun('plan')}>仅规划生产</button>
        <button className="action" type="button" onClick={onReset} title="恢复示例目标" aria-label="恢复示例目标"><ArrowPathIcon className="size-4"/></button>
      </div>
    </div>
    {pickingRecipe && <RecipePicker settings={settings} plan={plan} unavailable={unavailable}
      onClose={() => setPickingRecipe(false)} onSelect={selectRecipe}/>}
    {picker && <ProductSelector available={available(picker.kind, picker.index)}
      onClose={() => setPicker(undefined)}
      onSelect={id => {
        const { kind, index } = picker
        update(kind, index, { id, rate: settings[kind][index]?.rate ?? '10' })
        setPicker(undefined)
      }} />}
  </form>
}
