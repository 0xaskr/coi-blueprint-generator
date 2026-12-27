import { createContext } from 'react'

export const Highlight = createContext<{
  product?: string
  show: (product?: string) => void
}>({ show() {} })
