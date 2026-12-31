import { expect, test, type Page } from '@playwright/test'
import type { Catalog, Result } from '../src/model'

declare const process: { env: { COI_LOCAL_INTEGRATION?: string } }

const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const stats = (page: Page) => page.locator('.stats')

async function expectFit(page: Page, count: number) {
  const nodes = page.locator('.react-flow__node')
  await expect(nodes).toHaveCount(count)
  await expect.poll(() => nodes.evaluateAll(items => {
    const pane = document.querySelector('.react-flow')!.getBoundingClientRect()
    const controls = document.querySelector('.react-flow__controls')!.getBoundingClientRect()
    return items.every(item => {
      const box = item.getBoundingClientRect()
      const clear = box.right <= controls.left || box.left >= controls.right ||
        box.bottom <= controls.top || box.top >= controls.bottom
      return clear && box.left >= pane.left && box.right <= pane.right &&
        box.top >= pane.top && box.bottom <= pane.bottom
    })
  })).toBe(true)
}

async function openSynthetic(page: Page) {
  await page.goto('/')
  await expect(stats(page)).toContainText('内部几何校验通过')
}

test('生产网络、地块和物料表使用同一份方案', async ({ page }) => {
  await openSynthetic(page)
  await expect(page.getByLabel('运输等级')).toHaveCount(0)
  await expect(stats(page)).toContainText('6 台')
  await expect(stats(page)).toContainText('3 条')
  await expectFit(page, 1)
  await button(page, '生产网络').click()
  await expectFit(page, 4)
  await button(page, '产出甲材料 100 / 分钟').click()
  await expect(page.getByText('甲材料流向')).toBeVisible()
  await expect(page.locator('.highlightFlow')).toHaveCount(2)
  await button(page, '蓝图预览').click()
  await expectFit(page, 1)
  await button(page, '甲机 1').click()
  await expect(page.getByText('甲机 #1')).toBeVisible()
  await button(page, '物料平衡').click()
  const row = page.getByRole('row', { name: /甲材料/ }).first()
  await expect(row.getByRole('cell')).toHaveText(['100', '0', '40', '60'])
})

test('调整参数后暂停导出，严格预算和规划预算分别处理缺口', async ({ page }) => {
  await openSynthetic(page)
  await page.getByRole('switch', { name: '解锁高级甲机' }).click()
  await expect(button(page, '导出数据')).toBeDisabled()
  await page.getByLabel('电力上限').fill('45')
  await button(page, '生成蓝图').click()
  await expect(stats(page)).toContainText('规划不可行')
  await expect(page.getByText('方案不可行', { exact: true })).toHaveCount(2)
  await expect(button(page, '蓝图预览')).toBeDisabled()
  await page.getByLabel('超出预算时').selectOption('planning')
  await button(page, '生成蓝图').click()
  await expect(stats(page)).toContainText('校验通过')
  await expect(stats(page)).toContainText('4 台')
  await expect(page.getByRole('alert')).toContainText('电力 超出预算 5')
  await page.route('**/generate', async route => {
    const response = await route.fetch()
    const result: Result = await response.json()
    result.report = { valid: false, issues: [{ message: '设备占格重叠' }] }
    result.footprint = null
    await route.fulfill({ response, json: result })
  })
  await button(page, '生成蓝图').click()
  await expect(stats(page)).toContainText('布局冲突')
  await button(page, '导出数据').click()
  await expect(page.getByLabel('导出内容')).toHaveValue('report')
  await expect(page.getByLabel('导出内容').locator('[value="blueprint"]')).toHaveCount(0)
})

test('导出的内部蓝图可再次导入校验', async ({ page }) => {
  await openSynthetic(page)
  await button(page, '导出数据').click()
  const downloading = page.waitForEvent('download')
  await button(page, '下载 JSON').click()
  const download = await downloading
  expect(download.suggestedFilename()).toBe('blueprint.json')
  await button(page, '关闭').click()
  await button(page, '导入校验').click()
  await page.getByLabel('选择蓝图文件').setInputFiles(await download.path())
  await button(page, '开始校验').click()
  await expect(page.getByRole('dialog').getByText('几何校验通过')).toBeVisible()
  await page.getByLabel('JSON 数据').fill('{')
  await button(page, '开始校验').click()
  await expect(page.getByText(/JSON 格式错误/)).toBeVisible()
})

test('窗口变窄后可查看完整地块并从抽屉修改目标', async ({ page }) => {
  await openSynthetic(page)
  await button(page, '蓝图预览').click()
  await expectFit(page, 1)
  await page.setViewportSize({ width: 360, height: 740 })
  await expectFit(page, 1)
  await expect(page.getByText('外接示意不随蓝图导出')).toBeInViewport()
  await button(page, '生产网络').click()
  await expectFit(page, 4)
  await button(page, '设置生产目标').click()
  await page.getByLabel('甲材料目标净产量').fill('90')
  await button(page, '生成蓝图').click()
  await expect(stats(page)).toContainText('7 台')
  await expectFit(page, 1)
  expect(await page.evaluate(() => document.body.scrollWidth)).toBeLessThanOrEqual(360)
})

// 只替换目录。两级虚构机器和两种产物仍由本地服务实际求解、布局和校验。
const machines = [1, 2].map(tier => ({
  id: 'press' + tier, name: '试制机' + tier, width: 4, length: 3, power: 5, tier,
}))
const recipes: Catalog['recipes'] = [
  { id: 'slow', name: '慢速压制', machine: 'press1', inputs: { raw: 10 }, outputs: { part: 10 }, tier: 1 },
  { id: 'fast', name: '快速压制', machine: 'press2', inputs: { raw: 20 }, outputs: { part: 20 }, tier: 2 },
  { id: 'finish', name: '成品组装', machine: 'press1', inputs: { part: 4 }, outputs: { final: 1 }, tier: 1 },
]
const catalog: Catalog = {
  mode: 'community_export', rule_package: 'coi-offline-test',
  products: [{ id: 'raw', name: '原料' }, { id: 'part', name: '压片' }, { id: 'final', name: '成品' }],
  machines, recipes,
  technology: { available: false, tier_options: [1, 2], description: '规则包没有真实科技解锁图' },
  defaults: {
    targets: [{ id: 'part', rate: '6' }, { id: 'final', rate: '1' }],
    supply: [{ id: 'raw', rate: '10' }],
  },
  request: { rules: { machines, recipes }, progress: { completed_tech: [] } },
}

async function serveCatalog(page: Page, data = catalog) {
  await page.route('**/catalog?data=coi', route => route.fulfill({ json: data }))
}

async function checkMachineTier(page: Page) {
  const directory = page.waitForResponse('**/catalog?data=coi')
  const initial = page.waitForResponse('**/generate')
  await page.goto('/?data=coi')
  const data: Catalog = await (await directory).json()
  await (await initial).finished()
  await expect(page.getByLabel('机器阶段上限')).toBeVisible()
  await expect(page.getByRole('heading', { name: '配方与科技' })).toBeVisible()
  await page.getByLabel('机器阶段上限').selectOption('1')
  const planned = page.waitForResponse('**/plan')
  await button(page, '仅规划生产').click()
  const response = await planned
  expect(response.ok()).toBe(true)
  expect(response.request().postDataJSON().max_machine_tier).toBe(1)
  await expect(page.getByRole('alert')).toContainText('按机器阶段 1 过滤了')
  return { data, progress: response.request().postDataJSON().progress }
}

test('COI 目录缺失时显示服务错误，只在同一模式重试成功后生成', async ({ page }) => {
  const requests: string[] = []
  page.on('request', request => {
    const { pathname, search } = new URL(request.url())
    if (['/catalog', '/plan', '/generate'].includes(pathname)) requests.push(pathname + search)
  })
  await serveCatalog(page)
  await page.route('**/catalog?data=coi', route => route.fulfill({
    status: 400, json: { error: '找不到测试规则包，请检查本地目录' },
  }), { times: 1 })
  await page.goto('/?data=coi')
  await expect(page.getByRole('alert')).toContainText('找不到测试规则包，请检查本地目录')
  await expect(button(page, '生成蓝图')).toHaveCount(0)
  await expect(page.getByText('合成示例')).toHaveCount(0)
  expect(requests).toEqual(['/catalog?data=coi'])
  await button(page, '重试加载').click()
  await expect(stats(page)).toContainText('内部几何校验通过')
  expect(requests).toEqual(['/catalog?data=coi', '/catalog?data=coi', '/generate'])
  await expect(page.getByRole('banner')).toContainText('COI 社区规则包 · coi-offline-test')
  await button(page, '帮助').click()
  await expect(page.getByRole('dialog')).toContainText('COI 社区规则包 · coi-offline-test')
})

test('显式的零电力上限传递给本地规划器', async ({ page }) => {
  await openSynthetic(page)
  await page.getByLabel('电力上限').fill('0')
  const planned = page.waitForRequest('**/plan')
  await button(page, '仅规划生产').click()
  expect((await planned).postDataJSON()).toMatchObject({ budget: { power: 0 }, budget_mode: 'strict' })
})

test('COI 规则包可切换机器阶段上限', async ({ page }) => {
  await serveCatalog(page)
  await checkMachineTier(page)
  await expect(page.getByText('规则包没有真实科技解锁图')).toBeVisible()
  await expect(page.locator('summary').filter({ hasText: '科技进度' })).toHaveCount(0)
  await expect(page.getByRole('alert')).toContainText('按机器阶段 1 过滤了 1 个配方')
  await expect(page.locator('select').filter({ hasText: '慢速压制' })).toHaveValue('slow')
})

const mockCode = 'B4:TEST'
async function serveCode(page: Page, change: (result: Result) => void, data = catalog) {
  await serveCatalog(page, data)
  await page.route('**/generate', async route => {
    const response = await route.fetch()
    const result: Result = await response.json()
    result.blueprint_code = mockCode
    result.blueprint_code_diagnostics = ['测试编码缺少游戏端口数据']
    change(result)
    await route.fulfill({ response, json: result })
  })
}

test('紧凑搜索显示真实占地与预算，支持一键复制，修改配方后失效', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  await serveCode(page, result => {
    result.footprint = { x: 2, y: 1, width: 12, length: 5, area: 60, machine_area: 36, route_length: 7 }
    result.blueprint!.metadata = {
      layout_mode: 'native_snapshot',
      search: { method: '模拟退火', iterations: 1550, feasible: 321, area_proven: false },
    }
  })
  const initial = page.waitForRequest('**/generate')
  await page.goto('/?data=coi')
  const request = (await initial).postDataJSON()
  expect(request.layout_iterations).toBe(30000)
  expect(request).not.toHaveProperty('rectangle')
  await expect(page.getByRole('heading', { name: '最小化 XY 占地' })).toBeVisible()
  const stats = page.locator('.blueprint-caption')
  for (const text of ['12 × 5', '60 格', '60%', '7 格', '模拟退火', '1,550 次搜索', '321 个可行候选', '未证明最优']) {
    await expect(stats).toContainText(text)
  }
  const outline = page.locator('.blueprint-footprint')
  await expect(outline).toHaveAttribute('transform', 'translate(2 1)')
  await expect(outline.locator('rect').first()).toHaveAttribute('width', '12')
  const copy = button(page, '复制游戏蓝图码')
  await copy.click()
  await expect(copy).toContainText('已复制')
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(mockCode)
  await page.getByLabel('紧凑搜索').selectOption('3000')
  await expect(copy).toBeDisabled()
  await page.getByLabel('压片配方', { exact: true }).selectOption('slow')
  const next = page.waitForRequest('**/generate')
  await button(page, '生成蓝图').click()
  expect((await next).postDataJSON()).toMatchObject({ layout_iterations: 3000, locked_recipes: { part: 'slow' } })
  await expect(copy).toBeEnabled()
  await button(page, '解除锁定压片配方').click()
  await expect(copy).toBeDisabled()
  await page.getByLabel('原料外供上限').fill('0')
  const planned = page.waitForRequest('**/plan')
  await button(page, '仅规划生产').click()
  expect((await planned).postDataJSON()).toMatchObject({ locked_recipes: {}, external_supply: { raw: 0 } })
})

test('原版快照的已旋转镜像设备保持朝向，端口和线路均画在格心', async ({ page }) => {
  await serveCode(page, result => {
    const { entities, connections } = result.blueprint!
    const source = entities.find(entity => entity.id === connections[0].source_entity)!
    source.rotation = 1
    source.mirror = true
    source.position = [10, 4, 0]
    source.width = 3
    source.length = 4
    source.metadata = { native_bounds: [-1, 1, -2, 1] }
    source.ports = [{ id: 'out:part@A', material: 'part', direction: 1, offset: [2, 1, 0] }]
    connections[0].source_port = 'out:part@A'
    connections[0].path = [[12, 5, 0], [14, 5, 0]]
    result.blueprint!.metadata = {
      layout_mode: 'native_snapshot',
      search: { method: '按面积枚举', iterations: 10, feasible: 1, area_proven: true },
    }
  })
  await page.goto('/?data=coi')
  await expect(page.locator('.search-metrics')).toContainText('固定设备与物流下，单层矩形模型面积最小')
  const output = page.locator('.blueprint-port').filter({ hasText: '输出 · 压片' }).locator('circle').first()
  await expect(output).toHaveAttribute('cx', '12.5')
  await expect(output).toHaveAttribute('cy', '5.5')
  await expect(page.locator('[data-kind="internal"] polyline').first()).toHaveAttribute('points', '12.5,5.5 14.5,5.5')
  await expect(page.locator('g[transform="translate(10 4)"] title').first()).toContainText('3 × 4 格')
  await expect(page.getByRole('group', { name: '线路图层' })).toHaveCount(0)
})

test('运输等级用于规划和生成，保留其他偏好并在重置时恢复默认 T3', async ({ page }) => {
  await serveCode(page, () => {}, {
    ...catalog, request: { ...catalog.request, preferences: { custom: true } },
  })
  const initial = page.waitForRequest('**/generate')
  await page.goto('/?data=coi')
  const tier = page.getByLabel('运输等级')
  const copy = button(page, '复制游戏蓝图码')
  expect((await initial).postDataJSON().preferences).toEqual({ custom: true, transport_tier: 3 })
  await expect(tier).toHaveValue('3')
  await expect(copy).toBeEnabled()
  for (const value of [1, 2, 4]) {
    await tier.selectOption(String(value))
    await expect(copy).toBeDisabled()
    const next = page.waitForRequest('**/generate')
    await button(page, '生成蓝图').click()
    expect((await next).postDataJSON().preferences).toEqual({ custom: true, transport_tier: value })
    await expect(copy).toBeEnabled()
  }
  await expect(page.locator('.sidebar')).toContainText('平带最高 T3')
  expect((await planRequest(page)).preferences).toEqual({ custom: true, transport_tier: 4 })
  await button(page, '恢复示例目标').click()
  await expect(tier).toHaveValue('3')
})

test('跨层管线区分升降点和架高区段，地面不重复显示上层线路', async ({ page }) => {
  await serveCode(page, result => {
    const bp = result.blueprint!
    bp.metadata = { layout_mode: 'native_snapshot' }
    bp.height = 4
    bp.entities = bp.entities.slice(0, 2).map((entity, i) => ({
      ...entity, position: [i * 12, 0, 0], metadata: { native_bounds: [0, 3, 0, 2] }, ports: [],
    }))
    bp.entities[0].ports = [{ id: 'in:raw@A', material: 'raw', direction: 1, offset: [3, 2, 0] }]
    bp.metadata.pipe_access = [[bp.entities[0].id, 'in:raw@A', 9]]
    bp.connections = [{
      id: 'bridge', source_entity: bp.entities[0].id, target_entity: bp.entities[1].id, material: 'part',
      path: [[3, 1, 0], [4, 1, 0], [4, 1, 1], [4, 1, 2], [4, 1, 3], [8, 1, 3],
        [8, 1, 2], [11, 1, 2], [11, 1, 0], [12, 1, 0]],
    }]
    result.footprint = { x: 0, y: 0, width: 16, length: 3, area: 48, machine_area: 24, route_length: 15 }
  })
  await page.goto('/?data=coi')
  await expect(page.locator('.blueprint-caption')).toContainText('4 层')
  await expect(page.locator('.blueprint-raised-port title')).toContainText('原料 · 需架高外接')
  await expect(page.locator('.blueprint-legend')).toContainText('需架高外接')
  const layers = page.getByRole('group', { name: '线路图层' })
  await expect(layers.getByRole('button')).toHaveText(['全部', '地面 Z0', '架高 Z2', '架高 Z3'])
  const raised = page.locator('.blueprint-elevated')
  const changes = page.locator('.blueprint-elevation')
  await expect(raised.locator('title')).toHaveText(['架高线路 Z2 · 压片 · 0 / 分钟', '架高线路 Z3 · 压片 · 0 / 分钟'])
  await expect(raised.last().locator('polyline').first()).toHaveAttribute('points', '4.5,1.5 8.5,1.5')
  await expect(changes.locator('title')).toHaveText(['上升 Z0 → Z3 · 压片', '下降 Z3 → Z2 · 压片', '下降 Z2 → Z0 · 压片'])
  await expect(changes.first()).toHaveAttribute('transform', 'translate(4.5 1.5)')
  await button(page, '地面 Z0').click()
  await expect(raised).toHaveCount(0)
  const ground = page.locator('[data-kind="internal"]')
  await expect(ground).toHaveCount(2)
  await expect(ground.first().locator('polyline').first()).toHaveAttribute('points', '3.5,1.5 4.5,1.5')
  await expect(ground.last().locator('polyline').first()).toHaveAttribute('points', '11.5,1.5 12.5,1.5')
  await button(page, '架高 Z3').click()
  await expect(raised).toHaveCount(1)
  await expect(raised).toHaveAttribute('data-level', '3')
  await layers.getByRole('button', { name: '全部' }).click()
  await expect(raised).toHaveCount(2)
  await page.setViewportSize({ width: 360, height: 740 })
  await expectFit(page, 1)
  await expect(layers).toBeInViewport()
  expect(await page.evaluate(() => document.body.scrollWidth)).toBeLessThanOrEqual(360)
})

for (const split of [true, false]) {
  const name = split ? '分流器' : '合流器'
  test(`${name}按实际连线显示三向端口、直连和每分钟流量`, async ({ page }) => {
    await serveCode(page, result => {
      result.plan!.machine_count = 3
      const blueprint = result.blueprint!
      const machine = blueprint.entities[0]
      blueprint.metadata = { layout_mode: 'native_snapshot' }
      blueprint.entities = [
        { ...machine, id: 'm1', position: [0, 4, 0], ports: [] },
        { ...machine, id: 'm2', position: [5, 4, 0], ports: [] },
        { ...machine, id: 'm3', position: [4, 0, 0], ports: [] },
        { id: 'j', prototype: 'MiniZip_IoPortShape_FlatConveyor', width: 1, length: 1,
          position: [4, 4, 0], metadata: { native_bounds: [0, 0, 0, 0] },
          ports: ['B', 'A', 'C'].map((id, i) => ({
            id, material: 'part', direction: [0, 1, 3][i], offset: [0, 0, 0],
          })) },
      ]
      blueprint.connections = [
        { id: 'trunk', source_entity: 'm2', source_port: 'p', target_entity: 'j', target_port: 'A',
          flow: 6, material: 'part', path: [[5, 4, 0], [4, 4, 0]] },
        { id: 'west', source_entity: 'j', source_port: 'C', target_entity: 'm1', target_port: 'p',
          flow: 4, material: 'part', path: [[4, 4, 0], [3, 4, 0]] },
        { id: 'north', source_entity: 'j', source_port: 'B', target_entity: 'm3', target_port: 'p',
          flow: 2, material: 'part', path: [[4, 4, 0], [4, 3, 0], [4, 2, 0]] },
      ]
      if (!split) blueprint.connections = blueprint.connections.map(line => ({
        ...line, source_entity: line.target_entity, target_entity: line.source_entity,
        source_port: line.target_port, target_port: line.source_port, path: line.path.reverse(),
      }))
    })
    await page.goto('/?data=coi')
    await expect(stats(page)).toContainText('生产机 3 台')
    await expect(stats(page)).toContainText('分合流器 1 个')
    await expect(stats(page)).toContainText('连接 3 条 · 直连 2 条')
    await expect(page.locator('.blueprint-legend')).toContainText('压片 6 / 分')
    await expect(page.locator('[data-kind="direct"]')).toHaveCount(2)
    const junction = button(page, name + ' 1')
    await expect(junction.locator('.blueprint-junction line')).toHaveCount(3)
    await junction.click()
    const details = page.locator('.blueprint-inspector')
    await expect(details).toContainText('占地 1 × 1 格')
    await expect(details).toContainText(`A · ${split ? '输入' : '输出'} · 直连`)
    await expect(details).toContainText(`B · ${split ? '输出' : '输入'} · 运输线`)
    await expect(details).not.toContainText('暂无配方')
  })
}

test('共用外供的分流器显示输入方向和两条支路，标出额外搜索量', async ({ page }) => {
  await serveCode(page, result => {
    const bp = result.blueprint!
    result.plan!.external_inputs = { raw: 6 }
    bp.metadata = {
      layout_mode: 'native_snapshot',
      search: { method: '外供分流', iterations: 3000, feasible: 3, dense_workers: 4,
        dense_joins: 13000, dense_moves: 100, total_iterations: 16100 },
    }
    bp.entities = [
      { ...bp.entities[0], id: 'm1', ports: [], position: [5, 4, 0] },
      { ...bp.entities[1], id: 'm2', ports: [], position: [0, 4, 0] },
      { id: 'j', prototype: 'MiniZip_IoPortShape_FlatConveyor', width: 1, length: 1,
        position: [4, 4, 0], metadata: { native_bounds: [0, 0, 0, 0], external_input: 'A' },
        ports: ['A', 'B', 'C'].map((id, i) => ({
          id, material: 'raw', direction: [0, 1, 3][i], offset: [0, 0, 0],
        })) },
    ]
    bp.connections = [
      { id: 'a', source_entity: 'j', source_port: 'B', target_entity: 'm1', target_port: 'p',
        flow: 3, material: 'raw', path: [[4, 4, 0], [5, 4, 0]] },
      { id: 'b', source_entity: 'j', source_port: 'C', target_entity: 'm2', target_port: 'p',
        flow: 3, material: 'raw', path: [[4, 4, 0], [3, 4, 0]] },
    ]
  })
  await page.goto('/?data=coi')
  await expect(page.locator('.search-metrics')).toContainText('4 个并行进程 · 13,000 次拼接检查 · 100 次退火移动')
  await expect(page.locator('[data-kind="external"]')).toHaveCount(1)
  const junction = button(page, '分流器 1')
  await expect(junction.locator('.blueprint-junction line')).toHaveCount(3)
  await junction.click()
  await expect(page.locator('.blueprint-inspector')).toContainText('白色输入口需接外供')
})

test('紧凑搜索没有完成物流时仅预览，不能复制码', async ({ page }) => {
  await serveCode(page, result => {
    result.blueprint!.metadata = { layout_mode: 'native_preview' }
    result.footprint = null
    result.blueprint_code_diagnostics = ['当前端口不足，无法连接']
  })
  await page.goto('/?data=coi')
  await expect(stats(page)).toContainText('仅供预览')
  await expect(page.locator('.blueprint-footprint')).toHaveCount(0)
  await expect(page.locator('.blueprint-caption dl')).toHaveCount(0)
  await expect(page.getByRole('alert')).toContainText('当前端口不足')
  await expect(button(page, '复制游戏蓝图码')).toBeDisabled()
  await button(page, '导出数据').click()
  await expect(page.getByLabel('COI 游戏蓝图码')).toHaveCount(0)
})

test('深入搜索等待时可取消，旧蓝图码保持禁用', async ({ page }) => {
  await serveCode(page, () => {})
  await page.goto('/?data=coi')
  const copy = button(page, '复制游戏蓝图码')
  await expect(copy).toBeEnabled()
  let finish!: () => void
  const pending = new Promise<void>(resolve => { finish = resolve })
  await page.route('**/generate', async route => {
    await pending
    await route.abort()
  })
  await button(page, '生成蓝图').click()
  await expect(copy).toBeDisabled()
  await button(page, '取消等待').click()
  finish()
  await expect(stats(page)).toContainText('结果已过期')
  await expect(copy).toBeDisabled()
})

test('并行设备的单台流量按各自负载计算', async ({ page }) => {
  await serveCode(page, result => {
    const { blueprint, plan } = result
    const run = plan!.recipe_runs.find(row => row.output_rates.part)!
    const source = blueprint!.entities.find(entity => entity.recipe === run.recipe_id)!
    plan!.recipe_runs = [{ ...run, machine_count: 2, machine_equivalents: 1, load_fractions: [.25, .75] }]
    plan!.net_outputs = { part: 10 }
    blueprint!.entities = [source, { ...source, id: 'second', position: [source.position[0], 7, 0] }]
    blueprint!.connections = []
  })
  await page.goto('/?data=coi')
  const devices = page.locator('.react-flow__node-plot [role=button]')
  await devices.first().click()
  const detail = page.locator('.blueprint-inspector')
  await expect(detail).toContainText('单台利用率 25%')
  await expect(detail).toContainText('接收 原料2.5 / 分')
  await button(page, '关闭设备详情').click()
  await devices.last().click()
  await expect(detail).toContainText('单台利用率 75%')
  await expect(detail).toContainText('送出 压片7.5 / 分')
})

test('同料共仓只显示一张物料卡，双口均摊总流量', async ({ page }) => {
  await serveCode(page, result => {
    const { blueprint, plan } = result
    blueprint!.entities = [{
      id: 'store', prototype: 'StorageLoose', position: [0, 0, 0], width: 5, length: 5,
      metadata: { native_bounds: [0, 4, 0, 4], stored_product: 'raw', buffer_side: 'inputs',
        buffer_rate: 120, external_ports: 2 },
      ports: [
        { id: 'in:raw@A', material: 'raw', direction: 3, offset: [0, 1, 0] },
        { id: 'in:raw@B', material: 'raw', direction: 3, offset: [0, 3, 0] },
      ],
    }]
    blueprint!.connections = []
    result.footprint = { x: 0, y: 0, width: 5, length: 5, area: 25, machine_area: 25, route_length: 0 }
    plan!.external_inputs = { raw: 120 }
    plan!.net_outputs = {}
    result.report = { valid: true, issues: [] }
  })
  await page.goto('/?data=coi')
  await expect(page.locator('.blueprint-terminal')).toHaveCount(1)
  const wires = page.locator('.blueprint-wire[data-kind="external"]')
  await expect(wires).toHaveCount(2)
  await expect(wires.filter({ hasText: '原料 · 60 / 分钟' })).toHaveCount(2)
  await page.getByRole('button', { name: /原料进料仓/ }).click()
  await expect(page.locator('.blueprint-inspector')).toContainText('厂外接口 2 个')
  await expect(page.locator('.blueprint-inspector')).toContainText('每口 60 / 分')
})

test('同侧外接物料卡按端口高度避让，虚线仍指向实际端口', async ({ page }) => {
  await serveCode(page, result => {
    const { blueprint, plan } = result
    const entity = blueprint!.entities[0]
    entity.position = [12, 6, 0]
    entity.ports = [
      { id: 'in:raw', material: 'raw', direction: 3, offset: [0, 1, 0] },
      { id: 'in:part', material: 'part', direction: 3, offset: [0, 0, 0] },
    ]
    blueprint!.entities = [entity]
    blueprint!.connections = []
    const run = plan!.recipe_runs.find(run => run.recipe_id === entity.recipe)!
    plan!.recipe_runs = [{ ...run, machine_count: 1, input_rates: { raw: 3, part: 1 } }]
    plan!.external_inputs = { raw: 3, part: 1 }
    plan!.net_outputs = {}
    result.report = { valid: true, issues: [] }
  })
  await page.goto('/?data=coi')
  await expectFit(page, 1)
  const cards = page.locator('.blueprint-terminal')
  await expect(cards).toHaveCount(2)
  const upper = await cards.filter({ hasText: '压片' }).boundingBox()
  const lower = await cards.filter({ hasText: '原料' }).boundingBox()
  expect(upper!.y + upper!.height).toBeLessThan(lower!.y)
  for (const [material, y] of [['压片', 6], ['原料', 7]] as const) {
    const wire = page.locator('.blueprint-wire[data-kind="external"]').filter({ hasText: material }).locator('polyline')
    await expect(wire).toHaveAttribute('stroke-dasharray', '.4 .3')
    await expect(wire).toHaveAttribute('points', new RegExp(` 12,${y}$`))
  }
})

test('长诊断可展开滚动，冲突和未核验提示始终可见', async ({ page }) => {
  await serveCode(page, result => {
    result.report = { valid: false, issues: [{ message: '设备重叠' }] }
    result.plan!.diagnostics = Array.from({ length: 12 }, (_, index) => `测试诊断 ${index + 1}`)
  })
  await page.goto('/?data=coi')
  const alert = page.getByRole('alert')
  await expect(alert.getByText('布局冲突 · 设备重叠')).toBeVisible()
  const summary = alert.locator('summary')
  await expect(summary).toContainText('游戏兼容性尚未核验')
  const last = alert.getByText('测试诊断 12', { exact: true })
  await expect(last).toBeHidden()
  await summary.click()
  const list = alert.getByRole('region', { name: '诊断详情' })
  await expect.poll(() => list.evaluate(el => el.scrollHeight > el.clientHeight)).toBe(true)
  await list.focus()
  await page.keyboard.press('End')
  await expect(last).toBeInViewport()
  await summary.click()
  await expect(last).toBeHidden()
})

test('预览保留错位线路的原始端点，按镜像和旋转定位端口并去重', async ({ page }) => {
  await serveCode(page, result => {
    const { entities, connections } = result.blueprint!
    const line = connections[0]
    const source = entities.find(entity => entity.id === line.source_entity)!
    source.position = [10, 6, 0]
    source.mirror = true
    source.rotation = 1
    for (const port of source.ports!) {
      if (port.material === 'part') {
        port.offset = [4, 1, 0]
        port.direction = 1
      }
    }
    // 端口在 (12, 6)，刻意将线路起点错开一格，交给旧版补验路径。
    line.path = [[12, 5, 0], [12, 1, 0], [30, 1, 0], [30, 4, 0]]
    delete result.report
  })
  await page.goto('/?data=coi')
  await expect(stats(page)).toContainText('布局冲突')
  const ports = page.locator('.blueprint-port')
  await expect(ports).toHaveCount(4)
  const output = ports.filter({ hasText: '输出 · 压片' }).locator('circle').first()
  await expect(output).toHaveAttribute('cx', '12')
  await expect(output).toHaveAttribute('cy', '6')
  await expect(page.locator('[data-kind="internal"] polyline').first()).toHaveAttribute('points', '12,5 12,1 30,1 30,4')
  const external = page.locator('.blueprint-wire[data-kind="external"]')
  await expect(external.locator('polyline[stroke-dasharray]')).toHaveCount(3)
  await expect(external.locator('[marker-end]')).toHaveCount(0)
  await expect(external.filter({ hasText: '压片 · 6 / 分钟' })).toHaveCount(1)
})

for (const legacy of [false, true]) {
  test(legacy ? '旧接口缺少报告时补验后导出' : '生成报告通过后直接导出并标注游戏兼容性', async ({ page }) => {
    let validations = 0
    page.on('request', req => { if (req.url().endsWith('/validate')) validations++ })
    await serveCode(page, result => {
      if (legacy) delete result.report
      else result.report = { valid: true, issues: [] }
    })
    await page.goto('/?data=coi')
    await expect(stats(page)).toContainText('内部几何校验通过')
    expect(validations).toBe(legacy ? 1 : 0)
    await button(page, '导出数据').click()
    await expect(page.getByLabel('导出内容')).toHaveValue('blueprint_code')
    await expect(page.getByLabel('COI 游戏蓝图码')).toHaveValue(mockCode)
    await expect(page.getByRole('dialog')).toContainText('游戏兼容性尚未核验')
    await expect(page.getByRole('dialog')).toContainText('测试编码缺少游戏端口数据')
    await expect(button(page, '复制蓝图码')).toBeEnabled()
    await expect(button(page, '下载蓝图码')).toBeEnabled()
  })
}

for (const problem of ['布局冲突', '空蓝图', '未取得几何校验报告']) {
  test(problem + '时即使服务返回游戏码也只提供调试数据', async ({ page }) => {
    await serveCode(page, result => {
      if (problem === '布局冲突') result.report = { valid: false, issues: [{ message: '设备重叠' }] }
      if (problem === '空蓝图') {
        result.blueprint = { width: 10, length: 10, entities: [], connections: [] }
        result.report = { valid: true, issues: [] }
      }
      if (problem === '未取得几何校验报告') delete result.report
    })
    if (problem === '未取得几何校验报告') {
      await page.route('**/validate', route => route.fulfill({ status: 400, json: { error: '无法补验' } }))
    }
    await page.goto('/?data=coi')
    await expect(stats(page)).toContainText(problem)
    await button(page, '导出数据').click()
    const selector = page.getByLabel('导出内容')
    await expect(selector.locator('[value="blueprint_code"]')).toHaveCount(0)
    await expect(page.getByLabel('COI 游戏蓝图码')).toHaveCount(0)
    await expect(button(page, '复制蓝图码')).toHaveCount(0)
    await expect(button(page, '下载蓝图码')).toHaveCount(0)
    await expect(page.getByRole('dialog')).toContainText(problem)
    await expect(page.getByLabel('JSON 数据')).not.toHaveValue(/B4:TEST/)
    await selector.selectOption('plan')
    await expect(page.getByLabel('JSON 数据')).toHaveValue(/recipe_runs/)
    await expect(button(page, '下载 JSON')).toBeEnabled()
  })
}

test('内部校验通过但无码时导出窗口显示编码原因', async ({ page }) => {
  await serveCode(page, result => { result.blueprint_code = null })
  await page.goto('/?data=coi')
  await expect(stats(page)).toContainText('内部几何校验通过')
  await button(page, '导出数据').click()
  await expect(page.getByRole('dialog')).toContainText('未生成游戏蓝图码')
  await expect(page.getByRole('dialog')).toContainText('测试编码缺少游戏端口数据')
  await expect(page.getByLabel('导出内容')).toHaveValue('blueprint')
  await expect(button(page, '复制蓝图码')).toHaveCount(0)
})

async function planRequest(page: Page) {
  const planned = page.waitForResponse('**/plan')
  await button(page, '仅规划生产').click()
  const response = await planned
  expect(response.ok()).toBe(true)
  await expect(button(page, '导出数据')).toBeEnabled()
  return response.request().postDataJSON()
}

test('科技进度区分探索和初始，保留规则包并按前置关系取消', async ({ page }) => {
  const progress = { rule_package: catalog.rule_package }
  const node = (id: string, parents: string[], any_parent = false) =>
    ({ id, parents, any_parent, initial: id === 'Start' })
  await serveCode(page, () => {}, {
    ...catalog, request: { ...catalog.request, progress },
    version: { game_version: 'test', steam_build: '123', community_build_verified: false },
    technology: {
      ...catalog.technology, available: true, description: '静态直接解锁', tier_description: '测试机器阶段',
      nodes: [node('Start', []), node('End', ['Both']), node('Both', ['A', 'B']),
        node('Either', ['A', 'B'], true), node('A', ['Start']), node('B', [])],
    },
  })
  const generated = page.waitForRequest('**/generate')
  await page.goto('/?data=coi')
  expect((await generated).postDataJSON().progress).toEqual(progress)
  await expect(stats(page)).toContainText('内部几何校验通过')
  await expect(page.getByText(/Steam Build 123/)).toContainText('社区数据构建未核验')
  await button(page, '导出数据').click()
  await expect(page.getByLabel('COI 游戏蓝图码')).toHaveValue(mockCode)
  await button(page, '关闭').click()
  await page.locator('summary').filter({ hasText: '科技进度' }).click()
  const check = (name: string) => page.getByRole('checkbox', { name, exact: true })
  await expect(check('Start')).toBeChecked()
  await expect(check('Start')).toBeDisabled()
  const search = page.getByLabel('搜索科技 ID')
  await search.fill('both')
  await expect(check('A')).toHaveCount(0)
  await expect(check('Both')).toBeDisabled()
  await expect(page.getByText(/还需全部前置.*A、B/)).toBeVisible()
  await search.press('Enter')
  await expect(button(page, '导出数据')).toBeEnabled()
  await button(page, '仅初始').click()
  await expect(button(page, '导出数据')).toBeDisabled()
  expect((await planRequest(page)).progress).toEqual({ ...progress, completed_tech: [] })
  await search.clear()
  await check('A').check()
  await expect(button(page, '导出数据')).toBeDisabled()
  await expect(check('Both')).toBeDisabled()
  await check('Either').check()
  await page.getByLabel('机器阶段上限').selectOption('1')
  expect(await planRequest(page)).toMatchObject({
    progress: { ...progress, completed_tech: ['A', 'Either'] }, max_machine_tier: 1,
  })
  await check('B').check()
  await check('Both').check()
  await check('End').check()
  await check('A').uncheck()
  await expect(check('End')).not.toBeChecked()
  await expect(check('Both')).not.toBeChecked()
  await expect(check('Either')).toBeChecked()
  await check('B').uncheck()
  expect((await planRequest(page)).progress).toEqual({ ...progress, completed_tech: [] })
  await button(page, '探索全部').click()
  expect((await planRequest(page)).progress).toEqual(progress)
  await page.setViewportSize({ width: 360, height: 740 })
  await expect(page.locator('.sidebar')).toHaveCount(0)
  await button(page, '设置生产目标').click()
  await page.locator('summary').filter({ hasText: '科技进度' }).click()
  await search.fill('either')
  await expect(check('Either')).toBeDisabled()
  expect(await page.locator('.sidebar').evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true)
})

if (process.env.COI_LOCAL_INTEGRATION === '1') {
  // 真机集成会执行完整的并行布局搜索。
  test.beforeEach(() => test.setTimeout(180_000))
  test('本地规则包从面包切换到多机水泥，保留搜索上限并自动计算占地', async ({ page }) => {
    const generated = page.waitForResponse('**/generate')
    await page.goto('/?data=coi')
    const initial: Result = await (await generated).json()
    test.skip(!initial.blueprint?.metadata?.search, '本机未配置原型快照')
    await expect(stats(page)).toContainText('3 台')
    await expect(stats(page)).toContainText('缓冲仓 3 座')
    await expect(stats(page)).toContainText('连接 5 条')
    await expect(page.getByRole('button', { name: /小麦进料仓/ })).toHaveCount(1)
    expect(initial.blueprint!.connections.filter(line => !line.source_entity.startsWith('buffer-')
      && !line.target_entity.startsWith('buffer-'))).toHaveLength(2)
    await expect(button(page, '复制游戏蓝图码')).toBeEnabled()
    await expect(page.locator('.blueprint-caption')).toContainText(initial.footprint!.area + ' 格')
    await expect(page.locator('.blueprint-terminal')).toHaveCount(3)
    await page.getByLabel('紧凑搜索').selectOption('300')
    const switched = page.waitForResponse('**/generate')
    await button(page, '水泥 9').click()
    const response = await switched
    const request = response.request().postDataJSON()
    expect(request).not.toHaveProperty('rectangle')
    expect(request).toMatchObject({
      targets: { Product_Cement: 9 }, external_supply: { Product_Limestone: 27, Product_Coal: 4.5 },
      layout_iterations: 300,
    })
    await expect(page.getByLabel('水泥配方', { exact: true })).toHaveValue('CementProduction')
    const cement: Result = await response.json()
    expect(cement.blueprint!.entities.filter(e => e.prototype === 'RotaryKiln').length).toBe(3)
    expect(cement.blueprint!.entities.filter(e => e.prototype === 'SmokeStack').length).toBe(3)
    await expect(stats(page)).toContainText('6 台')
    await expect(stats(page)).toContainText('缓冲仓 3 座')
    await expect(stats(page)).toContainText('分合流器')
    await expect(page.locator('.blueprint-terminal')).toHaveCount(3)
    expect(cement.blueprint!.connections.filter(line => line.material === 'Product_Exhaust')).toHaveLength(3)
    const stores = cement.blueprint!.entities.filter(e => e.metadata?.stored_product)
    expect(new Set(stores.map(e => e.metadata!.stored_product)).size).toBe(3)
    expect(cement.blueprint!.connections.some(line => line.source_entity.startsWith('junction-'))).toBe(true)
    expect(cement.blueprint!.connections.some(line => line.target_entity.startsWith('junction-'))).toBe(true)
    if (cement.blueprint!.entities.some(e => e.prototype.startsWith('LiftIoPortShape_'))) {
      await expect(stats(page)).toContainText('升降机')
      await expect(page.getByRole('button', { name: /升降机/ }).first()).toBeVisible()
    }
    await expect(button(page, '复制游戏蓝图码')).toBeEnabled()
    await page.setViewportSize({ width: 360, height: 740 })
    await expectFit(page, 1)
    expect(await page.evaluate(() => document.body.scrollWidth)).toBeLessThanOrEqual(360)
  })

  test('本地 COI 规则包的机器阶段过滤', async ({ page }) => {
    const { data, progress } = await checkMachineTier(page)
    const tech = data.technology!
    expect(progress).toEqual({ rule_package: data.rule_package })
    await expect(page.getByRole('alert')).toContainText('探索模式未核验玩家进度')
    await expect(page.locator('.sidebar')).toContainText(tech.description!)
    await expect(page.locator('.sidebar')).toContainText(tech.tier_description!)
    const build = data.version!.steam_build
    await expect(page.locator('.sidebar')).toContainText(build ? 'Steam Build ' + build : '缺少原型快照')
    const picker = page.locator('summary').filter({ hasText: '科技进度' })
    if (tech.available && tech.nodes?.length) {
      await expect(picker).toContainText('探索全部')
      await picker.click()
      await expect(page.getByRole('checkbox')).toHaveCount(tech.nodes.length)
      await button(page, '仅初始').click()
      expect(await planRequest(page)).toMatchObject({
        max_machine_tier: 1, progress: { ...progress, completed_tech: [] },
      })
      await expect(page.getByRole('alert')).toContainText('按显式科技进度核验静态直接解锁')
    } else {
      await expect(picker).toHaveCount(0)
    }
  })
}

test('导入游戏码可压缩、下载、回到原图并处理无效输入', async ({ page }) => {
  await serveCatalog(page, catalog)
  await page.route('**/repack', async route => {
    const { blueprint_code } = route.request().postDataJSON()
    if (blueprint_code !== 'B4:TEST') {
      return route.fulfill({ status: 400, json: { error: '蓝图压缩数据无效' } })
    }
    return route.fulfill({ json: {
      name: '合成流水线', source_version: '0.7.7', game_version: '0.8.9',
      before: { width: 10, length: 4, area: 40, entities: 3, connections: 2 },
      after: { width: 8, length: 4, area: 32, entities: 3, connections: 2 },
      moved: 1, routes: 1, warehouses: 2, blueprint_code: 'B4:CODE',
    } })
  })
  await page.goto('/?data=coi')
  await button(page, '导入压缩').click()
  const input = page.getByLabel('游戏蓝图码或内部 JSON')
  await input.fill('B4:TEST')
  await button(page, '压缩蓝图').click()
  await expect(page.getByText(/节省 8 格/)).toBeVisible()
  await expect(page.getByLabel('COI 游戏蓝图码', { exact: true })).toHaveValue('B4:CODE')
  const downloading = page.waitForEvent('download')
  await button(page, '下载蓝图码').click()
  expect((await downloading).suggestedFilename()).toBe('compact-blueprint.txt')
  await button(page, '返回原图').click()
  await expect(input).toHaveValue('B4:TEST')
  await input.fill('B0:')
  await button(page, '压缩蓝图').click()
  await expect(page.getByText('蓝图压缩数据无效')).toBeVisible()
  await expect(button(page, '下载蓝图码')).toHaveCount(0)
})
