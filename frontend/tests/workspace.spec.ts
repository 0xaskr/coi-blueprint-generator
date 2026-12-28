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
  await page.getByLabel('宽度').fill('2')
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
