// Sextant app/factory/graph/handles/HandleList.tsx · adapted 2026-12-27 · GPL-3.0-only
import { Position } from '@xyflow/react';
import type { HTMLAttributes, ReactNode } from 'react';

export interface HandleListProps {
  pos: Position;
  className?: HTMLAttributes<HTMLDivElement>['className'];
  inputs: boolean;
  children?: ReactNode;
}


export default function HandleList({
  pos,
  inputs,
  className = '',
  children
}: HandleListProps) {
  const ltr = <T extends string>(left: T, right: T) => pos === Position.Left ? left : right;
  const inOrOut = <T extends string>(input: T, output: T) => inputs ? input : output;

  return (
    <div className={
      `recipe-${inOrOut("inputs", "outputs")}
        recipe-list
        flex-1 min-w-0 flex flex-col justify-center relative
        ${ltr("-left-2", "-right-2")}
        ${className}`
    }>
      {children}
    </div>
  );
}
