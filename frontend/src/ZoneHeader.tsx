// Sextant app/routes/zone/ZoneHeader.tsx · adapted 2026-12-27 · GPL-3.0-only
import { ArrowDownTrayIcon, ArrowUpTrayIcon, Bars3Icon, QuestionMarkCircleIcon } from '@heroicons/react/24/outline'
import { useState } from 'react'
import { SelectorDialog } from './Dialog'
import { SextantMark } from './Icons'
import type { Catalog } from './model'

export function ZoneHeader({ catalog, toggle, disabled, open }: {
  catalog: Catalog
  toggle: () => void
  disabled: boolean
  open: (dialog: 'check' | 'export') => void
}) {
  const [help, setHelp] = useState(false)
  const coi = catalog.mode === 'community_export'
  const source = (coi ? 'COI 社区规则包' : '合成示例') + ' · ' + catalog.rule_package
  return <header className="texture-panel flex max-sm:flex-wrap gap-3 items-center bg-gray-800 px-4 py-2 border-b border-gray-700">
    <button className="md:hidden" aria-label="设置生产目标" onClick={toggle}><Bars3Icon className="size-6" /></button>
    <h1 className="flex items-center gap-2 text-lg font-semibold sm:border-r sm:border-gray-600 sm:pr-5">
      <SextantMark /> COI 蓝图规划器
    </h1>
    <span className="truncate text-gray-300 text-sm max-sm:text-xs max-sm:order-last max-sm:basis-full" title={source}>{source}</span>
    <div className="flex-1" />
    <button title="导入校验" aria-label="导入校验" onClick={() => open('check')} className="head-action">
      <ArrowUpTrayIcon className="size-5" /><span>导入校验</span>
    </button>
    <button title="导出数据" aria-label="导出数据" disabled={disabled} onClick={() => open('export')} className="head-action">
      <ArrowDownTrayIcon className="size-5" /><span>导出</span>
    </button>
    <button className="head-action" title="帮助" aria-label="帮助" onClick={() => setHelp(true)}>
      <QuestionMarkCircleIcon className="size-5" /><span>帮助</span>
    </button>
    <SelectorDialog isOpen={help} setIsOpen={setHelp} title="蓝图规划器" widthClassName="w-[440px] max-w-[95vw]">
      <div className="grid gap-3 p-3 text-left text-sm text-gray-300 leading-6">
        <p className="break-all">当前使用{source}。</p>
        <p>目标量按每分钟净输出填写，产线内部的消耗另算。</p>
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
