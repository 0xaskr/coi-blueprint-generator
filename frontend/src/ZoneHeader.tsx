// Sextant app/routes/zone/ZoneHeader.tsx · adapted 2026-12-27 · GPL-3.0-only
import {
  ArrowDownTrayIcon, ArrowUpTrayIcon, Bars3Icon, BeakerIcon, CheckIcon, ClipboardDocumentIcon, QuestionMarkCircleIcon,
} from '@heroicons/react/24/outline'
import { useEffect, useState } from 'react'
import { SelectorDialog } from './Dialog'
import { BlueprintMark } from './Icons'
import type { Catalog } from './model'
import type { ResearchSync } from './research'

export function ZoneHeader({ catalog, toggle, disabled, code, open, research }: {
  catalog: Catalog
  toggle: () => void
  disabled: boolean
  code?: string
  research?: ResearchSync
  open: (dialog: 'check' | 'export') => void
}) {
  const [help, setHelp] = useState(false)
  const [copied, setCopied] = useState<string>()
  const coi = catalog.mode === 'community_export'
  const version = catalog.version
  const source = version?.steam_build
    ? `原版 ${version.game_version} · Build ${version.steam_build}`
    : (coi ? 'COI 社区规则包' : '合成示例') + ' · ' + catalog.rule_package

  useEffect(() => {
    if (!copied) return
    const timer = setTimeout(() => setCopied(undefined), 2300)
    return () => clearTimeout(timer)
  }, [copied])

  async function copy() {
    if (!code) return
    try {
      await navigator.clipboard.writeText(code)
      setCopied(code)
    } catch {
      open('export')
    }
  }

  return <header className="workspace-head flex items-center gap-3 px-5 border-b border-gray-700">
    <button className="md:hidden" aria-label="设置生产目标" onClick={toggle}><Bars3Icon className="size-6" /></button>
    <h1 className="flex items-center gap-2.5 text-lg font-semibold">
      <BlueprintMark /> COI 蓝图规划器
    </h1>
    <span className="data-source truncate" title={source}>{source}
      {!!version?.native_recipe_count && <span className="ml-3 max-lg:hidden">已核对 {version.native_recipe_count} 条原版配方</span>}
    </span>
    <div className="flex-1" />
    {research && <button className="head-action tech-launch" onClick={research.open}
      title="科技树与游戏进度" aria-label="科技树">
      <BeakerIcon className="size-5"/><span>科技树</span>
      {research.mode === 'auto' && <i className={research.warning ? 'waiting' : ''}/>}
    </button>}
    <button title={coi ? '导入游戏蓝图并压缩，或校验内部 JSON' : '导入校验'} aria-label={coi ? '导入压缩' : '导入校验'} onClick={() => open('check')} className="head-action">
      <ArrowUpTrayIcon className="size-5" /><span>{coi ? '导入压缩' : '导入校验'}</span>
    </button>
    <button title="导出数据" aria-label="导出数据" disabled={disabled} onClick={() => open('export')} className="head-action">
      <ArrowDownTrayIcon className="size-5" /><span>导出</span>
    </button>
    <button className="head-action" title="帮助" aria-label="帮助" onClick={() => setHelp(true)}>
      <QuestionMarkCircleIcon className="size-5" />
    </button>
    {coi && <button className="copy-code" disabled={disabled || !code} onClick={copy}
      title={code ? '复制游戏蓝图码' : '请先生成可导出的游戏蓝图码'} aria-label="复制游戏蓝图码">
      {copied === code && code && !disabled ? <><CheckIcon/>已复制</> : <><ClipboardDocumentIcon/>复制蓝图码</>}
    </button>}
    <SelectorDialog isOpen={help} setIsOpen={setHelp} title="蓝图规划器" widthClassName="w-[440px] max-w-[95vw]">
      <div className="grid gap-3 p-3 text-left text-sm text-gray-300 leading-6">
        <p className="break-all">当前使用{source}。</p>
        {!!version?.native_recipe_count && <p>原版核对配方 {version.native_recipe_count} 条。
          {version.verified_on && '核验日期 ' + version.verified_on + '。'}</p>}
        <p>实物按每分钟净输出填写。电力目标按发电功率（kW）填写，厂内设备用电单独统计。</p>
        {coi && <>
          {research && <p>默认自动同步，每 10 秒匹配当前局的存档，研究在存盘后生效。点选科技自动补齐前置，再点取消。手动编辑和重置为初始科技都会停止同步。</p>}
          <p>更换目标或外供物品后可直接填写数量。选择配方会锁定该物料的生产方式，点“已锁定”可恢复自动选择。</p>
          <p>进出厂物料按原版规则经过单位仓、散装仓或流体仓。副产物外送也要入仓，厂内周转可直连。原版没有兼容仓时，蒸汽可直管进出，外供废气可直管接入，剩余废气接烟囱。</p>
          <p>生成或压缩时铺满普通混凝土，沿厂区四边各多铺一格。36 × 10 的厂区铺 38 × 12。</p>
          <p>点击“导入压缩”粘贴游戏里的单张 B 码。保留配方、原仓库和端口连接，重新排布并导出。原有外部运输需在游戏内接回。</p>
          <p>XY 包围盒包含全部仓库、烟囱、生产设备和内部线路，外接虚线不计入面积。增加计算次数可能缩小布局，也会增加等待时间。只有经过证明的结果才标注最小面积和适用范围。</p>
        </>}
        <p>拖动节点整理生产网络，点击物料或连线追踪流向。滚轮缩放，按住 Shift 悬停查看缩小的节点。网络图的位置不会改变地块坐标。</p>
        <p>生成后默认显示蓝图预览，可切到生产网络查看物料流向。内部 JSON 只用于调试和校验。</p>
        <p>{coi
          ? '游戏蓝图码为实验性功能。内部几何校验通过后可以导出已生成的码，游戏兼容性尚未核验。'
          : '合成示例仅用于离线演示，不能导出游戏蓝图码。'}</p>
        <p>界面基于 Sextant 改造。<a className="text-sky-300 underline" href="/NOTICE.txt" target="_blank">查看来源和开源许可</a></p>
      </div>
    </SelectorDialog>
  </header>
}
