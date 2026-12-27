export type Rates = Record<string, number>
export type Point = [number, number, number]
export type Run = {
  recipe_id: string
  machine_id: string
  machine_count: number
  utilization: number
  input_rates: Rates
  output_rates: Rates
}
export type Plan = {
  feasible: boolean
  machine_count: number
  recipe_runs: Run[]
  gross_rates: Rates
  internal_flow: Rates
  external_inputs: Rates
  net_outputs: Rates
  resource_usage: Rates
  diagnostics: string[]
}
export type Entity = {
  id: string
  prototype: string
  position: Point
  width: number
  length: number
  rotation?: number
  mirror?: boolean
  recipe?: string
  ports?: { id: string; material?: string; direction?: number; offset?: Point }[]
}
export type Line = {
  id: string
  material?: string
  source_entity: string
  target_entity: string
  source_port?: string
  target_port?: string
  path: Point[]
  flow?: number
}
export type Blueprint = {
  width: number
  length: number
  entities: Entity[]
  connections: Line[]
}
export type Report = {
  valid: boolean
  issues: { message: string; entity_id?: string; connection_id?: string; location?: Point }[]
}
export type Result = {
  plan?: Plan
  blueprint?: Blueprint | null
  report?: Report | null
  blueprint_code?: string | null
  blueprint_code_diagnostics?: string[]
}

export let materials: string[] = []
let names: Record<string, string> = {}
let productIcons: Record<string, string> = {}
let machineIcons: Record<string, string> = {}
export const materialName = (id: string) => Object.hasOwn(names, id) ? names[id] : id
export function localizeDiagnostic(text: string) {
  return text
    .replace(/\bProduct_[A-Za-z0-9_]+\b/g, id => materialName(id))
    .replace(/资源 power/g, '电力')
}
export const productIcon = (id: string) => productIcons[id]
export const machineIcon = (id: string) => machineIcons[id]
export const machine = (id: string) => activeCatalog?.machines.find(m => m.id === id)
export const fmt = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 3 }).format
export const percent = new Intl.NumberFormat('zh-CN', { style: 'percent', maximumFractionDigits: 1 }).format

export type RateRow = { id: string; rate: string }
export type Settings = {
  targets: RateRow[]
  supply: RateRow[]
  advanced: boolean
  width: string
  length: string
  power: string
  strict: boolean
  maxTier: string
  completedTech?: string[]
  lockedRecipes: Record<string, string>
}

export type ResearchNode = { id: string; parents: string[]; initial: boolean; any_parent: boolean }

export type Catalog = {
  mode: 'synthetic' | 'community_export'
  rule_package: string
  products: { id: string; name: string; icon?: string }[]
  machines: { id: string; name: string; width: number; length: number; power: number; tech?: string; tier?: number; icon?: string }[]
  recipes: CatalogRecipe[]
  version?: { game_version: string; steam_build: string | null; community_build_verified: boolean }
  technology?: {
    available: boolean
    nodes?: ResearchNode[]
    tier_options?: number[]
    tier_description?: string
    description?: string
  }
  defaults: { targets: RateRow[]; supply: RateRow[] }
  request: { progress?: { rule_package?: string; completed_tech?: string[] }; [key: string]: unknown }
  diagnostics?: string[]
}

export type CatalogRecipe = {
  id: string
  name: string
  machine: string
  inputs: Rates
  outputs: Rates
  tier?: number
  primary_output?: string
}

let activeCatalog: Catalog | undefined

export function setCatalog(catalog: Catalog): Settings {
  if (!catalog.rule_package || !catalog.request || !catalog.defaults?.targets || !catalog.defaults.supply) {
    throw Error('本地物料目录缺少规则包或默认配置')
  }
  materials = catalog.products.map(product => product.id)
  names = Object.fromEntries(catalog.products.map(product => [product.id, product.name]))
  productIcons = Object.fromEntries(catalog.products.flatMap(product =>
    product.icon ? [[product.id, product.icon] as const] : []))
  machineIcons = Object.fromEntries(catalog.machines.flatMap(device =>
    device.icon ? [[device.id, device.icon] as const] : []))
  activeCatalog = catalog
  return {
    targets: catalog.defaults.targets.map(row => ({ ...row })),
    supply: catalog.defaults.supply.map(row => ({ ...row })),
    advanced: false,
    width: '64',
    length: '16',
    power: '',
    strict: true,
    maxTier: '',
    lockedRecipes: {},
  }
}

export function usingGameData() {
  return activeCatalog?.mode === 'community_export'
}

export function recipeCandidates(material: string) {
  return activeCatalog?.recipes.filter(recipe => Object.hasOwn(recipe.outputs, material)) ?? []
}

export function recipeInfo(id: string) {
  return activeCatalog?.recipes.find(recipe => recipe.id === id)
}

export function technologyInfo(): NonNullable<Catalog['technology']> {
  return activeCatalog?.technology ?? { available: false }
}

export const versionInfo = () => activeCatalog?.version

function rates(rows: RateRow[]) {
  const values: Rates = {}
  for (const { id, rate } of rows) {
    if (!Number.isFinite(+rate) || +rate <= 0) throw Error(materialName(id) + '的数量必须大于 0')
    if (id in values) throw Error('重复选择了' + materialName(id))
    values[id] = +rate
  }
  return values
}

export function request(settings: Settings) {
  if (!activeCatalog) throw Error('请先加载本地物料目录')
  const { request: activeRequest, mode } = activeCatalog
  const { targets, supply, width, length, power, advanced, strict, maxTier, lockedRecipes } = settings
  if (!targets.length) throw Error('请至少添加一个生产目标')
  if (![+width, +length].every(n => Number.isSafeInteger(n) && n > 0)) {
    throw Error('地块宽度和长度必须是正整数')
  }
  if (power && (!Number.isFinite(+power) || +power < 0)) {
    throw Error('电力上限不能小于 0，留空表示不限制')
  }
  return {
    ...activeRequest,
    targets: rates(targets),
    external_supply: rates(supply),
    locked_recipes: { ...lockedRecipes },
    rectangle: { width: +width, length: +length, height: 1 },
    ...(mode === 'synthetic' && advanced && {
      progress: { ...activeRequest.progress, completed_tech: [...(activeRequest.progress?.completed_tech ?? []), 'advanced'] },
    }),
    ...(mode === 'community_export' && maxTier && { max_machine_tier: +maxTier }),
    ...(mode === 'community_export' && settings.completedTech !== undefined && {
      progress: { ...activeRequest.progress, completed_tech: settings.completedTech },
    }),
    ...(power && { budget: { power: +power }, budget_mode: strict ? 'strict' : 'planning' }),
  }
}

async function post<T>(path: string, body: unknown, signal: AbortSignal): Promise<T> {
  const response = await fetch(path, {
    signal, method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  const result = await response.json()
  if (!response.ok) throw Error(result.error || '请求失败')
  return result
}

export function check(blueprint: Blueprint, signal: AbortSignal) {
  return post<Report>('/validate', blueprint, signal)
}

export function geometryProblem(result: Result) {
  if (!result.blueprint?.entities.length) return '空蓝图'
  if (!result.report) return '未取得几何校验报告'
  if (result.report.valid !== true || result.report.issues?.length !== 0) return '布局冲突'
}

export async function solve(settings: Settings, mode: 'plan' | 'generate', signal: AbortSignal): Promise<Result> {
  const payload = request(settings)
  if (mode === 'plan') return { plan: await post<Plan>('/plan', payload, signal) }
  const generated = await post<Result>('/generate', payload, signal)
  if (generated.blueprint?.entities.length && !generated.report) {
    try {
      generated.report = await check(generated.blueprint, signal)
    } catch (error) {
      if (signal.aborted) throw error
      generated.blueprint_code_diagnostics = [
        ...(generated.blueprint_code_diagnostics ?? []),
        error instanceof Error ? error.message : '未取得几何校验报告',
      ]
    }
  }
  return generated
}
