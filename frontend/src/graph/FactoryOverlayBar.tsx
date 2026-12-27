// Sextant app/components/FactoryOverlayBar.tsx · adapted 2026-12-27 · GPL-3.0-only
import { XMarkIcon } from '@heroicons/react/24/outline'
import { useContext } from 'react'
import { ProductIcon } from '../Icons'
import { materialName } from '../model'
import { Highlight } from './highlight'

export function FactoryOverlayBar() {
  const { product, show } = useContext(Highlight)
  if (!product) return null
  return <div className="absolute left-1/2 top-4 z-20 -translate-x-1/2 rounded-lg text-white border border-white/20 bg-zinc-900/80 backdrop-blur-sm">
    <div className="flex gap-2 items-center justify-center whitespace-nowrap p-2 texture-embossed">
      <ProductIcon id={product} size={22} />
      <span>{materialName(product)}流向</span>
      <button className="text-white/60 hover:text-white p-1 rounded" onClick={() => show()} aria-label="取消高亮">
        <XMarkIcon className="size-5" />
      </button>
    </div>
  </div>
}
