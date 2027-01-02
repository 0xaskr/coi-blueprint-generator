export type Rates = Record<string, number>
export type Point = [number, number, number]
export type Run = {
  recipe_id: string
  machine_id: string
  machine_count: number
  utilization: number
  machine_equivalents?: number
  load_fractions?: number[]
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
  shortfalls?: Rates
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
  metadata?: { native_bounds?: number[]; external_input?: string; stored_product?: string; buffer_side?: 'inputs' | 'outputs'; buffer_rate?: number; external_ports?: number }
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

export function isMiniZip(entity: Entity) {
  return entity.prototype.startsWith('MiniZip_IoPortShape_')
}

export function isDirect(line: Line) {
  // 旧版路径可能仅含长直线的两个端点。
  if (line.path.length !== 2) return false
  const [a, b] = line.path
  return a[2] === b[2] && Math.abs(a[0] - b[0]) + Math.abs(a[1] - b[1]) === 1
}

export type Blueprint = {
  width: number
  length: number
  height?: number | null
  entities: Entity[]
  connections: Line[]
  metadata?: {
    layout_mode?: string
    native_diagnostics?: string[]
    pipe_access?: [string, string, number][]
    search?: { dense_workers?: number; dense_joins?: number; dense_moves?: number; dense_diagnostic?: string; iterations: number; total_iterations?: number; feasible: number; total_feasible?: number; method: string; area_proven?: boolean }
  }
}
export type Footprint = {
  x: number
  y: number
  width: number
  length: number
  area: number
  machine_area: number
  route_length: number
}
export type Surface = Pick<Footprint, 'x' | 'y' | 'width' | 'length' | 'area'> & { prototype: string }
export type AppliedStorage = { role: 'inputs' | 'outputs' | 'byproducts'; priority: number; percent: number }
export type Report = {
  valid: boolean
  issues: { message: string; entity_id?: string; connection_id?: string; location?: Point }[]
}
export type Result = {
  plan?: Plan
  blueprint?: Blueprint | null
  report?: Report | null
  footprint?: Footprint | null
  surface?: Surface
  storage_logistics?: Record<string, AppliedStorage>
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
export const isPower = (id: string) => id === 'Product_Virtual_Electricity'
export const fmtRate = (id: string, value: number, unit = '/ 分钟') =>
  [fmt(value), isPower(id) ? 'kW' : unit].filter(Boolean).join(' ')
export const percent = new Intl.NumberFormat('zh-CN', { style: 'percent', maximumFractionDigits: 1 }).format

export type RateRow = { id: string; rate: string }
export const calculationOptions = [
  { value: 300, label: '快速 · 300 次' },
  { value: 3000, label: '标准 · 3,000 次' },
  { value: 30000, label: '深入 · 30,000 次起' },
]
export type Settings = {
  targets: RateRow[]
  supply: RateRow[]
  advanced: boolean
  layoutIterations: number
  completedTech?: string[]
  lockedRecipes: Record<string, string>
}

export type ResearchNode = {
  id: string; parents: string[]; initial: boolean; any_parent: boolean
  name?: string; grid?: [number, number]; items?: string[]; unlocks?: string[]; icon?: string
}

export type Catalog = {
  mode: 'synthetic' | 'community_export'
  rule_package: string
  products: { id: string; name: string; icon?: string }[]
  machines: { id: string; name: string; width: number; length: number; power: number; tech?: string; tier?: number; icon?: string }[]
  recipes: CatalogRecipe[]
  version?: {
    game_version: string
    steam_build: string | null
    community_build_verified: boolean
    native_recipe_count?: number
    verified_on?: string
  }
  technology?: {
    available: boolean
    nodes?: ResearchNode[]
    description?: string
  }
  defaults: { targets: RateRow[]; supply: RateRow[] }
  request: {
    progress?: { rule_package?: string; completed_tech?: string[] }
    preferences?: Record<string, unknown>
    [key: string]: unknown
  }
  diagnostics?: string[]
}

export type CatalogRecipe = {
  id: string
  source_recipe_id?: string
  cycle_seconds?: number
  name: string
  machine: string
  inputs: Rates
  outputs: Rates
  tier?: number
  power?: number | null
  primary_output?: string
  rate_source?: 'prototype_snapshot' | 'community_export'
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
    layoutIterations: 30000,
    lockedRecipes: {},
  }
}

function draftKey(catalog: Catalog) {
  return `coi-blueprint:draft:v1:${catalog.mode}:${catalog.rule_package}`
}

export function saveDraft(catalog: Catalog, settings: Settings | null): boolean {
  try {
    const key = draftKey(catalog)
    if (settings) {
      // 只保存表单，科技进度在下次启动时重新获取。
      const { targets, supply, lockedRecipes, layoutIterations } = settings
      localStorage.setItem(key, JSON.stringify({ targets, supply, lockedRecipes, layoutIterations }))
    } else {
      localStorage.removeItem(key)
    }
    return true
  } catch {
    return false
  }
}

export function loadDraft(catalog: Catalog, defaults: Settings): Settings | undefined {
  try {
    const raw = localStorage.getItem(draftKey(catalog))
    if (!raw) return
    const { targets, supply, lockedRecipes, layoutIterations } = JSON.parse(raw)
    const products = new Set(catalog.products.map(p => p.id))
    // 保留编辑中的空白数量，提交时沿用正常的数量校验。
    const validRows = (rows: unknown): rows is RateRow[] => Array.isArray(rows)
      && rows.every(row => products.has(row?.id) && typeof row.rate === 'string' && Number.isFinite(+row.rate))
      && new Set(rows.map(row => row.id)).size === rows.length
    if (!validRows(targets) || !validRows(supply)) return
    const locks: Record<string, string> = {}
    for (const [output, id] of Object.entries(lockedRecipes ?? {})) {
      if (typeof id === 'string' && products.has(output)
          && catalog.recipes.some(r => r.id === id && Object.hasOwn(r.outputs, output))) locks[output] = id
    }
    return {
      ...defaults, targets, supply, lockedRecipes: locks,
      layoutIterations: calculationOptions.some(option => option.value === layoutIterations)
        ? layoutIterations : defaults.layoutIterations,
    }
  } catch {
    // 浏览器禁用存储或数据损坏时仍可使用默认工作台。
    return undefined
  }
}

export function usingGameData() {
  return activeCatalog?.mode === 'community_export'
}

const examples = [
  { target: { id: 'Product_Bread', rate: '24' }, supply: [{ id: 'Product_Wheat', rate: '16' }] },
  { target: { id: 'Product_Cement', rate: '9' }, supply: [
    { id: 'Product_Limestone', rate: '27' }, { id: 'Product_Coal', rate: '4.5' },
  ] },
]

export function quickExamples() {
  return usingGameData() ? examples.filter(({ target, supply }) =>
    [target, ...supply].every(row => materials.includes(row.id))) : []
}

export function recipeCandidates(material: string) {
  return activeCatalog?.recipes.filter(recipe => Object.hasOwn(recipe.outputs, material)) ?? []
}

export function recipeUnlocked(recipe: CatalogRecipe, unavailable: ReadonlySet<string>) {
  return !unavailable.has(recipe.machine) && !unavailable.has(recipe.source_recipe_id ?? recipe.id)
}

export function recipeInfo(id: string) {
  return activeCatalog?.recipes.find(recipe => recipe.id === id)
}

export function technologyInfo(): NonNullable<Catalog['technology']> {
  return activeCatalog?.technology ?? { available: false }
}

export const versionInfo = () => activeCatalog?.version

function rates(rows: RateRow[], allowZero = false) {
  const values: Rates = {}
  for (const { id, rate } of rows) {
    if (!rate.trim() || !Number.isFinite(+rate) || +rate < 0 || (!allowZero && +rate === 0)) {
      throw Error(materialName(id) + (allowZero ? '的外供上限必须大于或等于 0' : '的数量必须大于 0'))
    }
    if (id in values) throw Error('重复选择了' + materialName(id))
    values[id] = +rate
  }
  return values
}

export function request(settings: Settings) {
  if (!activeCatalog) throw Error('请先加载本地物料目录')
  const { request: activeRequest, mode } = activeCatalog
  const { targets, supply, advanced, lockedRecipes } = settings
  if (!targets.length) throw Error('请至少添加一个生产目标')
  return {
    ...activeRequest,
    targets: rates(targets),
    external_supply: rates(supply, true),
    locked_recipes: { ...lockedRecipes },
    ...(mode === 'community_export' && {
      layout_iterations: settings.layoutIterations,
      preferences: { ...activeRequest.preferences, transport_tier: 'auto' },
    }),
    ...(mode === 'synthetic' && advanced && {
      progress: { ...activeRequest.progress, completed_tech: [...(activeRequest.progress?.completed_tech ?? []), 'advanced'] },
    }),
    ...(mode === 'community_export' && settings.completedTech !== undefined && {
      progress: { ...activeRequest.progress, completed_tech: settings.completedTech },
    }),
  }
}

async function post<T>(path: string, body: unknown, signal: AbortSignal): Promise<T> {
  const response = await fetch(path, {
    signal, method: 'POST', headers: { 'Content-Type': 'application/json',
      ...(path === '/progress' && { 'X-COI-Local': '1' }) },
    body: JSON.stringify(body),
  })
  const result = await response.json()
  if (!response.ok) throw Error(result.error || '请求失败')
  return result
}

export type GameProgress = {
  warning?: string
  live?: { date: string; tick: number; paused: boolean }
  save?: {
    key: string; world: string; name: string; modified: number; version: string; tick: number
    completed: number; total: number; current?: string; completed_tech: string[]; unmapped: number
  }
}

export async function gameProgress(signal: AbortSignal): Promise<GameProgress> {
  try {
    const data = await post<GameProgress>('/progress', {}, signal)
    if (data.live && data.save && !data.warning) return data
    return { live: data.live, warning: data.warning || '未匹配到当前对局的存档。' }
  } catch (error) {
    if (signal.aborted) throw error
    return { warning: error instanceof Error ? error.message : '无法读取本机游戏进度。' }
  }
}

type Extent = { width: number; length: number; area: number; entities: number; connections: number }

export type Repacked = {
  name: string; source_version: string; game_version: string; blueprint_code: string
  surface?: Surface
  before: Extent; after: Extent; warehouses: number; routes: number; moved: number
}

export function repack(code: string, signal: AbortSignal) {
  return post<Repacked>('/repack', { blueprint_code: code }, signal)
}

export function check(blueprint: Blueprint, signal: AbortSignal) {
  return post<Report>('/validate', blueprint, signal)
}

export function geometryProblem(result: Result) {
  if (!result.blueprint?.entities.length) return '空蓝图'
  if (!result.report) return '未取得几何校验报告'
  if (result.report.valid !== true || result.report.issues?.length !== 0) return '布局冲突'
  if (result.blueprint.metadata?.layout_mode === 'native_preview') return '仅供预览'
}

export function exportableCode(result?: Result) {
  if (usingGameData() && result?.plan?.feasible && !geometryProblem(result)) return result.blueprint_code?.trim()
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
