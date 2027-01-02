// Sextant app/factory/graph/handles/{RFHandle,ProductHandle}.tsx · adapted 2026-12-27 · GPL-3.0-only
import { Handle, Position } from '@xyflow/react';
import { fmtRate, materialName } from '../model'
import { ProductIcon, productBackground } from '../Icons'

const handleStyle: React.CSSProperties = {
  width: "auto",
  height: "auto",
  position: "initial",
  transform: "initial",
  border: 'none',
  backgroundColor: 'transparent'
};

export function RFHandle({ product, position, isInput, productColor }: {
  product: string
  position: Position
  isInput: boolean
  productColor: string
}) {
  const handleType = isInput ? "target" : "source";
  const isLeft = position === Position.Left;

  return (
    <Handle
      type={handleType}
      isConnectable={false}
      position={position}
      id={product}
      data-handle-type={handleType}
      style={handleStyle}
      className="handle"
    >
      <ProductIcon id={product} size={25} />
      <div
        style={{
          backgroundColor: productColor,
          borderColor: productColor,
        }}
        className={`clipped hidden pointer-events-none w-4 top-0 h-full absolute border ${isLeft ? "-left-3.5" : "-right-3.5"}`}
      ></div>
    </Handle>
  );
}

export function ProductHandle({ product, quantity, position, isInput, vertical, highlight, onShow }: {
  product: string
  quantity: number
  position: Position
  isInput: boolean
  vertical: boolean
  highlight?: string
  onShow: () => void
}) {
  const productColor = productBackground(product)
  const isLeft = position === Position.Left
  const handle = vertical ? <ProductIcon id={product} size={25}/> :
    <RFHandle product={product} position={position} isInput={isInput} productColor={productColor} />
  const title = (isInput ? '消耗' : '产出') + materialName(product) + ' ' + fmtRate(product, quantity)

  return (
    <div
      style={{ backgroundColor: productColor }}
      className={`recipe-${isInput ? 'input' : 'output'} flex items-center recipe-handle relative
                 ${isLeft ? "pl-1" : "pr-1"} mt-2 first:mt-0 text-nowrap`}
      data-connected="true"
      data-highlight={highlight === product}
      data-muted={!!highlight && highlight !== product}
    >
      {isLeft && handle}
      <button className="nodrag flex-1 min-w-4 py-2 px-1 text-center font-semibold" title={title}
        aria-label={title} onClick={onShow}>{fmtRate(product, quantity, '')}</button>
      {!isLeft && handle}
    </div>
  )
}
