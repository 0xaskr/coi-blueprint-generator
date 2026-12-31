// Sextant app/components/ProductSelector.tsx · adapted 2026-12-27 · GPL-3.0-only
import { MagnifyingGlassIcon } from '@heroicons/react/24/outline'
import { useState } from 'react'
import { color, ProductIcon } from './Icons'
import { materialName, materials } from './model'
import { SelectorDialog } from './Dialog'

type ProductSelectorProps = {
  available: string[]
  onSelect: (id: string) => void
  onClose: () => void
}

export default function ProductSelector({ available, onSelect, onClose }: ProductSelectorProps) {
  const [searchTerm, setSearchTerm] = useState('')
  const query = searchTerm.trim().toLowerCase()
  const results = materials.filter(id => materialName(id).toLowerCase().includes(query) || id.toLowerCase().includes(query))
  return <SelectorDialog title="选择物品" isOpen setIsOpen={onClose} widthClassName="w-96 max-w-[95vw]">
    <div className="flex px-4 py-2 mb-3 rounded border border-gray-700 bg-gray-700/30">
      <MagnifyingGlassIcon className="w-5 text-gray-400 mr-3" />
      <input type="search" className="w-full outline-none bg-transparent" data-autofocus
        aria-label="搜索物品" placeholder="输入物品名称或 ID" value={searchTerm} onChange={e => setSearchTerm(e.target.value)} />
    </div>
    <div className="grid grid-cols-2 gap-2 mb-2">
      {results.map(id => (
        <button key={id} type="button" style={{ borderColor: color(id) }}
          className="flex gap-2 items-center border rounded p-2 hover:bg-gray-700"
          disabled={!available.includes(id)} onClick={() => onSelect(id)}>
          <ProductIcon id={id} size={32} />
          <span>{materialName(id)}{!available.includes(id) && ' · 已选'}</span>
        </button>
      ))}
      {!results.length && <p className="text-gray-400 col-span-2">没有匹配的物品</p>}
    </div>
  </SelectorDialog>
}
