import { MagnifyingGlassIcon } from '@heroicons/react/24/outline'
import { useMemo, useState } from 'react'
import { SelectorDialog } from './Dialog'
import { MachineIcon, ProductIcon } from './Icons'
import {
  fmtRate, isPower, machine, materialName, materials, recipeCandidates, recipeUnlocked,
  type CatalogRecipe, type Plan, type Rates, type Settings,
} from './model'

type Props = {
  settings: Settings
  plan?: Plan
  unavailable: ReadonlySet<string>
  onSelect: (output: string, recipe?: string) => void
  onClose: () => void
}

function ingredients(rates: Rates, recipe: CatalogRecipe) {
  return Object.entries(rates).map(([id, amount]) =>
    <span key={id} className="inline-flex items-center gap-1">
      <ProductIcon id={id} size={20}/>{materialName(id)} <b>{fmtRate(id, isPower(id) ? amount : amount * 60 / (recipe.cycle_seconds ?? 60), '')}</b>
    </span>)
}

export default function RecipePicker({ settings, plan, unavailable, onSelect, onClose }: Props) {
  const [search, setSearch] = useState('')
  const [selected, setSelected] = useState<string>()
  const groups = useMemo(() => {
    const q = search.trim().toLowerCase()
    const matches = (s: string) => s.toLowerCase().includes(q)
    const byProduct = (id: string) => matches(id) || matches(materialName(id))
    const targets = new Set(settings.targets.map(row => row.id))
    const supplied = settings.supply.filter(row => +row.rate > 0)
    const inUse = new Set(plan?.recipe_runs.map(run => run.recipe_id))
    const matchesSupply = (recipe: CatalogRecipe) => supplied.filter(row => recipe.inputs[row.id]).length
    return materials.flatMap(output => {
      const byName = byProduct(output)
      const choices = recipeCandidates(output).filter(recipe => recipeUnlocked(recipe, unavailable) && (
        byName || matches(recipe.id) || matches(recipe.machine) || matches(machine(recipe.machine)?.name ?? '')
        || Object.keys(recipe.inputs).some(byProduct)
      ))
      if (!choices.length) return []
      const locked = settings.lockedRecipes[output]
      choices.sort((a, b) => Number(b.id === locked) - Number(a.id === locked)
        || Number(inUse.has(b.id)) - Number(inUse.has(a.id)) || matchesSupply(b) - matchesSupply(a))
      // 一个配方可能同时产出铁水、矿渣和废气。搜索设备或原料时主产物优先。
      const primary = choices.some(r => !r.primary_output || r.primary_output === output)
      const rank = byName ? 0 : primary ? 1 : 2
      const order = locked ? 0 : targets.has(output) ? 1
        : plan?.internal_flow[output] ? 2 : 3
      return [{ output, choices, rank, order }]
    }).sort((a, b) => a.rank - b.rank || a.order - b.order)
  }, [settings, plan, unavailable, search])
  const current = groups.find(g => g.output === selected) ?? groups[0]
  const output = current?.output
  const locked = settings.lockedRecipes[output]
  return <SelectorDialog isOpen setIsOpen={onClose} title="手动选择配方"
    widthClassName="w-[760px] max-w-[96vw]" heightClassName="h-[min(650px,90dvh)]">
    <div className="recipe-picker">
      <label className="flex gap-2 items-center rounded border border-gray-600 bg-gray-800 px-3 py-2">
        <MagnifyingGlassIcon className="size-5 text-gray-400"/>
        <input type="search" data-autofocus aria-label="搜索产物、原料或设备" placeholder="搜索产物、原料或设备"
          className="min-w-0 flex-1 outline-none" value={search}
          onChange={e => { setSearch(e.target.value); setSelected(undefined) }}/>
      </label>
      {current ? <div className="recipe-columns">
        <div key={'products-' + search} className="recipe-products" role="group" aria-label="配方产物">
          {groups.map(g => <button type="button" key={g.output} aria-pressed={g.output === output}
            onClick={() => setSelected(g.output)}>
            <ProductIcon id={g.output} size={25}/>
            <span className="truncate">{materialName(g.output)}</span>
            <span className="ml-auto text-xs opacity-75">{settings.lockedRecipes[g.output] ? '已锁定' : g.choices.length}</span>
          </button>)}
        </div>
        <div key={output} className="recipe-cards">
          <div className="flex items-center gap-2">
            <ProductIcon id={output} size={28}/><strong>{materialName(output)}</strong>
            {locked && <button type="button" className="ml-auto text-sm text-teal-300"
              onClick={() => onSelect(output)}>恢复自动</button>}
          </div>
          <p className="text-xs text-gray-400">单台满载用量按每分钟显示，电力按 kW 显示。点击锁定，仅在需要生产该物品时生效。</p>
          {current.choices.map(recipe => {
            const active = locked === recipe.id
            const used = plan?.recipe_runs.some(run => run.recipe_id === recipe.id)
            return <button type="button" className="recipe-card" key={recipe.id} aria-pressed={active}
              title={recipe.id} onClick={() => onSelect(output, recipe.id)}>
              <span className="flex items-center gap-2">
                <MachineIcon machineId={recipe.machine} product={output} advanced={false}/>
                <strong>{machine(recipe.machine)?.name ?? recipe.name}</strong>
                <span className="ml-auto text-teal-300">{active ? '已锁定' : used ? '当前使用' : '选用'}</span>
              </span>
              <span className="recipe-flow"><span>投入</span>
                {Object.keys(recipe.inputs).length ? ingredients(recipe.inputs, recipe) : '无'}</span>
              <span className="recipe-flow"><span>产出</span>{ingredients(recipe.outputs, recipe)}</span>
            </button>
          })}
        </div>
      </div> : <p className="m-auto text-gray-400">当前科技下没有匹配的配方</p>}
    </div>
  </SelectorDialog>
}
