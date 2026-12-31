// 合成样例的矢量图标，和游戏素材分开。
import { machineIcon, productIcon } from './model'
import { useState } from 'react'

export function BlueprintMark() {
  return <svg viewBox="0 0 36 36" width="32" height="32" fill="none" stroke="#64e4cc" strokeWidth="2" strokeLinejoin="round" aria-hidden="true">
    <path d="M1 10V2h8m18 0h8v8M1 26v8h8m18 0h8v-8"/>
    <path d="m18 5 12 7v12l-12 7-12-7V12z" fill="#12453f"/>
    <path d="m6 12 12 7 12-7-12-7Z" fill="#64e4cc"/>
    <path d="M18 19v12"/>
  </svg>
}

const materialPalette = [
  '#e59b5d', '#63b9df', '#a7d66f', '#d796e8', '#f0c86b', '#6fd2c3',
  '#ef8b8b', '#8ea8ee', '#b7a3dc', '#d5a36f', '#78c8ee', '#c5d77b',
]

function materialHash(id: string) {
  let value = 0
  for (const character of id) value = (value * 31 + character.charCodeAt(0)) >>> 0
  return value % materialPalette.length
}

const materialColors: Record<string, string> = {
  A: '#d58c55', B: '#62b8df', Product_Water: '#66c8fc', Product_Flour: '#f0d9a0', Product_Wheat: '#efc76c',
}
export const color = (id: string) => materialColors[id] ?? materialPalette[materialHash(id)]
export const productBackground = (id: string) => {
  const value = color(id).slice(1)
  const red = Math.round(parseInt(value.slice(0, 2), 16) * .48).toString(16).padStart(2, '0')
  const green = Math.round(parseInt(value.slice(2, 4), 16) * .48).toString(16).padStart(2, '0')
  const blue = Math.round(parseInt(value.slice(4, 6), 16) * .48).toString(16).padStart(2, '0')
  return `#${red}${green}${blue}`
}

export function ProductIcon({ id, size = 28 }: { id: string; size?: number }) {
  const [assetFailed, setAssetFailed] = useState(false)
  const asset = productIcon(id)
  if (asset && !assetFailed) {
    return <img className="product-icon shrink-0 drop-shadow-sm object-contain" src={asset} loading="lazy"
      width={size} height={size} alt="" aria-hidden="true" onError={() => setAssetFailed(true)} />
  }
  return <svg className="shrink-0 drop-shadow-sm" width={size} height={size} viewBox="0 0 48 48" aria-hidden="true">
    {id === 'A' ? [[0,0],[13,6],[7,-9]].map(([x,y]) =>
      <g key={x} transform={`translate(${x} ${y})`} strokeLinejoin="round" strokeWidth="0.8" stroke="#60331d">
        <path fill="#a85532" d="m2 29 2-7 18-9 10 4 2 8-19 10z"/>
        <path fill="#d67743" d="m2 29 2-7 10 4 1 9z"/>
        <path fill="#ffbb72" d="m4 22 18-9 10 4-18 9z"/>
        <path fill="none" d="m4 22 10 4 18-9" stroke="#ffdea3" strokeWidth="1.5"/>
      </g>) : <>
      {[5,0].map(dy => <g key={dy} transform={`translate(0 ${dy})`} fill={dy ? '#305576' : '#89c6e2'}>
        {Array.from({length: 8}, (_, i) => <rect key={i} transform={`rotate(${i * 45} 24 21.5)`} x="19" y="1" width="10" height="10" rx="1"/>)}
        <circle cx="24" cy="21.5" r="16"/>
        <circle cx="24" cy="21.5" r="12" fill="#407899"/>
        <circle cx="24" cy="21.5" r="9" fill="#bbdfee"/>
        <circle cx="24" cy="21.5" r="6" fill="#213a54"/>
      </g>)}
    </>}
  </svg>
}

export function MachineIcon({ product, advanced, machineId }: { product: string; advanced: boolean; machineId?: string }) {
  const [assetFailed, setAssetFailed] = useState(false)
  const asset = machineId && machineIcon(machineId)
  if (asset && !assetFailed) {
    return <img className="machine-icon object-contain" src={asset} width="82" height="78" alt="" aria-hidden="true"
      onError={() => setAssetFailed(true)} />
  }
  const paint = color(product)
  return <svg aria-hidden="true" className="drop-shadow-lg" width="82" height="78" viewBox="0 0 104 96">
    <path d="M2 69 42 50 102 67 62 94 2 79Z" fill="#141e28"/>
    <path d="M4 63 42 44 100 60V72L62 89 4 74Z" fill="#526373" stroke="#142431" strokeWidth="2"/>
    <path d="M4 63 42 44 100 60 62 79Z" fill="#acb7ba"/>
    <path d="m61 79 39-19v12L61 89Z" fill="#364654"/>
    <path d="m12 38 31-16 47 14v27L60 78 12 65Z" fill="#627380" stroke="#263642" strokeWidth="2"/>
    <path d="m60 51 30-15v27L60 78Z" fill="#354757"/>
    <path d="m12 37 30-15 48 13-30 16Z" fill="#c3cace"/>
    <path d="m12 38 48 13v6L12 44Z" fill={paint}/>
    <path d="m60 51 30-15v6L60 57Z" fill={paint} opacity=".8"/>
    <g transform="matrix(1 .27 0 1 16 46)">
      <rect width="17" height="17" fill="#192833" stroke="#91a1aa"/>
      <path d="M2 4h13M2 8h13M2 12h13" stroke="#687986" strokeWidth="2"/>
      {[22,30,38].map(x => <path key={x} d={`M${x} 3v9`} stroke="#ffd08b" strokeWidth="5"/>)}
    </g>
    <path d="m67 73V57l15-8v16" fill="#172532" stroke="#74818c" strokeWidth="1.5"/>
    <path d="m68 65 10-5 18 4-11 6Z" fill={paint}/>
    <path d="m68 65 17 5v5l-17-5Z" fill="#566675"/>
    {[22, 38].map((x,i) => <g key={x} transform={`translate(${x} ${10-i*5})`}>
      <path d="M-6 27 -4 0H5L6 27Q0 32-6 27" fill="#424f5e" stroke="#273645"/>
      <path d="M-3 27 -2 0H1V28" fill="#94a5ad"/>
      <path d="M-5 6q5 2 10 0v6q-5 2-10 0Z" fill={advanced ? '#ffda62' : paint}/>
      <ellipse rx="5" ry="2.4" fill="#16212b" stroke="#98a7ad" strokeWidth="1.5"/>
    </g>)}
    <g transform="translate(63 31) scale(1 .53)">
      <circle r="15" fill="#263644" stroke="#98a6b1" strokeWidth="4"/>
      {[0,45,90,135].map(a=><path key={a} d="M-13 0H13" transform={`rotate(${a})`} stroke="#869ba9" strokeWidth="4"/>)}
      <circle r="5" fill={paint}/>
    </g>
  </svg>
}

export function MachineBadge({ id, size = 30 }: { id: string; size?: number }) {
  const [assetFailed, setAssetFailed] = useState(false)
  const asset = machineIcon(id)
  if (!asset || assetFailed) return null
  return <img className="machine-badge object-contain" src={asset} width={size} height={size}
    style={{ width: size, height: size }} alt=""
    aria-hidden="true" onError={() => setAssetFailed(true)} />
}
